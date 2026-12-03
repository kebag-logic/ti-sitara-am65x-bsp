# Round 5 findings: fix and proof, round 6

Head `cdc6bfdcccd74520c28beb48591f23f46e0ff064` on base `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`. Round 5 head: `451a858`. Round 6 adds one commit.

Both round 5 reviews found the same MAJOR: the link rule held for the paths it listed, not for every path the profile writes. Round 6 makes the rule a construction rather than a list. The maintainers' path-containment instruction applies to every name an input chooses for the host to open, and round 6 meets it there too:

- **The profile.** `checked()` checks a path below ROOT before it is read or written. It refuses a symbolic link in any part, a `.`, `..` or empty part, a non-directory on the way, and anything at the end that is not a regular file (or not a directory, where one is needed). `put()` is the only way the profile writes a file below ROOT: it checks the path, then writes standard input there. Files are built in the profile's own `mktemp -d` directory and then put in place. So no temporary name is ever created below ROOT. A structural test holds the construction: every write below ROOT in the script's text is `put()`, `note()`, or a `mkdir` or `chmod` of a path checked just before.
- **Names an input chooses.** `image.py` opens three such names: a RAUC bundle's rootfs filename, `/boot/Image` of a staged root, and the kernel an `extlinux.conf` names on a FAT partition. `plain_name()` refuses a NUL, an empty name, an absolute name and `..`. `inside()` then resolves the name with `os.path.realpath` and requires `Path.is_relative_to` the resolved root. A name that leads out through a symbolic link is an `InputError`, and the file it names is never opened. Tar members are left to GNU tar, which refuses `..` members and members below a symbolic link, and strips a leading `/`. A test holds that too.

The evidence for each finding:

- "Fails first": the round 6 test fails against round 5's `tests/virtual` (`failing-first.txt`: 106 cases in 13 tests, no shim). Its header names the failures that only show a missing interface.
- "Mutant": a row of `mutants.py`. All 96 are killed at the head (`mutants.txt`), with dash on `PATH`.
- "Probe": the reviewers' own probe and mutant scripts, run unchanged on round 5's tree and on the head (`reviewer-probes.txt`).

## R987-5 (internal)

| finding | the construction at the head | proof |
|---|---|---|
| R5-F1 MAJOR: five written paths unchecked (`/etc/virtual-test/profile.txt`, `early`, `ready`, `/etc/inittab.vt`, `/etc/fstab.vt`) | As above. `profile.txt`, `early` and `ready` are written with `put()`. `/etc/virtual-test` is checked as a directory before `mkdir -p`. The new `inittab` and `fstab` are built in the private directory and put in place, so `.vt` names are never used. The header, the docs and the PR body now state the rule as the script holds it: every path read or written, and every directory on the way | `test_no_path_is_read_or_written_through_a_symbolic_link`: all 19 paths the profile reads or writes, each directory on the way included. Each is tried as an absolute link, a relative link out through `..`, a relative link inside the root, and a dangling link. Each is refused with one line, the link, its target and the host file unchanged. `test_temporary_names_are_never_written`, `test_only_put_and_note_write_below_root`. Fails first (78 cases). Mutants S14, S20 to S23, and the reviewer's K1 (ported as K1p) and K2. Probe: `no_link_gap_probe.sh` reports every case untouched: `early`, `profile.txt` and `ready` are refused with one line, and the `.vt` names are never written |
| R5-F2 MINOR: `test_shipped_pins` checks a weaker rule than the profile | `test_shipped_pins` applies the profile's own rule: four fields, `\A[1-9][0-9]*\Z` for both numbers, `first < last` | the reviewer's `039 62` edit fails the test. Mutants S31 (a leading zero) and S32 (a fifth field) |
| R5-F3 MINOR: conditional expressions used as statements | One helper, `remove(path)`, with a docstring, removes a file, link or directory. The loop names say what they hold | readability; the suite passes |
| RES-A | The docs and the header of `profile-pins.txt` state the whole rule: four fields, decimal line numbers from 1, no leading zero | wording |
| RES-B | The docs state the third criterion of `profile-pins.txt`: nothing at the top level of the file redefines, unsets, aliases or bypasses `start()` | wording |
| RES-C | The header lists every tool the profile needs: `sha256sum`, `awk`, `grep`, `head`, `tail` and `mktemp` | wording |
| RES-D | The PR body reads: "then `tests/virtual/public-image.sh` moves to it and CI requires every check" | wording |
| SG-A | Taken: a FIFO, device or other non-regular file where the profile reads or writes a file is refused, not waited on. So is a file where it needs a directory | `test_a_path_that_is_not_a_file_or_directory_is_refused`: FIFOs at `/etc/fstab` and at a service script, files at `/etc/init.d` and `/etc/virtual-test`, a missing `/etc/network`. Fails first: round 5 waits on the FIFO until the test's timeout. Mutants S15, S16, S33 |
| SG-B | Taken: the fstab is rebuilt with `awk '!/^\/dev\/mmc/'`, so an fstab of SD card lines alone is emptied, not a failure | `test_an_fstab_of_sd_card_lines_alone`. Fails first. Mutant S19 |
| SG-C | Taken: the console wait is bounded. The `silent` case asserts that the failure comes within `CONSOLE_WAIT` plus one second | the reviewer's K16 is killed |
| SG-D | Taken: `qemu_end(None)` explains "was stopped" in its docstring, and the message shows `CONSOLE_WAIT` with `:g` | the reviewer's K12, ported as K12p, is killed |
| SG-E | Taken: the `__vt_debug` probe is dropped | none |
| SG-F | Taken: every pin refusal starts with the same `$where` prefix | `test_a_pin_must_name_start` asserts the span refusal's whole line |

