#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""Every tc classic BPF program the image ships is a program of prio_bpf.py.

  - every .bpf file in br2-external is in FILES and holds, byte for byte, its
    program and one LF, as `prio_bpf.py NAME > FILE` writes it; a script
    comment "FILE: prio_bpf.py [--list] NAME" names each one's program;
  - every bytecode site of a script is in SITES (script, variable or
    "pref N"), exactly once, in one of two fixed forms: NAME="BYTECODE" on
    one line, or a tc command whose bytecode argument is one quoted literal
    word (the word the shell builds is compared: no concatenation); it is
    its program, and the nearest comment line above it says
    "prio_bpf.py [--list] NAME"; no bytecode-like text is anywhere else;
  - each file-backed hook loads its file: FILE_LOADS binds the tc command's
    "pref P" to its whole $(cat ...) word, FILE_PATHS the paths it reads;
  - docs/traffic-priority.md shows how to see each program on the board
    (SHOW), and each bytecode string it quotes is a program;
  - each listing names every EtherType it compares, and its header names a
    real SOURCES entry.

Then it checks itself: each mutation in MUTATIONS, made in a copy, must fail.
A mismatch prints the program's name and the diff of the two listings.
No privilege, network or board needed. Exit 0 = pass, 1 = fail.
"""

import contextlib
import difflib
import io
import re
import shlex
import shutil
import tempfile
from pathlib import Path

import prio_bpf  # the script's own directory: run it as python3 PATH, not -I

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

OVERLAY = "board/bb-pocketbeagle2/rootfs-overlay"
SBIN = f"{OVERLAY}/usr/sbin"
DOC = "docs/traffic-priority.md"
# br2-external's .bpf files: the program each holds
FILES = {
    f"{OVERLAY}/etc/avb/control-relay.bpf": "MIRROR_SHARED",
    f"{OVERLAY}/etc/avb/control-relay-avdecc.bpf": "MIRROR_AVDECC",
    f"{OVERLAY}/etc/avb/usb-net-control.bpf": "USB_CONTROL",
    f"{OVERLAY}/etc/avb/usb-net-data.bpf": "USB_DATA",
}
# br2-external's bytecode sites: (script, variable or "pref N"): program
SITES = {
    (f"{SBIN}/avb-prio.sh", "BPF_UNTAGGED"): "UNTAGGED",
    (f"{SBIN}/avb-prio.sh", "BPF_TAGGED_NOT_SR"): "TAGGED_NOT_SR",
    (f"{SBIN}/avb-prio.sh", "BPF_NETCTL"): "NETCTL",
    (f"{SBIN}/avb-prio.sh", "BPF_MRP"): "MRP",
    (f"{SBIN}/avb-prio.sh", "BPF_AVDECC"): "AVDECC",
    (f"{SBIN}/control-relay.sh", "AVDECC_BPF_PROG"): "RELAY_CONTROL",
    (f"{SBIN}/control-relay.sh", "RELAY_AVDECC_BPF_PROG"): "MARKED_AVDECC",
    (f"{SBIN}/control-relay.sh", "USB_AVDECC_BPF_PROG"): "USB_AVDECC",
    (f"{SBIN}/control-relay.sh", "UNMARKED_BPF_PROG"): "UNMARKED",
    (f"{SBIN}/control-relay.sh", "NOT_PRIORITY_TAGGED_BPF_PROG"): "NOT_PRIORITY_TAGGED",
    (f"{SBIN}/usb-net-priority.sh", "pref 10"): "MATCH_ALL",
    (f"{SBIN}/usb-net-priority.sh", "pref 3"): "MATCH_ALL",
}
# the file-backed hooks: (script, the tc command's "pref P"): its whole
# bytecode word, as the shell builds it
FILE_LOADS = {
    (f"{SBIN}/usb-net-priority.sh", "pref 1"): "$(cat $rules/usb-net-control.bpf)",
    (f"{SBIN}/usb-net-priority.sh", "pref 2"): "$(cat $rules/usb-net-data.bpf)",
    (f"{SBIN}/control-relay.sh", "pref $PREF"): "$(cat $AVDECC_BPF)",
    (f"{SBIN}/control-relay.sh", "pref $SHARED"): "$(cat $BPF)",
}
# the paths those loads, and avb-prio.sh's check of the relay's filters,
# read: (script, variable): its assignment's text
FILE_PATHS = {
    (f"{SBIN}/usb-net-priority.sh", "rules"): "${USB_NET_RULES_DIR:-/etc/avb}",
    (f"{SBIN}/control-relay.sh", "BPF"): "${CONTROL_RELAY_BPF:-/etc/avb/control-relay.bpf}",
    (f"{SBIN}/control-relay.sh", "AVDECC_BPF"): "${CONTROL_RELAY_AVDECC_BPF:-${BPF%.bpf}-avdecc.bpf}",
    (f"{SBIN}/avb-prio.sh", "relay_file"): "${CONTROL_RELAY_BPF:-/etc/avb/control-relay.bpf}",
    (f"{SBIN}/avb-prio.sh", "adp_file"): "${CONTROL_RELAY_AVDECC_BPF:-${relay_file%.bpf}-avdecc.bpf}",
}
# where `tc -s filter show` lists each program on the board
SHOW = {
    "UNTAGGED": ["dev eth0 egress"], "TAGGED_NOT_SR": ["dev eth0 egress"],
    "NETCTL": ["dev eth0 egress"], "MRP": ["dev eth0 egress"], "AVDECC": ["dev eth0 egress"],
    "MARKED_AVDECC": ["dev eth0 egress"], "UNMARKED": ["dev usb0 egress"],
    "MIRROR_AVDECC": ["dev eth0 ingress", "dev eth0 egress", "dev usb0 ingress"],
    "MIRROR_SHARED": ["dev eth0 ingress", "dev eth0 egress", "dev usb0 ingress"],
    "USB_AVDECC": ["dev cr-u ingress"], "NOT_PRIORITY_TAGGED": ["dev cr-u ingress"],
    "RELAY_CONTROL": ["dev cr-u.0 ingress"],
    "USB_CONTROL": ["dev usb0 parent 51:"], "USB_DATA": ["dev usb0 parent 51:"],
    "MATCH_ALL": ["dev usb0 egress", "dev usb0 parent 51:"],
}
# bytecode-like text: a count, then "code jt jf k" groups
BYTECODE = re.compile(r"\d+,\s*\d+\s+\d+\s+\d+\s+\d+")
NAMED = re.compile(r"prio_bpf\.py \[--list\] (\w+)")
FILE_NAMED = re.compile(r"#\s*([\w.-]+\.bpf): prio_bpf\.py \[--list\] (\w+)")
# the fixed forms a site may take: NAME="BYTECODE" on one line, and a tc
# command whose bytecode argument is one quoted literal word
ASSIGNMENT = re.compile(r"\s*([A-Za-z_]\w*)=([\"'])([^\"']*)\2\s*")
PATH_ASSIGNMENT = re.compile(r"\s*([A-Za-z_]\w*)=(\S*)\s*")
TC = re.compile(r"\s*(tc|\$TC)\s")
LITERAL = re.compile(r"\bbytecode\s+([\"'])([^\"']*)\1(?=\s|$)")
VARIABLE = re.compile(r"\$\w+")


def diff(name, code):
    """The shipped code against prio_bpf.py's program, as listings, both
    with the program's labels."""
    want = prio_bpf.listing(prio_bpf.PROGRAMS[name], name)
    try:
        got = prio_bpf.listing(code, name)
    except ValueError as e:
        got = [f"(not a bytecode string: {e})"]
    return "\n".join(difflib.unified_diff(want, got, f"prio_bpf.py {name}", "shipped", lineterm=""))


