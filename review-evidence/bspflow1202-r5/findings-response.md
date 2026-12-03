# Round 4 findings: fix and proof, round 5

Head `0aa7ad6ad23d2ed566e0213d3d0a88980e3aa942` on base `docs-reorg` (PR #32) at `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d`, unchanged since round 4. Round 4 head: `7c15210`. Round 5 adds one commit.

Both round 4 reviews closed every earlier finding at its cause. Their new findings share one class: a failure's status or its one line did not hold for some inputs. Round 5 makes the stated contracts hold for those inputs, with a test for each.

- One helper decides each `grep` of `check_defconfigs.sh`, and a failed one fails the run.
- Every name `check_syntax.py` prints goes through one function, and the shell parsers no longer see a name at all.
- `check_public_text.py` runs git from the clone's top.

The evidence for each finding:

- "Fails first": the round 5 test fails against round 4's `tools/` (`failing-first.txt`: 30 cases in 10 tests, no shim).
- "Mutant": a row of `mutants.py`. All 86 are killed at the head (`mutants.txt`).
- "Probe": the reviewers' own probe and mutant scripts, run unchanged at the head (`reviewer-probes.txt`).

## R990-4 (external)

| finding | the construction at the head | proof |
|---|---|---|
| F1 MAJOR: a `grep` that fails reads as "no legacy setting" | Every `grep` that decides a finding goes through `has()`. Status 0 is a match and 1 none. Any other status stops the run: `defconfigs: FAIL (cannot inspect FILE: grep's first line)`, exit 1. The header's exit contract says so | `Defconfigs.test_failed_inspection`: a `grep` that fails on one pattern and one file, at each of the five sites (a set line, an unset line, an unset line's value, `BR2_LEGACY` in the resolved file, and after a probe). Each gives exit 1 and that last line, and no per-defconfig verdict. Fails first (5 cases). Mutants T1, T2. Probe: both legacy inspections fail the gate |
| F2 MINOR: UTF-32 BE and `#!/usr/bin/python3` have no negative test | Production was correct; the tests were missing | `test_wide_text_is_refused` adds UTF-32 BE; `test_python_syntax` adds a malformed `#!/usr/bin/python3` source. Mutants T11 (the reviewer's A1 and R989-4's M10) and T10 (A2) killed. The table's other entries already had both tests |
| F3 MINOR: a raw name splits the one-line diagnostic | `check_syntax.py` prints every name through `shown()`: as it is, or as a Python literal when it holds a control character or a byte that is not UTF-8. The shell parsers read the source on stdin, so their messages never hold a name. `first_message()` escapes any control character in a parser's first line | `test_names_print_on_one_line`: names with a newline, a CR and a Latin-1 byte, through an unlisted shebang, a shell parse error, a Python parse error and an unreadable file. Each failure is one line, and names its file once. `test_a_parser_message_stays_one_printable_line`. Fails first (16 cases). Mutants T5, T8, T9 |
| F4 MINOR: a failing helper sets the wrapper's status | Removed by construction: the module names come from parameter expansion, so `run_host_tests.sh` calls no helper there | `test_no_helper_program_names_the_suites`: a `basename` that exits 97 changes nothing. Fails first. Mutant T12. The reviewer's probe now reports exit 0 where it expected 1, because no helper runs: the probe's premise is gone |

## R989-4 (internal)

| finding | the construction at the head | proof |
|---|---|---|
| F1 MINOR: `public-text` reads no added line from a subdirectory | `main()` runs every git command from `git rev-parse --show-toplevel`. The header says it runs from any directory of the clone | `Range.test_run_from_a_subdirectory`: from the top, `tools/` and `docs/`, the same two findings. Fails first (2 cases). Mutant T3. Probe: Q1b and Q1c now exit 1 |
| F2 MINOR: some inputs give a traceback | P1, P1b: names through `shown()`, as R990-4 F3. P2: the top directory decoded with `os.fsdecode`. P3: a `MemoryError` or `RecursionError` from the parser is that file's failure. Q4: an allow list that is not UTF-8 text is an `InputError`, exit 2 with one line | `test_names_print_on_one_line`, `test_repository_under_a_name_that_is_not_utf8`, `test_source_too_deep_to_parse`, `Lines.test_allow_file_that_is_not_utf8`. Each fails first. Mutants T4, T5, T6, T7. Probe: P1 to P3 and Q4 one line each |
| F3 MINOR: no UTF-32 BE test | As R990-4 F2 | Mutant T11 (M10) killed; the reviewer's own M10 too |
| R1 | `check_public_text.py`'s docstring is rewrapped to its width | wording |
| R2 | CONTRIBUTING, the docstring and the PR body: "a MAC written without separators, with spaces or dots, or in dotted triples" | wording |
| S1 | Taken: a commit message's lines are counted with `str.splitlines()`, so a CR, VT, FF, NEL or LS starts a second line | `test_every_line_break_ends_a_line`, the reviewer's five separators. Fails first. Mutant T13. Probe Q2: five findings |
| S2 | Taken: `/var/home/<name>` is a home path | `test_home_paths`. Fails first. Mutant T14. Probe Q3: one finding |
| S3 | Not taken: the claim is "parses", which `ast.parse` meets; `compile()` would add a compiler's checks, a larger claim | none |
| S4 | Taken: a comment says why `unittest` runs without `-I` there | wording |
| S5 | Not taken this round: the reused clone must still be at the pinned tag. Refusing local edits too needs a check that the run itself leaves the clone clean, on every Buildroot release | none |
| S6 | Taken: "A default network a board ships with" | wording |

## The reviewers' scripts

`reviewer-probes.txt` runs each of them unchanged at the head. Three results differ from what the scripts expect, each by construction:

- R989-4's `mutants_r989_4.py` marks M06 STALE: the line it edits was rewritten. Row `R989-4-M06p` of `mutants.py` re-points it, and the tests kill it. The other 19 are killed.
- R990-4's `independent_probes.py` reports "host failed basename" as a counterexample: exit 0 where it expects 1. `run_host_tests.sh` no longer runs a helper there (F4).
- R990-4's `additional_mutants.py` stops on an assertion at P-C1, after five killed: the line it edits was rewritten. Row `R990-4-P-C1p` re-points it, and the tests kill it.

## Carried

The reviewers' pending duties stand: retarget this pull request after #32 merges, apply the ruleset only after #33, #32 and #34 merge, and the twelve existing private-range lines and `remove-usb.sh` wait for the maintainers' decisions.
