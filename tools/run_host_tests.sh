#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Host-only checks of every tracked source: shell and Python syntax, then the unit tests of tools/.
#
# usage: tools/run_host_tests.sh
#
# tools/check_syntax.py parses every tracked shell and Python source; its header says how a file's parser is
# chosen (an exact table of shebang lines, then the name) and what fails. Then every unit test suite of tools/
# runs, but tools/test_doc_checks.py, which needs the parser that the docs workflow installs
# (tools/requirements.txt) and runs there. tests/virtual/ (added with the QEMU virtual testing change, pull
# request #33) has its own workflow too.
#
# Needs git, bash, sh and python3, and make for the tests of tools/check_defconfigs.sh. Nothing runs on a
# board, needs root, or touches the network. Exits 0 when every check passes and 1 otherwise.
#
# Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
set -euo pipefail

# The top directory's name ends at git's own newline: $(...) would also strip newlines that belong to it.
root=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel && echo .) ||
    { echo "host tests: FAIL (git cannot find the repository)"; exit 1; }
root=${root%$'\n.'}
cd "$root" || { echo "host tests: FAIL (cannot enter the repository's top directory)"; exit 1; }
export PYTHONDONTWRITEBYTECODE=1

failed=0
python3 -I tools/check_syntax.py || failed=$((failed + 1))

# Every unit test suite of tools/ but the documentation checkers'. The suites left here need the standard
# library only. nullglob makes no match an empty list. Module names come from parameter expansion, so no
# helper program's status can be lost here.
shopt -s nullglob
suites=(tools/test_*.py)
shopt -u nullglob
modules=()
for test in "${suites[@]}"; do
    module=${test#tools/}
    [ "$test" = tools/test_doc_checks.py ] || modules+=("${module%.py}")
done
if [ "${#modules[@]}" -gt 0 ]; then
    # Without -I: unittest imports each suite module by name from the current directory, tools/ here, and -I
    # (through -P) takes the current directory off sys.path.
    (cd tools && python3 -m unittest "${modules[@]}") || failed=$((failed + 1))
else
    echo "unit tests: none (no tools/test_*.py besides the documentation checkers')"
fi

echo "host tests: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) ($failed failed)"
[ "$failed" -eq 0 ]
