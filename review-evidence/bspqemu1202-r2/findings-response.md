# Round 1 findings and their fixes

Round 2 is commit `b45eb5cf0996` on top of round 1's `3b72340997a6`. Each row names the fix and the proof.

The proof is either a self-test in `selftest.py` or a mutant in `mutants.txt`, which the self-tests kill. Run `mutants.py` to replay the mutants.

## Internal review [R987], round 1

| finding | fix | proof |
|---|---|---|
| F01 MAJOR: prepare failures gave a traceback and exit 1, and the profile's refusal was lost | `image._run` turns a missing tool, a failed tool and a bad kernel configuration into an input error. Its message carries the last five lines of the tool's own error output. `run.py` prints it on one line and exits 2. | `Prepare.test_profile_refusal_reaches_the_user`, `Prepare.test_corrupt_tarball_exits_2`, `Inputs.test_missing_tool_is_an_input_error`; M28, M33; `probes.txt` |
| F02 MINOR: a QEMU that cannot start gave a traceback and exit 1, and left its sockets behind | `Machine.start` stops what it opened, then raises a `MachineError` with QEMU's exit status. `smoke` and `boot` print it and exit 2. A frame socket that cannot bind also cleans up. | `StartFailure` (three tests); M29, M30, M31; `probes.txt` |
| F03 MINOR: two SKIPs did not name the missing component | A check that needs an earlier one repeats that check's SKIP reason. If the earlier check FAILed, it says so and names it. | `Checks.test_public_image_skips_what_it_lacks`, `Checks.test_a_failed_check_blocks_the_ones_after_it`; M4, M24 |
| F04 MINOR: the self-tests asserted verdicts only, and M1 to M5 survived | Every defect now asserts its FAIL reason, and every SKIP asserts its detail. New cases: the error tail cut inside the banner, the `avb-gptp.sh` refusal, and replies to another controller or naming another target. | `mutants.txt`: M1 to M5 and all 33 mutants KILLED |
| F05 MINOR: the profile replaced `avb-shaper.sh` without checking it | The board's whole `start()` must equal the text the profile expects. `start()`, `vlan_up()` and the dispatch must each appear once. The rest of the script is kept, and the new `start()` calls the board's own `vlan_up`. | `Profile.test_profiled_shaper_makes_only_the_vlan` runs the profiled script with stub `ip` and `tc`; `Profile.test_refusals`; M25 |
| F06 MINOR: the doc's list of profile changes was incomplete | The list now holds `dmesg -n 1`, the replaced `interfaces`, the `fstab` change, `S41ptp0prio` and the four AVB files. | `docs/virtual-testing.md`, "What the profile changes" |
| F07 MINOR: "What a PASS proves" claimed more than the checks verify | The section now claims only what the checks verify. The missing comparisons were added: AEM destination, source and target, the descriptor returned, and the ADP reply's destination. | `Checks.test_each_defect_fails_its_check_for_its_reason` (`wrong-target`, `wrong-source`, `wrong-destination`, `wrong-descriptor-index`, `adp-unicast`); M8, M9, M10, M13, M20 |
| F08 MINOR: dead code and a false docstring | The unused imports are gone. `available_index` was dropped. `entity_capabilities`, `identify_control_index` and `target_entity_id` now have readers, and the docstring is true. | an unused-import scan of the six modules finds none; M8, M19 |
| F09 MINOR: missing names and why-comments | `stage-root.sh` names `eth_mac` and `usb_mac`. `machine.py` says why the guest needs `hugepages=16` and `panic=-1` with `-no-reboot`. `required()` and `Result` have docstrings. | the four places in the diff |
| S2 | The guest cache key covers `image.py` and `kernel/virt.config` too. | `image._stamp` |
| S3 | `Console.close` joins the reader thread before it closes the log. | `machine.Console.close` |
| S1 | Left open on purpose: whichever of this PR and #32 merges second updates the `README.pb2-ethcap.md` reference. | merge-order duty |

