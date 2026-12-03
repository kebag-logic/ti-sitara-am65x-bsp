#!/usr/bin/env python3
"""Mutation probes of the checks pull request #34 adds, round 3.

Each mutant replaces one exact text, found once, in a disposable copy of tools/; the suites test_public_text and
test_host_scripts then run there. A mutant whose suites still pass SURVIVED. A mutant whose text is not in the
file exactly once is INVALID and counts as not killed.

- A: round 2's author mutants (P, D, H), re-pointed where the code they named was rewritten.
- B: the round 2 reviewers' mutants (R989-2: C1, C2, R1 to R16; R990-2: X1 to X3). The original text is kept
  where it still exists; otherwise the mutant is ported to the code that now holds the same behaviour. Mutants
  of code removed by construction (patch-header parsing, the Kconfig symbol list) are listed as such.
- N: the round 3 rules.

usage: python3 -I mutants.py CHECKOUT SCRATCH_DIR [JOBS]
CHECKOUT is a checkout of the head; SCRATCH_DIR is disposable. Needs git, bash, sh, file, make and python3.
Prints one verdict per mutant, then the tally; exits 0 when every mutant is killed and 1 otherwise.
"""
import concurrent.futures
import shutil
import subprocess
import sys
from pathlib import Path

CPT, DEF, HOST = "check_public_text.py", "check_defconfigs.sh", "run_host_tests.sh"
WORDS = "word() { printf '^#!(.*[^[:alnum:]_])?(%s)([^[:alnum:]_].*)?$' \"$1\"; }"
MUTANTS = [
    # A: round 2's author mutants.
    ("P1", CPT, '"--unified=0", f"{base}...{head}", "--", name)', '"--unified=0", f"{base}..{head}", "--", name)',
     "the diff runs from the base, not from the fork point"),
    ("P2", CPT, r'HOME = re.compile(r"(?<![\w.-])/(?:home|Users)/', r'HOME = re.compile(r"/(?:home|Users)/',
     "HOME look-behind removed"),
    ("P3", CPT, r'MAC = re.compile(r"(?<![0-9A-Fa-f])(', r'MAC = re.compile(r"(', "MAC look-behind removed"),
    ("P4", CPT, '            if row.startswith("@@"):', '            if row.startswith(("@@", "+++")):',
     "re-pointed: an added line starting with '++ ' is taken for a header"),
    ("P5", CPT, 'git("diff", "--name-only", "-z", "--diff-filter=d", f"{base}...{head}").split("\\0")',
     'git("diff", "--name-only", "--diff-filter=d", f"{base}...{head}").split("\\n")',
     "file names read quoted, newline-separated"),
    ("P7", CPT, "address = ipaddress.IPv4Address(bytes(octets))",
     "address = ipaddress.IPv4Address(match.group(1))", "leading-zero octets parsed by ipaddress"),
    ("P8", CPT, r'/(?:home|Users)/([A-Za-z_][\w.-]*)")', r'/(?:home|Users)/([A-Za-z_][\w.-]*)/")',
     "a home path needs a trailing slash"),
    ("P9", CPT, '        findings += [f"file name {shown(name)}: {what}" for what in line_findings(name, allowed)]\n',
     "", "file names not scanned"),
    ("P10", CPT, '        findings += [f"commit {commit[:12]}: {what}" for what in line_findings(message, allowed)]\n',
     "", "commit messages not scanned"),
    ("P11", CPT, "        commit, *parents = ids.split()\n",
     "        commit, *parents = ids.split()\n        if len(parents) > 1:\n            continue\n",
     "merge messages not scanned"),
    ("P12", CPT, "            try:\n                networks.append(ipaddress.IPv4Network(entry[0]))\n"
                 "            except ValueError as error:\n",
     "            networks.append(ipaddress.IPv4Network(entry[0]))\n            try:\n                pass\n"
     "            except ValueError as error:\n", "a malformed allow entry escapes as a traceback"),
    ("P13", CPT, "    except FileNotFoundError:\n        raise InputError(\"git is not installed\") from None\n", "",
     "a missing git is reported as a git that cannot run"),
    ("P14", CPT, 'for row in diff.split("\\n"):', "for row in diff.splitlines():", "a form feed splits a line"),
    ("P15", CPT, '(?:serial|disk)/by-id/', 'serial/by-id/', "disk by-id paths not refused"),
    ("P16", CPT, "if universal_unicast and not all_zero and", "if universal_unicast and", "the all-zero MAC refused"),
    ("P17", CPT, "if any(address in n for n in PRIVATE_NETWORKS) and not any(address in n for n in allowed):",
     "if any(address in n for n in PRIVATE_NETWORKS):", "the allow list ignored"),
    ("P18", CPT, 'if not 1 <= len(argv) <= 2 or not argv[0].strip("0"):', "if not 1 <= len(argv) <= 2:",
     "an all-zero base accepted"),
    ("D1", DEF, '                    findings+=("dropped: $line (no line for $symbol: unknown, hidden by a dependency, or no prompt)")',
     "                    :", "re-pointed: an unset line for an unknown or hidden symbol passes"),
    ("D2", DEF, "        elif grep -qx 'BR2_LEGACY=y' \"$out/.config\"; then", "        elif false; then",
     "re-pointed: an unset line naming a legacy option passes"),
    ("D3", DEF, "shopt -s nullglob\n", "", "an empty configs directory reaches make"),
    ("D4", DEF, '                elif grep -q "^$symbol=" "$resolved"; then', "                elif false; then",
     "an unset line overridden by a select is reported as unknown"),
    ("D5", DEF, 'grep -qxF -- "$line" "$resolved" || findings+=', 'true || findings+=', "a dropped value line passes"),
    ("D6", DEF, 'if [ ! -f "$BUILDROOT/Makefile" ] || [ ! -f "$BUILDROOT/Config.in" ]; then', "if false; then",
     "a BUILDROOT that is not a Buildroot tree is used"),
    ("D7", DEF, 'if [ $# -ne 1 ] || [ -z "$1" ]; then', "if false; then", "no usage error for a missing WORK_DIR"),
    ("D8", DEF, "    if grep -qx 'BR2_LEGACY=y' \"$resolved\"; then", "    if false; then",
     "a resolved .config that sets BR2_LEGACY passes"),
    ("D9", DEF, '    cp "$resolved" "$out/.config"\n', "", "the probes leave the last probed .config behind"),
    ("H1", HOST, "bash_shebang=$(word bash)", "bash_shebang='^#!/bin/bash'", "re-pointed: env shebangs not followed"),
    ("H2", HOST, "sh_shebang=$(word 'dash|ash|sh')", "sh_shebang='^#! ?/(usr/)?bin/(da|a)?sh'",
     "re-pointed: busybox and env sh shebangs not followed"),
    ("H4", HOST, "sh_shebang=$(word 'dash|ash|sh')", "sh_shebang=$(word 'sh')", "dash and ash scripts skipped"),
    ("H5", HOST, '        refuse "$path" "no parser here for ${BASH_REMATCH[2]}"', "        :",
     "re-pointed: unparsed shells pass silently"),
    ("H7", HOST, '    bash -n -- "$path" || refuse "$path" "bash -n"', "    true", "bash syntax not checked"),
    # B: the round 2 reviewers' mutants. C1, R11, R12, R13 and R16 apply as published; the rest are ported.
    # R9 and R10 (patch-header paths) and R14 (the Kconfig symbol list) name code removed by construction.
    ("C1", CPT, "(?<![\\w.-])/(?:home|Users)/", "/(?:home|Users)/", "control: HOME look-behind removed"),
    ("C2", HOST, "sh_shebang=$(word 'dash|ash|sh')", "sh_shebang=$(word 'sh')",
     "ported control: dash and ash skipped"),
    ("R1", HOST, '    bash --posix -n -- "$path" || refuse "$path" "bash --posix -n"', "    true",
     "ported: sh scripts no longer parsed by bash --posix"),
    ("R2", HOST, "other_shell_shebang=$(word '[[:alnum:]_]*sh')",
     "other_shell_shebang=$(word 'mksh|zsh|csh|tcsh|fish')", "ported: ksh shebangs pass silently"),
    ("R3", HOST, "other_shell_shebang=$(word '[[:alnum:]_]*sh')", "other_shell_shebang=$(word 'zsh')",
     "ported: only zsh fails"),
    ("R4", HOST, "word() { printf '^#!(.*[^[:alnum:]_])?(%s)([^[:alnum:]_].*)?$' \"$1\"; }",
     "word() { printf '^#!(.*[^[:alnum:]_])?(%s)([^[:alnum:]_\\r].*)?$' \"$1\"; }",
     "ported: a CRLF shebang is no longer recognised"),
    ("R5", HOST, "python_shebang=$(word 'python[0-9]*')", "python_shebang=$(word 'python3')",
     "ported: only python3 shebangs parsed (python3.12 still is: the dot ends the word)"),
    ("R5b", HOST, "python_shebang=$(word 'python[0-9]*')", "python_shebang=$(word 'python')",
     "ported: python3 and python3.12 shebangs skipped"),
    ("R6", CPT, '"--diff-filter=d"', '"--diff-filter=AM"', "ported: a rename to a bytecode or private name passes"),
    ("R7", CPT, "        elif len(lines) != 1:", "        elif len(lines) > 2:", "ported: a two-line message passes"),
    ("R8", CPT, "        if not message.strip():\n", "        if False:\n", "ported: an empty message passes"),
    ("R11", DEF, "    while IFS= read -r line || [ -n \"$line\" ]; do", "    while IFS= read -r line; do",
     "a last line without a newline is not checked"),
    ("R12", DEF, "            '#'*) continue ;;\n", "", "comment lines are checked as values"),
    ("R13", DEF, "            '' | '#') continue ;;", "            '#') continue ;;", "blank lines are checked as values"),
    ("R15", DEF, 'elif grep -q "^$symbol=" "$resolved"; then', 'elif grep -q "^$symbol=y" "$resolved"; then',
     "an unset line overridden by a string or numeric value is reported as unknown"),
    ("R16", HOST, '    [ "$test" = tools/test_doc_checks.py ] || modules+=', '    modules+=',
     "the documentation checkers' tests run in host-tests again"),
    ("X1", HOST, WORDS, WORDS.replace("(.*[^[:alnum:]_])?", "([^ ]*/)?"),
     "ported: env options and settings stop the interpreter's match"),
    ("X2", CPT, r'(?![0-9A-Fa-f:-])")', '")', "MAC trailing boundary removed"),
    ("X3", CPT, r'\.py[co]\Z', r'\.pyc\Z', "pyo bytecode allowed"),
    # N: the round 3 rules.
    ("N1", HOST, '    elif [ "$(file -b --mime-type -- "$path")" = text/x-shellscript ]; then', "    elif false; then",
     "file(1)'s shell scripts pass unparsed"),
    ("N2", HOST, "    elif [[ $path == *.sh ]]; then\n        sh_scripts+=", "    elif false; then\n        sh_scripts+=",
     ".sh files without a shebang skipped"),
    ("N3", HOST, "    elif [[ $path == *.sh && $first == '#!'* ]]; then", "    elif false; then",
     "a .sh file naming another program passes"),
    ("N4", HOST, "shopt -s nullglob\nsuites=", "suites=", "no test suite runs unittest on a literal pattern"),
    ("N5", HOST, "command -v file >/dev/null || ", "true || ", "a missing file(1) is not named"),
    ("N6", CPT, '"--no-textconv", "--text",', '"--no-textconv",', "a file git calls binary is not read"),
    ("N7", CPT, '        if before[-1:] in (":", "-") and HEX_RUN_END.search(before[:-1]):',
     '        if before[-1:] in (":", "-"):', "a MAC after MAC: or eth0- passes"),
    ("N8", CPT, r'HEX_RUN_END = re.compile(r"(?:[:-]|(?<![0-9A-Za-z_])[0-9A-Fa-f]+)\Z")',
     r'HEX_RUN_END = re.compile(r"(?:[:-])\Z")', "six pairs after a hex word such as fe80: refused"),
    ("N9", CPT, "    except OSError as error:", "    except LookupError as error:",
     "a git that cannot start escapes as a traceback"),
    ("N10", CPT, "{lines[0] if lines else f'exit status {error.returncode}'}", "{'; '.join(lines)}",
     "git's hint lines printed too"),
    ("N11", CPT, "lines[0] if lines else f'exit status {error.returncode}'", "lines[0] if lines else ''",
     "a failing git without stderr says nothing"),
]


def one(mutant, clone: Path, scratch: Path) -> tuple[str, bool]:
    ident, name, old, new, what = mutant
    copy = scratch / f"mut-{ident}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(clone / "tools", copy)
    path = copy / name
    text = path.read_text()
    if text.count(old) != 1:
        shutil.rmtree(copy)
        return f"{ident} INVALID ({text.count(old)} matches in {name}): {what}", False
    path.write_text(text.replace(old, new))
    result = subprocess.run([sys.executable, "-B", "-m", "unittest", "test_public_text", "test_host_scripts"],
                            cwd=copy, capture_output=True, text=True, timeout=600)
    last = result.stderr.strip().splitlines()[-1]
    shutil.rmtree(copy)
    killed = not last.startswith("OK")
    return f"{ident} {'KILLED' if killed else 'SURVIVED'} ({last}): {what}", killed


def main() -> int:
    clone, scratch = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    jobs = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    scratch.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda m: one(m, clone, scratch), MUTANTS))
    for line, _ in results:
        print(line)
    killed = sum(k for _, k in results)
    print(f"{killed}/{len(MUTANTS)} killed")
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
