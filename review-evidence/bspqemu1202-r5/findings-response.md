# Round 4 findings: fix and proof, round 5

Head `451a8586b6d71aa798ad24b842518175a1990c1e` on base `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`. Round 4 head: `7ddcf2e`. Round 5 adds one commit.

Both round 4 reviews kept round 4's construction: nothing from the image is parsed, sourced or run on the host, and a script is edited only in a version whose sha256 is listed. Their findings are counterexamples to contracts round 4 stated. Round 5 makes each contract hold as written, and adds a test for each.

The evidence for each finding:

- "Fails first": the round 5 test fails against round 4's `tests/virtual` (`failing-first.txt`: 24 cases in 4 tests, with one name-only shim, named there).
- "Mutant": a row of `mutants.py`. All 70 are killed at the head (`mutants.txt`).
- "Probe": the reviewers' own probe scripts, run unchanged on round 4's tree and on the head (`reviewer-probes.txt`).

## R987-4 (internal)

| finding | the construction at the head | proof |
|---|---|---|
| F1 MINOR: a pin ending on another `}` line, or before its first line, passes; a malformed pin gives two lines | Before any change, the profile checks the pin line itself: four fields; two decimal line numbers of at least 1, by `case`, before `awk`, `head` or `tail` see them; line `first` is `start() {`; line `last` is the first line after it that is exactly `}`. Each refusal is one line. `docs/virtual-testing.md` and the header of `profile-pins.txt` state that rule; a `start()` holding a line that is exactly `}` cannot be pinned. The four shipped pins meet it | `test_a_pin_must_name_start`: the reviewer's cases A (`last` on `stop()`'s `}`) and B (`last` before `first`), `0`, `32x`, a leading zero, `-32`, three and five fields; each one line and the script unchanged. Fails first (8 cases). Mutants R3, R4, R5, S5, S6, S7. Probe: cases A to E now one-line refusals |
| F2 MINOR: an absolute symlink at a service script is neither refused nor edited | The profile follows no symbolic link. `no_link` walks each path it reads or writes below ROOT, every directory on the way included, and refuses a link with one line naming it. That covers the three scripts, the four init scripts it skips, `/etc/inittab`, `/etc/network/interfaces`, `/etc/fstab` and `/etc/virtual-test`, so the same class outside the delta is closed too. The real images' `/etc`, `/etc/init.d`, `/etc/network` and `/usr/sbin` are directories, and these files regular | `test_no_path_is_edited_through_a_symbolic_link`: six paths, each as an absolute link to a host file and as a relative link; refused with one line, the link, its target and the host file unchanged. Fails first (12 cases). Mutants S1 (the reviewer's OWN-1), S9, S10, S11. Probe: cases F and G refused |
| F3 MINOR: a start failure says `exit status None` or `-9` | One formatter, `machine.qemu_end()`, words how QEMU ended for `Machine.start()` and for `run.py boot`: `exited with status N`, `was killed by signal N`, or `was still running, and was stopped`. `start()` reads the status before it stops QEMU. The console wait is `CONSOLE_WAIT` seconds, and its message says so | `test_smoke_exits_2_with_how_qemu_ended`: smoke's whole line for a missing QEMU, one that exits 1, one killed by SIGKILL, and one that runs without opening its socket. Fails first (3 cases). Mutants S2 (the reviewer's OWN-2), S12, S13, R12, R13, R15. Probe: `hang` and `killed` lines as above |
| RES-1 | The comment reads "Constructs that change what a pinned script runs, each added to it." | wording |
| RES-2 | The label reads "a function named __vt_debug defined" | wording |
| RES-3 | `run.py`'s docstring is rewrapped to its width | wording |
| RES-4 | "`tests/virtual/public-image.sh` moves to it"; `selftest.py`'s docstring says "What it covers" | wording |
| SG-1 | Taken: the `chmod 755` is gone. The script is rewritten in place, so it keeps the image's mode; the docs say so | `test_the_mode_is_kept` (0750 stays 0750); the fixtures are written 0755. Mutant S8 |
| SG-2 | Taken: "To add a pin for a new version", three steps, in `docs/virtual-testing.md` | wording |

## R988-4 (external)

| finding | the construction at the head | proof |
|---|---|---|
| R4-F01 MINOR: no test binds a pin to its script's name | Production was correct; the test was missing | `test_a_version_is_listed_for_its_own_name`: the gPTP fixture's sha256 and lines listed under `milan-bridge.sh` only; refused, unchanged. Mutant S3 (the reviewer's OWN-name) killed |
| R4-F02 MINOR: no test covers a pin removed after a guest was prepared | Production was correct; the test was missing | `Prepare.test_a_removed_pin_makes_the_guest_again`: a guest prepared under a pin is reused while the pin stands; with the pin removed, prepare does not reuse it, runs the profile again, and refuses. Mutant S4 (the reviewer's OWN-cache-pin) killed. Probe: `cache_probe.py` |
| R4-F03 MINOR: `GPTP_EXEC` is dead | Removed | the suite holds no unused module constant |
| R4-S01 | Taken in F1's form: the docs state the exact rule and its limit | as F1 |
| R4-R01 | R987-4's RES-1 wording, which covers the same line | wording |
| R4-R02 | The PR body says the image's scripts are no longer parsed, sourced or run on the host | wording |

## Carried

S1, the reference to `README.pb2-ethcap.md` that PR #32 renames, stays open on purpose: whichever of #32 and this pull request merges second updates it.
