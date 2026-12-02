#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Host-only checks of every tracked source: shell and Python syntax, then the unit tests of tools/.
#
# usage: tools/run_host_tests.sh
#
# A tracked file is a shell script when its first line is a bash or sh shebang. Bash scripts are parsed with
# bash -n; sh scripts with sh -n (dash on Debian and Ubuntu) and bash --posix -n, since a board's /bin/sh is
# BusyBox ash, which neither matches exactly. Python files (*.py or a python shebang) must parse with this
# python3. Nothing runs on a board, needs root, or touches the network. Test suites with their own
# workflow, such as tests/virtual/, run there instead.
set -euo pipefail

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
export PYTHONDONTWRITEBYTECODE=1

failed=0
bash_scripts=()
sh_scripts=()
python_files=()
while IFS= read -r -d '' path; do
    [ -f "$path" ] || continue # a submodule or a deleted file
    first=$(head -n 1 -- "$path" | tr -d '\r\0')
    case $first in
        '#!/bin/bash'* | '#!/usr/bin/env bash'*) bash_scripts+=("$path") ;;
        '#!/bin/sh'* | '#!/usr/bin/env sh'*) sh_scripts+=("$path") ;;
        '#!'*python*) python_files+=("$path") ;;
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

python3 -m unittest discover -s tools -p 'test_*.py' || failed=$((failed + 1))

echo "host tests: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) ($failed failed)"
[ "$failed" -eq 0 ]
