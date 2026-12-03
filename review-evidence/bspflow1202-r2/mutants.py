#!/usr/bin/env python3
"""Mutation probes of the checks pull request #34 adds, round 2: each mutant is applied to a disposable
copy of tools/, the two test suites of those checks run there, and a mutant that still yields OK survived.
P1-P3 are round 1's surviving mutants (three-dot range, HOME and MAC look-behinds); the rest cover the
round 1 findings.
usage: python3 -I mutants.py CHECKOUT SCRATCH_DIR
CHECKOUT is a checkout of the head; SCRATCH_DIR is disposable.
"""
import shutil
import subprocess
import sys
from pathlib import Path

clone, scratch = Path(sys.argv[1]), Path(sys.argv[2])
CPT, DEF, HOST = "check_public_text.py", "check_defconfigs.sh", "run_host_tests.sh"
MUTANTS = [
    ("P1", CPT, '"--unified=0", f"{base}...{head}")', '"--unified=0", f"{base}..{head}")',
     "the diff runs from the base, not from the fork point"),
    ("P2", CPT, r'HOME = re.compile(r"(?<![\w.-])/(?:home|Users)/', r'HOME = re.compile(r"/(?:home|Users)/',
     "HOME look-behind removed"),
    ("P3", CPT, r'MAC = re.compile(r"(?<![0-9A-Fa-f:-])(', r'MAC = re.compile(r"(',
     "MAC look-behind removed"),
    ("P4", CPT, "        elif in_header:\n", "        elif in_header or row.startswith(\"+++ \"):\n",
     "an added line starting with '++ ' is read as a header"),
    ("P5", CPT, 'git("diff", "--name-only", "-z", "--diff-filter=AMR", f"{base}...{head}").split("\\0")',
     'git("diff", "--name-only", "--diff-filter=AMR", f"{base}...{head}").split("\\n")',
     "file names read quoted, newline-separated"),
    ("P6", CPT, "name = unquote(row[4:])", "name = row[4:]", "quoted header paths not decoded"),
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
     "a missing git escapes as a traceback"),
    ("P14", CPT, 'for row in diff.split("\\n"):', "for row in diff.splitlines():", "a form feed splits a line"),
    ("P15", CPT, '(?:serial|disk)/by-id/', 'serial/by-id/', "disk by-id paths not refused"),
    ("P16", CPT, "if universal_unicast and not all_zero and", "if universal_unicast and",
     "the all-zero MAC refused"),
    ("P17", CPT, "if any(address in n for n in PRIVATE_NETWORKS) and not any(address in n for n in allowed):",
     "if any(address in n for n in PRIVATE_NETWORKS):", "the allow list ignored"),
    ("P18", CPT, 'if not 1 <= len(argv) <= 2 or not argv[0].strip("0"):', "if not 1 <= len(argv) <= 2:",
     "an all-zero base accepted"),
    ("D1", DEF, 'elif ! grep -qxF -- "$symbol" "$symbols"; then', "elif false; then",
     "an unset line for an unknown symbol passes"),
    ("D2", DEF, """awk '/^menu "Legacy config options"/ { exit } $1 == "config" || $1 == "menuconfig"'""",
     """awk '$1 == "config" || $1 == "menuconfig"'""", "legacy options count as current"),
    ("D3", DEF, "shopt -s nullglob\n", "", "an empty configs directory reaches make"),
    ("D4", DEF, 'if grep -q "^$symbol=" "$out/.config"; then', "if false; then",
     "an unset line overridden by a select passes"),
    ("D5", DEF, 'grep -qxF -- "$line" "$out/.config" || dropped+=', 'true || dropped+=',
     "a dropped value line passes"),
    ("D6", DEF, 'if [ ! -f "$BUILDROOT/Makefile" ] || [ ! -f "$BUILDROOT/Config.in" ]; then', "if false; then",
     "a BUILDROOT that is not a Buildroot tree is used"),
    ("D7", DEF, 'if [ $# -ne 1 ] || [ -z "$1" ]; then', "if false; then", "no usage error for a missing WORK_DIR"),
    ("H1", HOST, "            env | busybox | -* | *=*) continue ;;", "            busybox | -* | *=*) continue ;;",
     "env shebangs not followed"),
    ("H2", HOST, "            env | busybox | -* | *=*) continue ;;", "            env | -* | *=*) continue ;;",
     "busybox shebangs not followed"),
    ("H3", HOST, "        word=${word##*/}\n", "", "absolute interpreter paths compared whole"),
    ("H4", HOST, "        sh | dash | ash) sh_scripts", "        sh) sh_scripts", "dash and ash scripts skipped"),
    ("H5", HOST, "        ksh | mksh | zsh | csh | tcsh | fish)\n", "        ksh-never)\n",
     "unparsed shells pass silently"),
    ("H6", HOST, "            env | busybox | -* | *=*) continue ;;", "            env | busybox | *=*) continue ;;",
     "env options taken as the interpreter"),
    ("H7", HOST, "    bash -n -- \"$path\" || {", "    true || {", "bash syntax not checked"),
]
killed = 0
for ident, name, old, new, what in MUTANTS:
    copy = scratch / f"mut-{ident}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(clone / "tools", copy)
    path = copy / name
    text = path.read_text()
    if text.count(old) != 1:
        print(f"{ident} PATTERN {text.count(old)}x in {name}: {what}")
        continue
    path.write_text(text.replace(old, new))
    result = subprocess.run([sys.executable, "-B", "-m", "unittest", "test_public_text", "test_host_scripts"],
                            cwd=copy, capture_output=True, text=True, timeout=600)
    out = result.stderr.strip().splitlines()[-1]
    verdict = "SURVIVED" if out.startswith("OK") else "KILLED"
    killed += verdict == "KILLED"
    print(f"{ident} {verdict} ({out}): {what}")
    shutil.rmtree(copy)
print(f"{killed}/{len(MUTANTS)} killed")