def check_files(br2, failures):
    found = {p.relative_to(br2).as_posix(): p for p in br2.rglob("*.bpf")}
    for rel in sorted(set(found) - set(FILES)):
        failures.append(f"{rel}: a .bpf file with no program in test-prio-bpf.py FILES")
    for rel, name in FILES.items():
        if rel not in found:
            failures.append(f"{rel}: missing")
            continue
        got, want = found[rel].read_bytes(), (prio_bpf.PROGRAMS[name] + "\n").encode()
        if got == want:
            print(f"ok   {rel} = {name}")
            continue
        regenerate = f"python3 validation/pb2-tsn/prio_bpf.py {name} > br2-external/{rel}"
        text = got.decode(errors="replace")
        if text.strip() == prio_bpf.PROGRAMS[name]:
            at = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
            failures.append(f"{rel}: the program {name}, but its line ending or spacing differs at byte {at}"
                            f" ({got[at:at + 4]!r}); regenerate: {regenerate}")
        else:
            failures.append(f"{rel} is not prio_bpf.py {name}; regenerate: {regenerate}\n"
                            + diff(name, text.strip()))


def logical_lines(text):
    """(its physical line numbers, text) per shell logical line: each
    backslash-newline removed, as the shell removes it outside single
    quotes"""
    out, numbers, parts = [], [], []
    for n, line in enumerate(text.split("\n")):
        numbers.append(n)
        if line.endswith("\\"):
            parts.append(line[:-1])
            continue
        out.append((numbers, "".join(parts + [line])))
        numbers, parts = [], []
    return out


