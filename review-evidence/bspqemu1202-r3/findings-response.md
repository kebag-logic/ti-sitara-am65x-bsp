# Round 2 findings: fix and proof, round 3

Head `015799d4887b0737b50a2a5c6feaf909d3eec438` on base `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`. Round 2 head: `b45eb5c`.

The profile follows the maintainers' ruling "gate by construction". A guard compares what bash parses, never raw text: `tests/virtual/shell-functions.sh` reads each script's function table with bash's own parser, and runs none of its commands.

- "Fails first": the test fails against round 2's `tests/virtual` (`failing-first.txt`: 13 of 42 tests, in 25 failing and 8 erroring cases).
- "Mutants": the ids in `mutants.py`; all 50 are killed (`mutants.txt`).

## R987-2 (internal)

| finding | fix | proof |
|---|---|---|
| F1 some prepare failures exit 1 with a traceback | damaged gzip or xz data (`EOFError`, `LZMAError`, `zlib.error`, `BadGzipFile`) is an input error: one line, exit 2. A cache record that does not read back whole, or has another shape, counts as stale, so the guest is prepared again. `--require` is checked while the arguments are parsed, so an unknown name is a usage error, exit 2, before anything is prepared | `Inputs.test_damaged_compressed_input_is_an_input_error` (truncated gzip, corrupt xz, gzip cut in half), `Prepare.test_tarball_gives_a_guest_and_is_reused` (three damaged records), `Inputs.test_unknown_required_check_is_a_usage_error`; all fail first. Mutants N9 to N12. R987-2's probes: P1 to P3 exit 2 with one line, P5 exits 2 with argparse's usage and the unknown name, and P4 prepares again, exit 0 (`reviewer-probes-r987-2.txt`) |
| F2 the `avb.env` guard refuses the myir-am62x image | the three changes key on the Milan bridge's scripts, and `avb.env` is never edited. An image without those scripts, such as the myir board's, keeps its services unchanged. The doc says so | `Profile.test_another_avb_stack_is_left_alone`, with the myir board's `avb.env`; fails first. P7 and both P8 probes: exit 0 |
| F3 the self-tests do not pin the round 2 conditions | a failing case for each survivor, each defect alone in an otherwise conforming guest | `reviewer-mutants-r987-2.txt`: R987-2's script, run as published, kills all 17 mutants whose text still exists. Its R12 to R15, R21 and R23 name code this round replaced. `mutants.py` ports R12 and R13 as N4, R14 as N1 and N7, R15 as N2, R21 as N16 and R23 as N12, all killed |
| F4 helpers without docstrings, raw offsets, an uncommented guest script | docstrings on every helper. `avdecc.py` names each offset with its clause (`COMMON_HEADER`, `AEM_PAYLOAD`, `ADP_IDENTIFY_CONTROL_INDEX`, `CONTROL_DATA_LENGTH_MASK`, the descriptor fields), and `selftest.py` builds its frame offsets from those names. The gadget script is `checks.GADGET_SCRIPT`, one commented step per line | R987-2's `undocumented.py` lists only constructors and `setUp` and `tearDown` (`checks.txt`) |
| F5 RESIDUE the shaper bullet says only `vlan_up` | the reviewer's text, split in two sentences: "`start()` keeps the board's `vlan_up` and its qdisc and class A file cleanup. It drops the TX channel, PHY, mqprio and CBS setup virtio lacks." | `docs/virtual-testing.md` |
| F6 SUGGESTION one list of checks | `SmokeSet.CHECKS` is the only list: `run()` and `run.py`'s `--require` both read it | `run.py`: `CHECKS = checks.SmokeSet.CHECKS` |
| F7 SUGGESTION more than one IDENTIFY control | when ADP marks `identify_control_index` valid, it must name one of the IDENTIFY controls, and that one is tested. Without a valid index, more than one IDENTIFY control FAILs, as nothing says which to test. The doc says so | `Checks.test_identify_control_boundaries`; fails first. Mutants N14 and N15 |

## R988-2 (external)

| finding | fix | proof |
|---|---|---|
| R2-F01 MINOR no-guest failures escape the exit-2 contract | damaged compressed input, as R987-2-F1. `boot` exits 2 with one line when QEMU cannot start or ends with an error status; it exits 0 when QEMU ends normally (Ctrl-A X, or the guest powers off). Socket cleanup is unchanged | `StartFailure.test_boot_exits_2_when_qemu_gives_no_guest`; fails first. Mutant N13. R988-2's `start-probes.py`: `boot` with `/bin/false` now exits 2 with one line, and leaves no socket directory (`reviewer-start-probes-r988-2.txt`) |
| R2-F02 MAJOR profile guards take changed or inactive text for the interface | each change replaces one whole function, `start()`, located by bash's parser. The reader sources the script with every command skipped, so a comment, a quoted string or a here-document defines nothing. The profile refuses, with one line, unless the script parses under `sh -n` and `bash -n`, and its parsed `start()` equals the board's. That `start()` must be a whole top-level command defined once, and the dispatch must run it alone. The shaper must also define `vlan_up()`. After the replacement, every other function and every top-level command must be unchanged. `avb.env` is never edited, so the compound assignment keeps every setting | `Profile.test_refusals`: 15 cases, each with its own reason, the quoted and here-document blocks among them; all fail first. `Profile.test_the_reader_runs_no_command`, `Profile.test_board_layout_is_accepted` (comments and layout may differ), `Profile.test_avb_stack` (`avb.env` unchanged). Mutants M3, M25 to M27, N1 to N7. R988-2's `probes.py`: the compound assignment keeps `AVB_CONTROL_RELAY=yes`, and both disabled quoted blocks are refused (`reviewer-probes-r988-2.txt`) |
| R2-F03 BLOCKER the public packet cannot pass `local_ci.py verify` | `local-ci/` is the complete signed packet: the runner that produced it, all 12 step logs, `timing.json`, the uploaded reports, the manifest, its signature and the public key. README gives the route that prints MATCH from a fresh clone | README, "Verifying the local CI run" |
| R2-S01 SUGGESTION more independent negative cases | each guard has its own defect in `Checks.test_each_defect_fails_its_check_for_its_reason`: `sv-set`, `unsolicited`, `other-command`, `gadget-teardown-fails` and `gadget-left-behind` among them | `reviewer-mutants-r988-2.txt`: E1 to E5 all killed |

## How R988-2's probes ran at this head

`probes.py` asserts that the profile refuses an `avb.env` that is absent, duplicated, commented or changed. This round never edits `avb.env`, so those four rows now assert the opposite: exit 0, with `avb.env` byte-identical. `reviewer-probes-r988-2-port.diff` is that change and nothing else. Every other probe runs as published.

## Also in this round

- `checks.txt` shows this head merged with PR #34's head: no conflict. #34's public-text and host-test checks and #32's documentation checkers pass on it. The host tests parse `shell-functions.sh` as bash and the four other scripts as sh.
- The smoke set ran at this head against the public release image and three unreleased Milan bridge RAUC bundles, with the results in `checks.txt`.
