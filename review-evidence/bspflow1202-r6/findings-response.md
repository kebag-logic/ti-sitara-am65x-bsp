# Round 5 findings: fix and proof, round 6

Head `b106ff04d767d87981ce8369f260836a13a939f4` on base `docs-reorg` (PR #32) at `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d`, unchanged since round 4. Round 5 head: `0aa7ad6`. Round 6 adds one commit.

Both round 5 reviews found one class: some failing command, or some input, still reached a verdict, a traceback or a wrong cause. Round 6 closes that class in each script:

- `check_defconfigs.sh` decides every command that can fail. A defconfig is read from a checked copy, and an `ERR` trap ends any failure nothing else decides with exit 2 and one line.
- Every entry point keeps the top directory's own trailing newlines. A directory it cannot enter is exit 2 with one line.
- `check_syntax.py` and `check_public_text.py` print nothing that does not go through their own lines, in any locale.

The evidence for each finding:

- "Fails first": the round 6 test fails against round 5's `tools/` (`failing-first.txt`: 20 cases in 13 tests, no shim).
- "Mutant": a row of `mutants.py`. All 111 are killed at the head (`mutants.txt`).
- "Probe": the reviewers' own probe and mutant scripts, run unchanged at the head and at round 5 (`reviewer-probes.txt`).

## R989-5 (internal)

| finding | the construction at the head | proof |
|---|---|---|
| F1 MAJOR: a defconfig that cannot be read resolves as "0 lines" and passes | Before it is used, each defconfig must be a regular file (`-f`) and readable (`-r`). Otherwise it is that defconfig's failure: `NAME: FAIL (cannot read it: not a regular file)` or `(… not readable)`. It is then copied with a checked `cp` into `WORK_DIR`, and the read loop reads only that copy. A copy that fails exits 2 with `defconfigs: cannot copy A to B: …` | `Defconfigs.test_a_defconfig_that_cannot_be_read`: a directory defconfig after a normal one, and a file with mode 000; each is that defconfig's FAIL, the other is OK, exit 1. `test_a_copy_that_fails_exits_2`. Fails first. Mutants U1, U2, U4, U24, U25. Probe: N1 and N1-real now `zz_board_defconfig: FAIL (cannot read it: not a regular file)`, exit 1 |
| F2 MINOR: other failing commands exit 1 with a line that is not the script's | Each step that can fail has its own check and class. `WORK_DIR` that cannot be made or entered is exit 2 with one `defconfigs:` line, and so is a copy or a pin read that fails. `set -euo pipefail` keeps an `ERR` trap as a backstop: any other failing command ends the run with `defconfigs: cannot continue: "CMD" failed (exit status N, line L)`, exit 2. The header states each exit class | `test_work_dir_that_cannot_be_made` (N6's `WORK_DIR` below a regular file); `test_an_undecided_failure_exits_2` (standard output to `/dev/full`). Fails first. Mutants U3, U4, U5. Probe N6: one `defconfigs:` line, exit 2 |
| F3 MINOR: a symbol from the defconfig becomes grep's pattern | A `# X is not set` line whose `X` is not `[A-Za-z0-9_]+` is that line's finding, `malformed: LINE (X is not a Kconfig symbol)`, and is never handed to `grep`. The comment on `has()` says what status 2 can mean | `test_malformed_symbol`: `BR2_[`, `BR2.KNOWN_ON` and `BR2_*`; each is one finding in its defconfig, the next defconfig is OK, exit 1. Fails first (3 cases). Mutant U6. Probe N7: a finding for `a_defconfig`, OK for `b_defconfig`, exit 1 |
| F4 MINOR: `rstrip(b"\n")` also strips the top directory's own newline | Both Python checks remove exactly git's one newline (`removesuffix(b"\n")`). `check_syntax.py` names a top directory that is not there as such. `check_public_text.py` turns an `OSError` from `os.chdir` into an input error, exit 2, one line. The two shell entry points keep the name with `$(… && echo .)` and `${x%$'\n.'}` | `TopDirectory.test_each_check_inspects_its_own_tree`: clones named with one and two trailing newlines, alone and beside a clean clone of the stripped name; all four entry points inspect their own tree. `HostTests.test_a_top_directory_that_is_not_there`. Fails first (5 cases). Mutants U9 to U14. Probes N3a and N3b: OK, exit 0 |
| F5 MINOR: Python's `SyntaxWarning` prints a name raw | `ast.parse` runs under `warnings.catch_warnings()` with warnings ignored. The check prints only its own lines | `test_a_python_warning_is_not_printed`: an invalid escape in a file whose name holds a newline. Fails first. Mutant U15. Probe N2: one `syntax:` line |
| F6 MINOR: a locale that is not UTF-8 gives a traceback | Both checks reconfigure standard output with `errors="backslashreplace"` when run as scripts, so a message that the locale cannot encode prints with an escape. The docstring of `shown()` no longer says "prints anywhere" | `HostTests.test_a_locale_that_is_not_utf8` (U+20AC in a parser message) and `Range.test_a_locale_that_is_not_utf8` (in a base git cannot resolve); each one line, under `LC_ALL=C` with UTF-8 mode off. Fail first. Mutants U16, U17. Probes N4a and N4b: one line, exit 1 and exit 2 |
| F7 MINOR: the why-comment for running unittest without `-I` | The comment says that unittest imports each suite module by name from the current directory, and that `-I`, through `-P`, removes it from `sys.path` | wording; probe N5 shows the `ModuleNotFoundError` the comment describes |
| F8 MINOR: four round 5 behaviours had no failing test | Production was correct; the tests were missing | `test_failed_inspection` gains cases where the injected `grep` prints two lines and where it prints nothing (D-M3, D-M4). `test_source_too_deep_to_parse` adds a call chain, which raises `RecursionError` (S-M5). `Lines.test_allow_file_that_cannot_be_read` makes the allow list a directory (P-M5). Ported as U20 to U23, all killed; the reviewer's own four are killed too |
| R1 | CONTRIBUTING: "any line break Python's `str.splitlines()` knows, such as a CR, a form feed or U+2028, ends a line" | wording, the reviewer's exact fix |
| S1 | Taken: the docstring of `test_failed_inspection` states the behaviour checked | wording |
| S2 | Taken: `first_message()` keeps "its first line (any line break ends it)" | wording |
| S3 | Taken: a parser exception without a message adds no empty `: ` | `test_a_parser_error_without_a_message`. Fails first. Mutant U19 |
| S4 | Taken: "from any directory of the clone outside a submodule", in the docstring and in CONTRIBUTING | wording |

