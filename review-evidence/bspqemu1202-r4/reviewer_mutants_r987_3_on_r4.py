#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay R987-3's mutants on a round 4 checkout of tests/virtual, plus its rows re-pointed at round 4's code.

usage: python3 -I reviewer_mutants_r987_3_on_r4.py REVIEWER_SCRIPT CHECKOUT SCRATCH [--jobs N]

REVIEWER_SCRIPT is R987-3's scripts/reviewer_mutants_r3.py, loaded unchanged for its MUTANTS list (its main()
is not run: it stops at the first file round 4 deleted). Each row is judged as its run_one judges it: a private
copy of tests/virtual, the mutant applied, selftest.py run there. A row whose file round 4 deleted
(shell-functions.sh: S01-S18) is DELETED; one whose text round 4 rewrote is INVALID and has a re-pointed row
(its id with a "p") that mutates the line that replaced it. U01 applies to round 4's run.py as written.
"""

import concurrent.futures as cf
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

# R987-3's rows whose text round 4 rewrote, on the code that replaced it.
REPOINTED = [
    ("C01p", "checks.py", "            index = self.entity.identify_control_index\n", "            index = identify[0]\n",
     "ADP's valid index no longer picks among several IDENTIFY controls"),
    ("C02p", "checks.py", "        elif len(identify) > 1:\n", "        elif len(identify) > 2:\n",
     "two IDENTIFY controls without a valid index accepted"),
    ("C03p", "checks.py", "        elif len(identify) > 1:\n", "        elif False:\n",
     "several IDENTIFY controls without a valid index accepted"),
    ("I06p", "image.py", "    except (OSError, ValueError):  # ValueError covers a UnicodeDecodeError too\n",
     "    except OSError:\n", "a cache record that is not UTF-8 is a traceback"),
]


def run_one(checkout: Path, scratch: Path, mutant) -> tuple[str, str, str]:
    ident, name, old, new, what = mutant
    source = checkout / "tests" / "virtual" / name
    if not source.exists():
        return ident, "DELETED", what
    if source.read_text().count(old) != 1 or old == new:
        return ident, "INVALID", what
    tree = scratch / ident
    shutil.rmtree(tree, ignore_errors=True)
    shutil.copytree(checkout / "tests" / "virtual", tree / "tests" / "virtual",
                    ignore=shutil.ignore_patterns("work", "__pycache__"))
    target = tree / "tests" / "virtual" / name
    target.write_text(target.read_text().replace(old, new))
    result = subprocess.run([sys.executable, "-I", str(tree / "tests/virtual/selftest.py")],
                            capture_output=True, text=True, timeout=900)
    shutil.rmtree(tree, ignore_errors=True)
    return ident, ("KILLED" if result.returncode else "SURVIVED"), what


def main() -> int:
    reviewer, checkout, scratch = (Path(a).resolve() for a in sys.argv[1:4])
    jobs = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 8
    mutants = runpy.run_path(str(reviewer), run_name="reviewer_mutants_r3")["MUTANTS"] + REPOINTED
    scratch.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(jobs) as pool:
        outcomes = list(pool.map(lambda m: run_one(checkout, scratch, m), mutants))
    for ident, verdict, what in outcomes:
        print(f"{ident} {verdict:8} {what}")
    judged = [o for o in outcomes if o[1] in ("KILLED", "SURVIVED")]
    print(f"{sum(o[1] == 'KILLED' for o in judged)}/{len(judged)} killed, "
          f"{sum(o[1] == 'DELETED' for o in outcomes)} deleted with their file, "
          f"{sum(o[1] == 'INVALID' for o in outcomes)} invalid (re-pointed as the p rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