## External review [R988], round 1

| finding | fix | proof |
|---|---|---|
| F1 MAJOR: an incomplete kernel banner escaped redaction | If a banner is cut before its closing parenthesis, everything after the opening parenthesis is withheld. This holds at end of stream, at a timeout and at the error tail's cut. Report details are redacted too. The checks still read the raw stream. | `ConsoleLog` (six tests); M2, M7, M32; three real-guest console logs show the placeholders |
| F2 MAJOR: profile drift checks accepted changed service interfaces | Each AVB change needs its exact active text, once. `avb.env` needs one `AVB_XSK=` line. `avb-gptp.sh` needs its one `exec` line, active and not in a comment. `milan-bridge.sh` needs the three consecutive `-D`, `-E` and `-C` lines, and no more. The shaper is covered under R987 F05. The doc now lists `S41ptp0prio` and the console log level. | `Profile.test_refusals` (renamed variable, other shaper, second `start()`, gPTP only in a comment, gPTP twice, three `-D`, no `-C`, no `AVB_XSK`); M3, M25, M26, M27 |
| F3 MAJOR: invalid AEM replies could produce an all-PASS result | An AEM reply counts only if it goes to this controller from the entity's MAC, names the entity, and is a response to the command sent. The `sv` and version bits must be zero in ADP and AEM. READ_DESCRIPTOR must return the configuration, type and index asked for. Descriptors shorter than their fixed fields are refused. So are counts that overlap the CONFIGURATION header, and a `values_offset` outside the CONTROL descriptor. Independent wire vectors were added. | `Codec.test_wire_vectors`, `Codec.test_malformed_adp_is_refused`, `Codec.test_descriptor_of_checks_what_was_asked`, `Codec.test_descriptors`; defects `wrong-target`, `wrong-source`, `wrong-destination`, `nonzero-version`, `wrong-descriptor-index`, `counts-overlap-header`, `short-control`; M5, M8 to M18 |
| F4 MAJOR: IDENTIFY read descriptors from configuration 0 | `aecp-descriptors` keeps the current configuration, and `identify` reads every CONTROL descriptor in it. `current_configuration` must be below the configuration count. | `Checks.test_controls_are_read_in_the_current_configuration`: current configuration 1, IDENTIFY only there, both reads name configuration 1; `no-identify` FAILs; M14, M18 |
| F5 MINOR: two SKIPs did not name the missing component | As R987 F03. An earlier FAIL is reported as a FAIL, never as an absent component. | as R987 F03 |
| F6 MINOR: staging failures escaped the documented error interface | As R987 F01 and F02: exit 2 and one line of reason. A tool's own error output is cut to five lines. | as R987 F01 and F02 |
| F7 MAJOR: an unrelated gadget-up error was reported as the expected binding refusal | Every status line must be present. A failed `gadget-up` counts only if the kernel logged its refusal of the absent UDC during that run. Teardown must succeed. | defects `gadget-binds`, `gadget-unrelated-failure`, `gadget-missing-status`, `gadget-teardown-fails`; M21, M22, M23; the public image's gadget PASSes, the kernel's refusal seen |
| F8 MINOR: source traceability and dead imports | `docs/virtual-testing.md` defines requirements VT-1 to VT-7, and the script headers cite them. The unused imports are gone. The CONTROL scan limit (64) states why. | the diff; the unused-import scan |
| F9 MINOR: IDENTIFY pointed at the wrong 2021 clause | The code and the PR body cite 7.3.5.2. The table number was dropped: it could not be checked against the 2021 text here. | `avdecc.CONTROL_TYPE_IDENTIFY` |

## Validation beyond the self-tests

The smoke set ran at this head on the public release image: 2 PASS, 4 SKIP, exit 0, the same as CI.

It also ran on two unreleased Milan bridge RAUC bundles. The current build passes all six checks under `--require all`. The earlier build, with the known control-relay defect, fails `relay-untag` and nothing else.
