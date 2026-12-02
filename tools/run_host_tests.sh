#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Host-only checks of every tracked source: shell and Python syntax, then the unit tests of tools/.
#
# usage: tools/run_host_tests.sh
#
# A tracked file is a shell script when its shebang names bash, sh, dash or ash, by any absolute path, through
# env (with its options), or through busybox. Bash scripts are parsed with bash -n; the others with sh -n (dash
# on Debian and Ubuntu) and bash --posix -n, since a board's /bin/sh is BusyBox ash, which neither matches
# exactly. A shebang naming another shell (ksh, mksh, zsh, csh, tcsh, fish) fails: nothing here parses it.
# Python files (*.py or a python shebang) must parse with this python3. Test suites with their own workflow run
# there instead: tests/virtual/ (added with the QEMU virtual testing change, pull request #33), and
# tools/test_doc_checks.py, which needs the parser that the docs workflow installs (tools/requirements.txt).
#
# Needs git, bash, sh and python3, and make for the tests of tools/check_defconfigs.sh. Nothing runs on a board,
# needs root, or touches the network. Exits 0 when every check passes and 1 otherwise.
#
# Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
set -euo pipefail

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
export PYTHONDONTWRITEBYTECODE=1

# The program a shebang line runs: the last path component of its first word, skipping env and busybox, which
# only start the next word, and env's options and NAME=value settings.
interpreter() {
    local word words
    read -r -a words <<<"${1#\#!}"
    for word in "${words[@]}"; do
        word=${word##*/}
        case $word in
            env | busybox | -* | *=*) continue ;;
        esac
        printf '%s\n' "$word"
        return
    done
}

failed=0
bash_scripts=()
sh_scripts=()
python_files=()
while IFS= read -r -d '' path; do
    [ -f "$path" ] || continue # a submodule or a deleted file
    first=$(head -n 1 -- "$path" | tr -d '\r\0')
    program=
    [[ $first == '#!'* ]] && program=$(interpreter "$first")
    case $program in
        bash) bash_scripts+=("$path") ;;
        sh | dash | ash) sh_scripts+=("$path") ;;
        ksh | mksh | zsh | csh | tcsh | fish)
            echo "shell syntax: $path (no parser here for $program)"
            failed=$((failed + 1))
            ;;
        python*) python_files+=("$path") ;;
        *) [[ $path == *.py ]] && python_files+=("$path") ;;
    esac
done < <(git ls-files -z)

for path in "${bash_scripts[@]}"; do
    bash -n -- "$path" || { echo "shell syntax: $path (bash -n)"; failed=$((failed + 1)); }
done
for path in "${sh_scripts[@]}"; do
    sh -n -- "$path" || { echo "shell syntax: $path (sh -n)"; failed=$((failed + 1)); }
    bash --posix -n -- "$path" || { echo "shell syntax: $path (bash --posix -n)"; failed=$((failed + 1)); }
done
echo "shell syntax: ${#bash_scripts[@]} bash and ${#sh_scripts[@]} sh scripts" \
    "(sh is $(readlink -f "$(command -v sh)"))"

if [ "${#python_files[@]}" -gt 0 ]; then
    python3 -I - "${python_files[@]}" <<'EOF' || failed=$((failed + 1))
import ast
import sys

bad = 0
for path in sys.argv[1:]:
    try:
        ast.parse(open(path, "rb").read(), path)
    except SyntaxError as error:
        print(f"python syntax: {path}:{error.lineno}: {error.msg}")
        bad += 1
print(f"python syntax: {len(sys.argv) - 1} files, python {sys.version.split()[0]}")
sys.exit(1 if bad else 0)
EOF
fi

# Every unit test suite of tools/ but the documentation checkers': the docs workflow installs their parser and
# runs them. The suites left here need the standard library only.
modules=()
for test in tools/test_*.py; do
    [ "$test" = tools/test_doc_checks.py ] || modules+=("$(basename "$test" .py)")
done
if [ "${#modules[@]}" -gt 0 ]; then
    (cd tools && python3 -m unittest "${modules[@]}") || failed=$((failed + 1))
fi

echo "host tests: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) ($failed failed)"
[ "$failed" -eq 0 ]
