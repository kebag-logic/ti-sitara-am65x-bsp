#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""Every classic BPF program the image ships is a program of prio_bpf.py.

  - each /etc/avb/*.bpf file of the overlay is the program FILES names, one
    line ending in a newline, as `prio_bpf.py NAME > FILE` writes it;
  - each bytecode string in a file of br2-external (avb-prio.sh,
    control-relay.sh, usb-net-priority.sh) has, on the nearest comment line
    above it, "prio_bpf.py [--list] NAME", and is that program;
  - every program of prio_bpf.py lists, and each listing line names an
    instruction prio_bpf.py knows.

A mismatch prints the program's name and the diff of the two listings.
No privilege, network or board needed. Exit 0 = pass, 1 = fail.
"""

import difflib
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BR2 = ROOT / "br2-external"
ETC_AVB = BR2 / "board/bb-pocketbeagle2/rootfs-overlay/etc/avb"
sys.path.insert(0, str(HERE))
import prio_bpf  # noqa: E402

# /etc/avb/*.bpf: the program each file holds
FILES = {
    "control-relay.bpf": "MIRROR_SHARED",
    "control-relay-avdecc.bpf": "MIRROR_AVDECC",
    "usb-net-control.bpf": "USB_CONTROL",
    "usb-net-data.bpf": "USB_DATA",
}
# a bytecode string: the count, then "code jt jf k" per instruction
BYTECODE = re.compile(r"\b\d+(?:,\d+ \d+ \d+ \d+)+")
NAMED = re.compile(r"prio_bpf\.py \[--list\] (\w+)")


def diff(name, code):
    """The shipped code against prio_bpf.py's program, as listings, both
    with the program's labels."""
    want = prio_bpf.listing(prio_bpf.PROGRAMS[name], name)
    try:
        got = prio_bpf.listing(code, name)
    except ValueError as e:
        got = [f"(not a bytecode string: {e})"]
    return "\n".join(difflib.unified_diff(want, got, f"prio_bpf.py {name}", "shipped", lineterm=""))


def check_files(failures):
    found = sorted(p.name for p in ETC_AVB.glob("*.bpf"))
    for extra in sorted(set(found) - set(FILES)):
        failures.append(f"{extra}: no program named for it in test-prio-bpf.py FILES")
    for missing in sorted(set(FILES) - set(found)):
        failures.append(f"{missing}: missing from {ETC_AVB.relative_to(ROOT)}")
    for fname, name in FILES.items():
        path = ETC_AVB / fname
        if not path.exists():
            continue
        text = path.read_text()
        if text != prio_bpf.PROGRAMS[name] + "\n":
            failures.append(f"{fname} is not prio_bpf.py {name}"
                            f" (regenerate: prio_bpf.py {name} > {fname})\n" + diff(name, text.strip()))
        else:
            print(f"ok   {fname} = {name}")


def check_strings(failures):
    # the .bpf files are check_files'
    for path in sorted(p for p in BR2.rglob("*") if p.is_file() and p.suffix != ".bpf"):
        try:
            lines = path.read_text().split("\n")
        except (UnicodeDecodeError, OSError):
            continue
        rel = path.relative_to(ROOT)
        for n, line in enumerate(lines):
            if line.lstrip().startswith("#"):
                continue
            for m in BYTECODE.finditer(line):
                code = m.group(0)
                # the nearest comment line above
                comment = next((c for c in reversed(lines[:n]) if c.lstrip().startswith("#")), "")
                named = NAMED.search(comment)
                where = f"{rel}:{n + 1}"
                if not named:
                    failures.append(f"{where}: no '# prio_bpf.py [--list] NAME' comment above its bytecode")
                elif named.group(1) not in prio_bpf.PROGRAMS:
                    failures.append(f"{where}: prio_bpf.py has no program {named.group(1)}")
                elif code != prio_bpf.PROGRAMS[named.group(1)]:
                    failures.append(f"{where}: bytecode is not prio_bpf.py {named.group(1)}\n"
                                    + diff(named.group(1), code))
                else:
                    print(f"ok   {where} = {named.group(1)}")


def check_listings(failures):
    for name, code in prio_bpf.PROGRAMS.items():
        lines = prio_bpf.listing(code)
        count = int(code.split(",", 1)[0])
        steps = [x for x in lines if re.match(r"\s+L\d+ ", x)]
        if len(steps) != count or any(".insn" in x for x in steps):
            failures.append(f"prio_bpf.py --list {name}: {len(steps)} lines for {count} instructions")


def main():
    failures = []
    check_files(failures)
    check_strings(failures)
    check_listings(failures)
    for f in failures:
        print("FAIL", f)
    print("RESULT:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
