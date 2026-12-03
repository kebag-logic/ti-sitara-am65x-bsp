# Round 3 findings: fix and proof, round 4

Head `7ddcf2efd3ab398d476d261915963b46d8f3444f` on base `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`. Round 3 head: `015799d`.

Round 3 read the image's service scripts with bash's own parser on the host. Both reviews showed that this cannot establish what the round claimed: a skipped command, an alias or a function the script defines changes what runs, and the reader itself ran image code. Each fix of one construct left the next open. So round 4 removes the class instead of the instances.

- `tests/virtual/shell-functions.sh` is deleted. Nothing from the image is parsed, sourced or run on the host.
- `tests/virtual/profile-pins.txt` lists each version of the three service scripts the profile edits: its name, the sha256 of the whole file, and the first and last line of its `start()`. A line records a maintainer's reading of that exact file.
- The profile hashes the image's script. A version not listed is refused with one line that names the script and its sha256, before any change. A listed version has exactly those lines replaced; every other byte is kept. The only check on a pin is that its lines are `start() {` and `}`, which catches a mistyped pin.
- `profile.txt` names the sha256 of each script it edited and the lines it replaced. `docs/virtual-testing.md`, "How the profile checks a script", states this contract.

The evidence for each finding:

- "Fails first": the round 4 test fails against round 3's `tests/virtual` (`failing-first.txt`: 162 cases in 9 tests).
- "Probes": `probes-r3-vs-r4.txt` runs the 16 constructs of R987-3-F1/F2 and R988-3-F01 to F03 at three positions in each of the three scripts, 144 rows, through both rounds. Round 3 accepted 49 and ran the probe's command on the host in 27. Round 4 accepted 0 and ran 0.
- "Mutants": the ids in `mutants.py`; all 57 are killed (`mutants.txt`).

## R987-3 (internal)

| finding | fix | proof |
|---|---|---|
| F1 MAJOR the guard accepts a `start()` that control flow bypasses | the reader is deleted. A script is edited only when its exact version is listed, so `unset -f`, an alias, a redefinition in `else`, after `\|\|`, in `until` or in a `case` arm, `exit` and `exec` all make another version, which is refused unchanged | `Profile.test_unlisted_versions_are_refused_unchanged`: each construct of `VERSION_PROBES` before the dispatch, after the first closing brace and on `start()`'s line, in each of the three scripts, 144 cases, plus a one-byte comment change. Each case asserts the one-line refusal with the sha256 and the script byte-identical. Fails first. `probes-r3-vs-r4.txt`. Mutants R1 and R2 |
| F2 MAJOR a script that defines `printf` or `__vt_debug` runs its code on the host | the same construction: no image script is evaluated on the host | the same test asserts that a marker file, which the probes `printf()`, `echo()`, `__vt_debug()`, `[()` and a bare `touch` would create, never appears. `Profile.test_a_listed_version_is_never_run`: a listed version holding a top-level `touch` and a `printf()` is edited and never run |
| F3 MINOR the self-tests do not pin the reader's guards and preparation's error kinds | the reader's guards are deleted with the reader. I03 and I04: a corrupt CRC (`gzip.BadGzipFile`) and corrupt deflate data (`zlib.error`) are cases of their own, and each error is named. U01: a QEMU killed by a signal is a `boot` case; `boot`'s status branch is written so that U01 applies as you wrote it. The module docstring lists what the suite pins, each with a failing case, and claims nothing for "every refusal" | `reviewer-mutants-r987-3.txt`, your `reviewer_mutants_r3.py` loaded unchanged: 12 of 12 valid mutants killed, I03, I04 and U01 among them. S01 to S18 name the deleted file. C01 to C03 and I06 name rewritten lines and are re-pointed as C01p to C03p and I06p, all killed. The profile's four refusals each have a case: two inittab refusals, an unlisted version and a mistyped pin (mutant R16) |
| F4 MINOR a profile refusal is not always one line | refusals now come only from the profile's own `die`: one line with the script's name and sha256, and no host path | every refusal case asserts stderr equal to that one line (`Profile.refused`) |
| F5 MINOR `boot`'s exit-2 reason points to a log that is never written | `Machine.qemu_output()` gives where QEMU's messages are: "QEMU's reason is above" in `boot`'s interactive mode, `see <report>/qemu.log` otherwise. A start failure names QEMU's exit status and that place once QEMU has run | `StartFailure.test_boot_exits_2_when_qemu_gives_no_guest` asserts the exact line for a missing QEMU, `false`, a QEMU killed by a signal and `true`. `StartFailure.test_missing_and_failing_qemu` asserts the whole message in report mode. Both fail first. Mutant R15 |
| F6 RESIDUE the doc lists only `vlan_up()` | the profile no longer looks for any function: a listed version is read whole, so the helper list is gone from the doc | `docs/virtual-testing.md` |
| F7 RESIDUE two wordings | the `READ_S` comment went with the reader. `boot` prints your wording, "boot: QEMU exited with status N (QEMU's reason is above)", and "boot: QEMU was killed by signal N" | `StartFailure.test_boot_exits_2_when_qemu_gives_no_guest` |
| S1 SUGGESTION `identify()` in two branches | taken. When ADP marks the index valid, it must name an IDENTIFY control, and that control is tested; otherwise exactly one IDENTIFY control is allowed | `Checks.test_identify_control_boundaries`: a valid index naming the first, an interior and the last of controls 0, 2 and 4, each asserting the index SET_CONTROL used. Mutants M19, N14, N15 |
| S2 SUGGESTION small items | `UnicodeDecodeError` dropped, with a comment that `ValueError` covers it. A decompression error is named by module and class (`zlib.error`, `gzip.BadGzipFile`, `lzma.LZMAError`). The double blank line and the reader's items went with the rewrite | `Inputs.test_damaged_compressed_input_is_an_input_error` asserts each name. Mutant R14 |
| S3 SUGGESTION `sh -n` depends on the host's `sh` | nothing parses an image script any more | none needed |