## R988-5 (external)

| finding | the construction at the head | proof |
|---|---|---|
| R5-F01 MAJOR: the link refusal does not cover every output path | As R987-5 R5-F1 | the same tests and mutants. Probe: `profile_contract_probe.py`, under this host's `sh` and under Debian's dash 0.5.12-2. The six `/etc/virtual-test` cases are refused with one line, and the four `.vt` cases are never written. Every outside sentinel is unchanged. R988-5's `virtual-test-guard` mutant is row K1p, killed |
| R5-F02 MINOR: malformed pin diagnostics expand backslashes | `die()` prints with `printf '%s\n'`, so a field is shown as it is, under any shell | `test_a_pin_must_name_start` gains `\n` and `\c` in each field, under every shell present: `sh`, `dash` and `bash`. Each is one line. Mutant S18 restores `echo`, and dash kills it. Probe: both shells, one line for each malformed pin; `2 4` still succeeds and keeps mode 0750 |

## The reviewers' scripts

`reviewer-probes.txt` runs each of them unchanged, on round 5's tree and on the head. Results at the head that differ from what the scripts expect, each by construction:

- R987-5's `own_mutants.py` reports K1, K8, K10 and K12 NOT APPLIED, because their target lines were rewritten. Each is ported to the line that now holds its behaviour (K1p, K8p, K10p, K12p in `mutants.py`), and each is killed. The other 12 are killed.
- R988-5's `own_mutants.py` kills `name`, `cache-pin`, `link` and `status`. It then stops on an assertion at `virtual-test-guard`, whose target line was rewritten. That mutant is K1p. Its `link` row names the round 5 test, which this round renamed. `selftest.py` runs the whole suite whatever names it is given, so that row is still a real kill.
- R987-5's `no_link_gap_probe.sh` and R988-5's `profile_contract_probe.py` report `rc=0` for the `.vt` cases. This is by construction: the profile no longer uses those names, so a link there is never followed, and the outside file is untouched.

## Carried

S1 stays open on purpose, a merge-order duty. `tests/virtual/public-image.sh` refers to `README.pb2-ethcap.md`, which PR #32 renames. Whichever of #32 and this pull request merges second updates it, and adds this guide to `docs/README.md`.
