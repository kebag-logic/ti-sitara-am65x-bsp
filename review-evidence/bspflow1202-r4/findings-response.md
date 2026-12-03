# Round 3 findings: fix and proof, round 4

Head `7c1521007db5a496b32089e331dfa82df4e26419` on PR #32's head `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d`. Round 3 head: `93dba0f`, on #32's earlier `06de6d6`. Round 4 rebases round 3 onto #32's current head unchanged (`e9d774c` holds round 3's tools), then adds one commit.

Each class of finding gets one construction, so that the class cannot come back:

- A parser is chosen by an exact table of six shebang lines, never by a pattern. `tools/check_syntax.py` holds the table, and `tools/run_host_tests.sh` calls it.
- Every command the syntax check runs has its status checked; a failure is one line and exit 1.
- Six colon- or hyphen-joined pairs count as a MAC wherever they stand: no context excludes them.
- Text with a UTF-16 or UTF-32 byte-order mark is refused.
- A file's type comes from its tree entry.
- Names keep their bytes.
- Commit messages are read from the commit objects with git's plumbing.

The evidence for each finding:

- "Probes": `probes-r3-vs-r4.txt` runs each reviewer counter-example through round 3's tools and round 4's, by exit status: 17 of 18 wrong at round 3, 0 of 18 at round 4.
- "Fails first": `failing-first.txt`, the round 4 tests against round 3's tools: 65 failures.
- "Mutants": the ids in `mutants.py`; all 70 are killed (`mutants.txt`).

## R989-3 (internal)

| finding | fix | proof |
|---|---|---|
| F1 MAJOR host-tests passes when `git ls-files` fails | the listing comes from `git ls-files --stage -z` through one helper, which checks git's status. A failure, even after partial output, is `syntax: FAIL (git ls-files failed: <git's first line>)` and exit 1 | `HostTests.test_git_that_fails`: a corrupt index, and a git that prints part of a listing then fails. Fails first. Probe row "git ls-files fails". Mutant W2a |
| F2 MINOR six pairs beside a separator still pass | the context exclusions are deleted. Every six-pair window counts, overlapping ones too, and only the address decides: universally administered unicast, not all-zero, not the documentation block. The smaller and stricter contract is in the docstring and CONTRIBUTING section 7: a key fingerprint or an IPv6 address written in pairs is refused too, so write it with a placeholder | `Lines.test_mac_wherever_it_stands`: each of your prefixes and suffixes, R990-3's, and a fingerprint whose third window is a MAC. Fails first. Probe rows "pxelinux.cfg/01-", "written at the factory", "-eeprom.bin", "port A-". Mutants N7, P3 and X2 (P3 and X2 put a boundary back) |
| F3 MINOR UTF-16 text is read, but nothing in it can match | a smaller contract: the check reads UTF-8. A file that starts with a UTF-16 or UTF-32 byte-order mark is refused, with "convert it to UTF-8". Text in another encoding without a mark is out of scope, which the docstring and CONTRIBUTING state | `Range.test_wide_text_is_refused`: UTF-16 LE and BE and UTF-32, clean or not. Fails first. Probe row "UTF-16 log". Mutants W4a and W4b |
| F4 MINOR round 3 behaviour that no test kills | a test for each. M1, the gitlink skip, became the mode check below. M2: a failing olddefconfig probe is a finding. M3: a repository-local textconv is not used. M4: see below. M5: a deleted file passes. M8, the word boundary, is gone with the table. M9: an empty WORK_DIR is a usage error | `reviewer-mutants-r989-3.txt`: your script, run as published, kills M2, M3, M5, M9 and M12. Its eight other rows name rewritten text; `mutants.py` re-points each: M1 as R989-3-M1p, M4 as R989-3-M4p, M6 as R989-3-M6p, M7 as R989-3-M7p, M8 as X1, M10 as P3, M11 as X2, M13 as R989-3-M13p. All are killed |
| F5 MINOR the header misstates a `.sh` file with another program's shebang | the rule and the header now agree. A `.sh` name whose shebang names Python, or a `.py` name whose shebang names a shell, fails | `HostTests.test_names_and_shebangs_must_agree`. Fails first. Probe row "report.sh naming python3". Mutant N3 |
| S1 SUGGESTION a CRLF shebang names no interpreter | taken: `#!/bin/bash\r` is not in the table, so it fails, naming the line | `HostTests.test_unlisted_shebangs_fail_by_name`. Probe row "a CRLF bash shebang". Mutant R4 |
| S2 SUGGESTION a non-UTF-8 name fails with a misleading cause | taken: git's output is decoded with surrogateescape, so a name goes back to git as git gave it | `Range.test_name_that_is_not_utf8`: a Latin-1 name holding a MAC gives the finding, not a git error. Fails first. Probe row "a Latin-1 name". Mutant W6a |
| S3 SUGGESTION singular forms | the defconfig line is now `FAIL (N lines; findings: K)`, and the syntax summary counts sources by language | `checks.txt` |
| S4 SUGGESTION exit statuses outside the header's contract; a reused clone not checked | taken: a failed clone exits 2 with one line. A reused clone must `git describe --tags --exact-match` to the pinned release, or the script exits 2 | `Defconfigs.test_clone_failure` and `Defconfigs.test_reused_clone_at_another_release`. Both fail first. Mutants W8a and W8b |
| S5 SUGGESTION headers | `privacy.yml` carries the subset sentence, `build.yml` wraps at one width, and `git()` has its docstring | the files |