## R988-3 (external)

| finding | fix | proof |
|---|---|---|
| R3-F01 MAJOR the reader executes input-defined code on the host | the reader is deleted (as R987-3-F2) | the marker cases above; `probes-r3-vs-r4.txt`, "host ran": 27 at round 3, 0 at round 4 |
| R3-F02 MAJOR skipped commands do not establish an active interface | a version is edited only when a maintainer has read it and listed its sha256 and `start()` lines; any other version is refused before any change. A reachable `start()` in an unlisted version is refused too, on purpose: it is read, then listed | `exit 0`, the alias that runs more, the `while false` loop and the other constructs are rows of `Profile.test_unlisted_versions_are_refused_unchanged`. `Profile.test_a_pin_must_name_start` refuses a pin whose lines are not `start() {` and `}` |
| R3-F03 MAJOR the preservation check drops functions it promises to keep | the edit replaces the pinned lines and copies every other byte, so nothing outside `start()` can change; a version whose `start()` lines hold more than `start()` is not listed | `Profile.test_avb_stack` asserts the bytes before and after `start()` byte-identical for each script. Your same-line `echo()` is the "echo defined" row after the first closing brace: refused unchanged. Mutants R6 and R7 |
| R3-F04 MINOR the IDENTIFY tests select only the last control | cases for the first, an interior and the last control | `reviewer-mutants-r988-3-ports.txt`: OWN-index, re-pointed at the line that now takes ADP's index, is killed. Your `mutations.py`, run as published with this round's `mutants.py`, kills all 57 published mutants and E1 to E5 (`reviewer-mutants-r988-3.jsonl`) |

OWN-cache needs no port: round 4's `_recorded()` catches `(OSError, ValueError)`, your mutant's text. Its probe, a record that is not UTF-8, gives a fresh prepare (`reviewer-mutants-r988-3-ports.txt`).

## Round 2 findings still open at round 3

R2-F02, guards that take changed or inactive text for the interface, is closed by the same construction: no guard reads the script's text any more, only its sha256.

S1, the `README.pb2-ethcap.md` reference that PR #32 renames, stays a merge-order duty, open on purpose.

## How the reviewers' scripts ran at this head

- `reviewer_mutants_r987_3_on_r4.py` loads R987-3's `reviewer_mutants_r3.py` unchanged for its mutant list. Its own `main()` stops at the first row whose file round 4 deleted, so the wrapper judges each row as its `run_one` does and reports such rows as DELETED.
- R988-3's `mutations.py` ran as published.
- `reviewer_mutants_r988_3_ports.py` holds the OWN-index port and the OWN-cache probe.