def tc_bytecode(logical):
    """(the "pref P" key, the bytecode word as the shell builds it, the
    literal as written or None) of a tc command"""
    try:
        words = shlex.split(logical, comments=True)
    except ValueError:
        return None, None, None
    if "bytecode" not in words[:-1]:
        return None, None, None
    pref = words[words.index("pref") + 1] if "pref" in words[:-1] else "?"
    literal = LITERAL.search(logical)
    return f"pref {pref}", words[words.index("bytecode") + 1], literal and literal.group(2)


def comment_above(lines, n):
    return next((c for c in reversed(lines[:n]) if c.lstrip().startswith("#")), "")


def check_strings(br2, failures):
    seen = {key: 0 for key in SITES}
    loads = {key: 0 for key in FILE_LOADS}
    paths = {key: 0 for key in FILE_PATHS}
    files_named = set()
    for path in sorted(p for p in br2.rglob("*") if p.is_file() and p.suffix != ".bpf"):
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(br2).as_posix()
        lines = text.split("\n")
        for n, line in enumerate(lines):
            for m in FILE_NAMED.finditer(line):
                fname, name = m.groups()
                files = [f for f in FILES if f.endswith("/" + fname)]
                if not files or FILES[files[0]] != name:
                    failures.append(f"{rel}:{n + 1}: {fname} holds"
                                    f" {FILES[files[0]] if files else 'no known program'}, the comment says {name}")
                files_named.update(files)
        covered = set()
        for numbers, logical in logical_lines(text):
            start = numbers[0]
            if logical.lstrip().startswith("#"):
                continue
            found = []
            p = PATH_ASSIGNMENT.fullmatch(logical)
            if p and (rel, p.group(1)) in FILE_PATHS:
                paths[(rel, p.group(1))] += 1
                if p.group(2) != FILE_PATHS[(rel, p.group(1))]:
                    failures.append(f"{rel}:{start + 1} {p.group(1)}={p.group(2)}: the filter files' path"
                                    f" must be {FILE_PATHS[(rel, p.group(1))]}")
            a = ASSIGNMENT.fullmatch(logical)
            if a and ((rel, a.group(1)) in SITES or BYTECODE.search(a.group(3))):
                if len(numbers) > 1:
                    failures.append(f"{rel}:{start + 1} {a.group(1)}: a bytecode assignment must be one line")
                found.append((a.group(1), a.group(3)))
            if TC.match(logical) and "bytecode" in logical:
                key, word, literal = tc_bytecode(logical)
                if word is None:
                    failures.append(f"{rel}:{start + 1}: a tc command test-prio-bpf.py cannot read")
                elif word.startswith("$(cat"):
                    if (rel, key) not in FILE_LOADS:
                        failures.append(f"{rel}:{start + 1} {key}: a new file-backed hook {word!r};"
                                        " name it in test-prio-bpf.py FILE_LOADS")
                        continue
                    loads[(rel, key)] += 1
                    if word != FILE_LOADS[(rel, key)]:
                        failures.append(f"{rel}:{start + 1} {key}: loads {word!r},"
                                        f" not {FILE_LOADS[(rel, key)]!r}")
                elif word.startswith("$"):
                    # a variable: its assignment is the site; the word is "$NAME" alone
                    if not VARIABLE.fullmatch(word) or literal != word:
                        failures.append(f"{rel}:{start + 1} {key}: a bytecode variable must be one quoted"
                                        f" \"$NAME\" word; the shell passes {word!r}")
                else:
                    # a literal: no expansion, no concatenation, one quoted word
                    if literal != word:
                        failures.append(f"{rel}:{start + 1} {key}: the bytecode argument must be one quoted"
                                        f" literal word; the shell passes {word!r}")
                    found.append((key, word))
            if not found:
                continue
            covered.update(numbers)
            for key, code in found:
                where = f"{rel}:{start + 1} {key}"
                if (rel, key) not in SITES:
                    failures.append(f"{where}: a new bytecode site; name its program in test-prio-bpf.py SITES")
                    continue
                seen[(rel, key)] += 1
                name = SITES[(rel, key)]
                named = NAMED.search(comment_above(lines, start))
                if not named or named.group(1) != name:
                    failures.append(f"{where}: the comment above must say '# prio_bpf.py [--list] {name}'")
                if code != prio_bpf.PROGRAMS[name]:
                    failures.append(f"{where}: its bytecode is not prio_bpf.py {name}"
                                    f" ({code[:40]!r}...)\n" + diff(name, code))
                else:
                    print(f"ok   {where} = {name}")
        for n, line in enumerate(lines):
            if n not in covered and not line.lstrip().startswith("#") and BYTECODE.search(line):
                failures.append(f"{rel}:{n + 1}: bytecode outside an assignment or a tc command's"
                                " `bytecode '...'`; test-prio-bpf.py cannot check it")
    for (rel, key), count in seen.items():
        if count != 1:
            failures.append(f"{rel} {key}: found {count} times, expected once ({SITES[(rel, key)]})")
    for table, counts in ((FILE_LOADS, loads), (FILE_PATHS, paths)):
        for (rel, key), count in counts.items():
            if count != 1:
                failures.append(f"{rel} {key}: found {count} times, expected once ({table[(rel, key)]})")
    for rel in sorted(set(FILES) - files_named):
        failures.append(f"{rel}: no script comment '# {rel.rsplit('/', 1)[1]}: prio_bpf.py [--list] {FILES[rel]}'")