M4, the `log.showSignature` behaviour, needed more than a test. With the option set and `--no-show-signature` removed, git log prints the verifier's line in front of the commit's id. The check then reads that line as the id, and the commit as a merge, so it skips the one-line rule. Round 4 lists commits with `git rev-list --parents` and reads each message with `git cat-file --batch`. These are plumbing, so no `log` setting adds to their output. `Range.test_local_signature_display_is_not_used` signs a two-line commit whose message holds a home path, with `log.showSignature` set, and asserts both findings. `signature-test-fail-first.txt` shows the test passing at round 3, which had `--no-show-signature`. It fails on round 3 without the option, and on round 4's first commit (still git log) without it. It passes on round 4. M4's text is gone, and `R989-3-M4p` puts git log back: killed.

## R990-3 (external)

| finding | fix | proof |
|---|---|---|
| F1 MAJOR an argument can select the wrong parser | the exact table: a first line is looked up byte for byte, so no word in an option, a setting or a path chooses a parser. Any other `#!` line fails, naming the line. A first line holding `#!` after a byte-order mark, NUL bytes or white space fails too | `HostTests.test_unlisted_shebangs_fail_by_name` (25 lines, your four `env -S` forms among them), `HostTests.test_table_shebangs_are_parsed`, `HostTests.test_shebang_after_other_bytes`. Probe rows R990-3-F1. Mutants H1, H2, H5, X1, R989-3-M6p, R989-3-M7p |
| F2 MAJOR discovery failures become empty, passing results | file(1) is dropped: with an exact table it adds nothing. git's status is checked as in R989-3-F1. A parser that cannot run is a failure of its own, with one line | `HostTests.test_parser_that_cannot_run`, `HostTests.test_git_that_fails`, `HostTests.test_tracked_file_missing_from_the_work_tree`. Probe row "file(1) fails" (round 4 no longer runs file). Mutants W2a to W2e |
| F3 MAJOR repeated separators hide a MAC | as R989-3-F2: no context excludes six pairs | `Lines.test_mac_wherever_it_stands` holds `MAC--` and `--`. Probe rows R990-3-F3 |
| F4 MAJOR an external gitlink makes the privacy gate fail | a file's type comes from its tree entry (`git ls-tree -r -z --full-tree`). Only a blob's content is read, so a submodule needs no object here; its name is still checked | `Range.test_submodule_whose_commit_is_absent`. Fails first. Probe row "an added gitlink whose commit is absent". Mutant W5a |
| F5 MINOR two negative paths lack tests | a failing olddefconfig probe is a finding (`Defconfigs.test_probe_failure`); a configured textconv is not used (`Range.test_local_text_conversion_is_not_used`) | `reviewer-mutants-r990-3.txt`: your `additional-mutants.py`, run as published, kills M1, M2 and the control C1 |

## Round 2 findings still open at round 3

R990-2-F1 and R989-2-F3, the parser choice, and R989-2-F2, the MAC context, are closed by the table and by the deleted exclusions. R990-2-F2 is closed by the checked statuses.

## Round 3 rows of `mutants.py` that round 4 removes

Eight round 3 rows name behaviour round 4 removed by construction, so they have no row. `mutants.py`'s docstring names each, with the reason:

- the shell and python word lists: H4, C2, R2, R3, R5b;
- file(1): N1, N5;
- the hex-word exclusion: N8.
