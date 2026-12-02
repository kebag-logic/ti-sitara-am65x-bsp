#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Host-only checks of every tracked source: shell and Python syntax, then the unit tests of tools/.
#
# usage: tools/run_host_tests.sh
#
# Each tracked file is sorted by its first line, then by file(1), then by its name:
#   - a shebang that names bash as a word, anywhere on the line: parsed with bash -n;
#   - one that names sh, dash or ash: parsed with sh -n (dash on Debian and Ubuntu) and bash --posix -n, since a
#     board's /bin/sh is BusyBox ash, which neither matches exactly;
#   - one that names another word ending in sh (ksh, zsh, rbash, posh, fish...): fails, nothing here parses it;
#   - a file that file(1) calls a shell script while its first line names none of these: fails;
#   - a shebang that names python as a word (python3, python3.12), or a name ending in .py: parsed with python3;
#   - a name ending in .sh: parsed as sh without a shebang, and fails with one that names no shell.
# A word is whole: no letter, digit or _ next to it. So every path and every env option or setting counts, and
# a shebang that names one of these words only in a setting is taken for that program. It then fails, closed.
#
# Test suites with their own workflow run there instead: tests/virtual/ (added with the QEMU virtual testing
# change, pull request #33), and tools/test_doc_checks.py, which needs the parser that the docs workflow
# installs (tools/requirements.txt).
#
# Needs git, bash, sh, file and python3, and make for the tests of tools/check_defconfigs.sh. Nothing runs on a
# board, needs root, or touches the network. Exits 0 when every check passes and 1 otherwise.
#
# Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
set -euo pipefail

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
export PYTHONDONTWRITEBYTECODE=1
command -v file >/dev/null || { echo "host tests: FAIL (file(1) is missing: install the file package)"; exit 1; }

# A shebang naming one program from a list as a whole word; BASH_REMATCH[2] is the word.
word() { printf '^#!(.*[^[:alnum:]_])?(%s)([^[:alnum:]_].*)?$' "$1"; }
bash_shebang=$(word bash)
sh_shebang=$(word 'dash|ash|sh')
other_shell_shebang=$(word '[[:alnum:]_]*sh')
python_shebang=$(word 'python[0-9]*') # python3.12 too: the dot ends the word

failed=0
bash_scripts=()
sh_scripts=()
python_files=()
refuse() { echo "shell syntax: $1 ($2)"; failed=$((failed + 1)); }
while IFS= read -r -d '' path; do
    [ -f "$path" ] || continue # a submodule or a deleted file
    first=$(head -n 1 -- "$path" | tr -d '\0') # bash drops a NUL byte from a variable, with a warning
    if [[ $first =~ $bash_shebang ]]; then
        bash_scripts+=("$path")
    elif [[ $first =~ $sh_shebang ]]; then
        sh_scripts+=("$path")
    elif [[ $first =~ $other_shell_shebang ]]; then
        refuse "$path" "no parser here for ${BASH_REMATCH[2]}"
    elif [ "$(file -b --mime-type -- "$path")" = text/x-shellscript ]; then
        refuse "$path" "file(1) calls it a shell script, but its first line names no shell parsed here"
    elif [[ $first =~ $python_shebang || $path == *.py ]]; then
        python_files+=("$path")
    elif [[ $path == *.sh && $first == '#!'* ]]; then
        refuse "$path" "named .sh, but its shebang names no shell parsed here"
    elif [[ $path == *.sh ]]; then
        sh_scripts+=("$path")
    fi
done < <(git ls-files -z)

for path in "${bash_scripts[@]}"; do
    bash -n -- "$path" || refuse "$path" "bash -n"
done
for path in "${sh_scripts[@]}"; do
    sh -n -- "$path" || refuse "$path" "sh -n"
    bash --posix -n -- "$path" || refuse "$path" "bash --posix -n"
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
# runs them. The suites left here need the standard library only. nullglob makes no match an empty list.
shopt -s nullglob
suites=(tools/test_*.py)
shopt -u nullglob
modules=()
for test in "${suites[@]}"; do
    [ "$test" = tools/test_doc_checks.py ] || modules+=("$(basename "$test" .py)")
done
if [ "${#modules[@]}" -gt 0 ]; then
    (cd tools && python3 -m unittest "${modules[@]}") || failed=$((failed + 1))
else
    echo "unit tests: none (no tools/test_*.py besides the documentation checkers')"
fi

echo "host tests: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) ($failed failed)"
[ "$failed" -eq 0 ]