def check_docs(root, failures):
    text = (root / DOC).read_text()
    for name in sorted(set(prio_bpf.PROGRAMS) - set(SHOW)):
        failures.append(f"{name}: no SHOW entry in test-prio-bpf.py")
    for name, places in SHOW.items():
        for place in places:
            if f"tc -s filter show {place}\n" not in text:
                failures.append(f"{DOC}: no 'tc -s filter show {place}', where the board lists {name}")
    for n, line in enumerate(text.split("\n")):
        for m in re.finditer(r"'([^']*)'", line):
            if BYTECODE.match(m.group(1)) and prio_bpf.name_of(m.group(1)) is None:
                failures.append(f"{DOC}:{n + 1}: a bytecode string that is no program of prio_bpf.py")


def check_listings(failures):
    for name, code in prio_bpf.PROGRAMS.items():
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            prio_bpf.list_program(name)
        header, *lines = out.getvalue().rstrip("\n").split("\n")
        if header != f"{name}: prio_bpf.py SOURCES[{name!r}]" or name not in prio_bpf.SOURCES:
            failures.append(f"prio_bpf.py --list {name}: header {header!r} names no SOURCES entry")
        steps = [x for x in lines if re.match(r"\s+L\d+ ", x)]
        if len(steps) != int(code.split(",", 1)[0]) or any(".insn" in x for x in steps):
            failures.append(f"prio_bpf.py --list {name}: {len(steps)} lines for {code.split(',', 1)[0]} instructions")
        for step in steps:
            m = re.search(r"jeq  #(0x[0-9a-f]+) .*", step)
            k = int(m.group(1), 16) if m else None
            if k in prio_bpf.ETHERTYPES and k >= 0x600 and not step.endswith(f"; {prio_bpf.ETHERTYPES[k]}"):
                failures.append(f"prio_bpf.py --list {name}: EtherType {k:#x} unnamed: {step.strip()}")
            # the bit says "do not mirror again", set on relay copies and on local ATDECC alike
            if f"jset #{prio_bpf.NO_REMIRROR_MARK:#x}" in step and not step.endswith("; no-remirror mark"):
                failures.append(f"prio_bpf.py --list {name}: the mark is not named no-remirror: {step.strip()}")


def check(root):
    failures = []
    check_files(root / "br2-external", failures)
    check_strings(root / "br2-external", failures)
    check_docs(root, failures)
    return failures