## R990-5 (external)

| finding | the construction at the head | proof |
|---|---|---|
| F1 MAJOR: root discovery can inspect another repository | As R989-5 F4: every entry point (`check_syntax.py`, `check_public_text.py`, `run_host_tests.sh` and `check_defconfigs.sh`) keeps every byte of the top directory's name. Only git's own newline is removed. A failure to find or enter it is one line, with no traceback | `TopDirectory.test_each_check_inspects_its_own_tree`, beside a sibling clone whose tree holds a home path and a broken source that a wrong root would find; and `test_a_top_directory_that_is_not_there`. Mutants U9 to U12. Probes P1, P2, P1b, P2b and P2c: each inspects its own tree. The controls are unchanged |
| F2 MINOR: the shell path bypasses `shown()` | The summary names the shell's path through `shown()` | `test_the_shell_path_prints_on_one_line`. Fails first. Mutant U18. Probe P3: one line, the path quoted with `\n` |
| F3 MINOR: a failed pin read becomes a passing verdict | `sed`'s status is checked apart from its output. Its standard error goes to a file, and a failure stops the run before any clone: `defconfigs: cannot read fetch.sh: …`, exit 2. With `BUILDROOT` given, `fetch.sh` is not read, and the first line says so | `test_failed_pin_read`: a `sed` that prints the whole pin, or nothing, and then fails; exit 2 and that one line each time. Without `fetch.sh` and with `BUILDROOT` given, the run goes on and says so. Fails first (3 cases). Mutants U7, U8. Probe P4: exit 2, one line |
| S1 | Kept as a stated limit: a reused clone must still be at the pinned tag, and local edits to it are not refused | none |

## The reviewers' scripts

`reviewer-probes.txt` runs each of them unchanged at the head, then at round 5's head. Three results at the head differ from what the scripts expect, each by construction:

- R989-5's `mutants_r989_5.py` marks two rows STALE because their target lines were rewritten. S-M10 is the reviewer's proposed `removesuffix` fix, which the head now holds. P-M1's `git` from the current directory is now the `chdir` to the top, which row T3 holds and the tests kill. The other 25 are killed.
- R990-5's `probes.py` asserts that each defect reproduces, so at the head it stops at P1, which no longer gives a traceback. A copy with its asserts made into no-ops prints every case at the head. The diff is shown in the receipt, and each case gives the result in the table above.
- R990-5's `mutations.py` stops at M06, because its target, the `chdir` line, was rewritten; row T3 holds that behaviour, and the tests kill it. M01 to M05 are killed first. A copy that reports a missing target as STALE and goes on kills M07 to M10 too. The diff is shown in the receipt.

## Carried

The reviewers' pending duties stand. Retarget this pull request after #32 merges. Apply the ruleset only after #33, #32 and #34 merge. The twelve existing private-range lines and `remove-usb.sh` wait for the maintainers' decisions.