# (file under the root, text replaced, its replacement, what the failure says)
MUTATIONS = [
    (f"br2-external/{SBIN}/usb-net-priority.sh", "bytecode '1,6 0 0 4294967295'", "bytecode '1,6  0 0 0'",
     "usb-net-priority.sh:"),
    (f"br2-external/{SBIN}/control-relay.sh", '1,6 0 0 0"\n# prio_bpf.py [--list] NOT_PRIORITY_TAGGED',
     '1,6 0 0 0x"\n# prio_bpf.py [--list] NOT_PRIORITY_TAGGED', "UNMARKED_BPF_PROG"),
    (f"br2-external/{SBIN}/usb-net-priority.sh", "usb-net-control.bpf: prio_bpf.py [--list] USB_CONTROL",
     "usb-net-control.bpf: prio_bpf.py [--list] USB_DATA", "usb-net-control.bpf holds"),
    (f"br2-external/{OVERLAY}/etc/avb/control-relay.bpf", "\n", "\r\n", "line ending"),
    ("br2-external/board/ti-sk-am62b/rootfs-overlay/etc/avb/rogue.bpf", None, prio_bpf.PROGRAMS["UNMARKED"] + "\n",
     "rogue.bpf: a .bpf file with no program"),
    (f"br2-external/{SBIN}/avb-prio.sh", "\nBPF_MRP=", "\nUNUSED_MRP=", "BPF_MRP: found 0 times"),
    (f"br2-external/{OVERLAY}/etc/avb/control-relay-avdecc.bpf", ",21 3 0 250,", ",21 3 0 251,", "MIRROR_AVDECC"),
    (f"br2-external/{SBIN}/avb-prio.sh", "21 0 0 0,6 0 0 1,6 0 0 0\"", "21 0 0 0,6 0 0 2,6 0 0 0\"",
     "is not prio_bpf.py UNTAGGED"),
    (f"br2-external/{SBIN}/control-relay.sh", "# prio_bpf.py [--list] UNMARKED\n", "# UNMARKED\n",
     "the comment above must say"),
    (f"br2-external/{SBIN}/usb-net-priority.sh", "\ntc qdisc replace", '\nEXTRA="1,6 0 0 0"\ntc qdisc replace',
     "a new bytecode site"),
    (f"br2-external/{SBIN}/usb-net-priority.sh", "\ntc qdisc replace", "\necho 4,6 0 0 0 >&2\ntc qdisc replace",
     "bytecode outside"),
    (DOC, "tc -s filter show dev usb0 parent 51:\n", "", "parent 51:"),
    (DOC, "1073741824,6 0 0 1,6 0 0 0'", "1073741824,6 0 0 2,6 0 0 0'", "no program of prio_bpf.py"),
    # the shell joins "..."0 into one word: pref 3 would load 1,6 0 0 42949672950
    (f"br2-external/{SBIN}/usb-net-priority.sh", 'bytecode "1,6 0 0 4294967295" action drop',
     'bytecode "1,6 0 0 4294967295"0 action drop', "one quoted literal word"),
    # the shell removes a backslash-newline inside double quotes: 45,320 0 ...
    (f"br2-external/{SBIN}/avb-prio.sh", 'BPF_NETCTL="45,32 0 0 ', 'BPF_NETCTL="45,32\\\n0 0 ',
     "a bytecode assignment must be one line"),
    (f"br2-external/{SBIN}/usb-net-priority.sh", 'bytecode "$(cat "$rules/usb-net-control.bpf")"',
     'bytecode "$(cat "$rules/usb-net-data.bpf")"', "pref 1: loads"),
    (f"br2-external/{SBIN}/control-relay.sh", 'bytecode "$NOT_PRIORITY_TAGGED_BPF_PROG"',
     'bytecode "$NOT_PRIORITY_TAGGED_BPF_PROG"0', "one quoted \"$NAME\" word"),
    (f"br2-external/{SBIN}/control-relay.sh", "BPF=${CONTROL_RELAY_BPF:-/etc/avb/control-relay.bpf}",
     "BPF=${CONTROL_RELAY_BPF:-/etc/avb/usb-net-data.bpf}", "the filter files' path"),
    (f"br2-external/{OVERLAY}/etc/avb/control-relay.bpf", "\n", "", "line ending"),
]


def self_test(failures):
    """Each mutation, in a copy of the checked files, makes check() fail."""
    copied = [Path(DOC)] + [Path("br2-external") / p for p in FILES] + \
             [Path("br2-external") / s for s, _ in SITES]
    with tempfile.TemporaryDirectory() as t:
        def fresh():
            base = Path(t) / "root"
            shutil.rmtree(base, ignore_errors=True)
            for p in set(copied):
                (base / p).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / p, base / p)
            return base
        quiet = contextlib.redirect_stdout(io.StringIO())
        with quiet:
            clean = check(fresh())
        if clean:
            failures.append(f"self-test: the unchanged copy fails: {clean[0]}")
        for i, (rel, old, new, expect) in enumerate(MUTATIONS):
            base = fresh()
            path = base / rel
            if old is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(new)
            else:
                text = path.read_text()
                if old not in text:
                    failures.append(f"self-test mutation {i}: {old!r} not in {rel}")
                    continue
                path.write_bytes(text.replace(old, new, 1 if old != "\n" else -1).encode())
            with contextlib.redirect_stdout(io.StringIO()):
                got = check(base)
            if not any(expect in f for f in got):
                failures.append(f"self-test mutation {i} ({rel}: {old!r} -> {new!r}) is not caught"
                                f" as {expect!r}: {got[:2]}")
            else:
                print(f"ok   self-test mutation {i} caught: {expect}")


def main():
    failures = check(ROOT)
    check_listings(failures)
    self_test(failures)
    for f in failures:
        print("FAIL", f)
    print("RESULT:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
