# Round 2 findings: fix and proof, round 3

Head `93dba0f41617878c242e6f934aa629b73ee56266` on base `06de6d6738c45329ac37208e006464b1df76a0ce` (PR #32's round 5 head). Round 2 head: `a873c4d`, on `04ae310`.

Every rule follows the maintainers' ruling "gate by construction": file names and added lines come from git, defconfigs are resolved by Kconfig, and shell files are selected by a whole-word shebang match plus `file(1)`.

- "Fails first": the test fails against round 2's three scripts (`failing-first.txt`: 32 failures and 2 errors in 52 tests).
- "Mutants": the ids in `mutants.py`; all 61 are killed (`mutants.txt`).

## R989-2 (internal)

| finding | fix | proof |
|---|---|---|
| F1 a text file git calls binary is never scanned | the per-file diff runs with `--text`, keeping `--no-textconv`; docstring and CONTRIBUTING section 7 say so | `test_file_git_calls_binary_is_read`: a NUL byte, and a `-diff` attribute; fails first; mutant N6 |
| F2 a MAC right after `:` or `-` passes, undocumented | six pairs after a label (`MAC:`, `mac-`, `eth0-`) or after a separator that follows no hex word now count. After a hex word (`fe80:`, `2001:db8:`) or `::` they are read as part of an IPv6 address; docstring and CONTRIBUTING name that limit | `test_macs`; fails first; mutants N7, N8, P3, X2 |
| F3 some tracked shell files are never parsed | a shebang naming bash, sh, dash or ash as a whole word anywhere on the first line selects the parser, so env options, option arguments and settings need no parsing. Another word ending in `sh` (ksh, zsh, rbash, posh...) fails. A file `file(1)` calls a shell script while its first line names none of these fails. A `*.sh` without a shebang is parsed as sh; one naming another program fails | `test_every_shebang_form_*` (env `-u`, `-C`, `-S` forms, CRLF), `test_unparsed_shells_fail` (eight shells and an env form), `test_file_calls_it_a_shell_script`, `test_sh_name_*`; all fail first. The tracked `res/rootfs_overlay/root/remove-usb.sh` is parsed now: 20 sh scripts, 19 before |
| F4 the `${#modules[@]}` guard can never be false | `nullglob` around the glob; with no suite the script says so and runs none | `test_no_unit_tests`; fails first (round 2 ran `unittest test_*`); mutant N4 |
| F5 16 reviewer mutants survive | every one is killed or names removed code, below | `reviewer-mutants-r989-2.txt`; `mutants.py` set B |
| F6 the test headers' run command fails without the docs parser | each header gives `cd tools && python3 -m unittest <its suite>`, standard library only, and its exit status | read the two headers; the command passes in `selftest.txt` |
| F7 CONTRIBUTING, workflow headers and template disagree | one subset, CONTRIBUTING section 2: no `if:`, no cache, no action beyond checkout and upload-artifact (PR #33's `virtual-smoke` uploads its report). The headers here say checkout is their only action, within that subset. The evidence is each job's log plus any uploaded report; the template asks where both are | read CONTRIBUTING section 2, the three headers and the template's CI evidence comment together |
| F8 a spaced name is shown with a trailing tab | names come only from `git diff -z --name-only` since this round's rewrite; nothing reads patch headers | `test_name_with_a_space`; fails first |
| RS1 the executor procedure omits stacked branches | AGENTS section 4 now reads "cut the branch from `main`, or from the branch of the pull request it depends on (CONTRIBUTING section 1)". The paragraph is split in two, to stay within the 30-word gate | `docs` check: 0 findings |
| S1 a failing git prints several lines | one line: the first line of git's stderr, or its exit status when it printed nothing | `test_unknown_base`, `test_git_that_cannot_run_or_fails`; mutants N10, N11 |
| S2 an empty message reads "has 1 lines" | "the message is empty" | `test_commit_messages`; mutant R8 |
| S3 checkout pinned by a moving tag | all four workflows use `actions/checkout@11d5960a326750d5838078e36cf38b85af677262` (v4.4.0) | `checks.txt`; act and the signed local runner both ran it |
| S4 `tree` holds a describe string | renamed `release` | `tools/check_defconfigs.sh` |
| S5 the `bash --posix -n` line is not asserted | a bad sh script must print both the `(sh -n)` and the `(bash --posix -n)` line | `test_every_shebang_form_fails_on_bad_syntax`; mutant R1 |

R989-2-F5's mutants, at this head:

- Apply as published and are killed: C1, R11, R12, R13, R16.
- Ported to the rewritten code and killed: C2, R1 to R8, R15. R5 is ported twice (R5, R5b), since with whole words `python3` still matches `python3.12`; a bare `#!/usr/bin/python` case kills it.
- Removed by construction: R9 and R10 (patch-header paths) and R14 (the Kconfig symbol list).

## R990-2 (external)

| finding | fix | proof |
|---|---|---|
| F1 MAJOR valid env wrappers bypass shell parsing | as R989-2-F3: the whole-word match finds the shell in `env -S MARK=/tmp bash`, `-S -u MARK bash`, `-S -C /tmp bash`, `-S --chdir=/tmp bash`, `-u PAGER bash` and `-C / sh` alike. The header states the rule and its cost: a shell word that appears only in a setting is taken for that program, and the check then fails closed | each form fails with `if then` and passes with valid syntax (`test_every_shebang_form_*`); fails first; X1 ported (the match limited to the interpreter path) is killed |
| F2 git failures escape the one-line contract | `OSError` becomes "git cannot run: <reason>"; a failing git gives its first stderr line, or its exit status | `test_git_that_cannot_run_or_fails`: two stderr lines, a silent failure, a non-executable git, a git that is no program; `test_unknown_base`; `test_tool_errors_exit_2` keeps missing git and a malformed allow entry; mutants N9 to N11, P13 |
| F3 the test headers' instructions are incomplete | as R989-2-F6, with each suite's prerequisites (`file` and `sh` added) and its exit status | the two headers |
| S1 complete verification needs the private packet | `local-ci/` is the complete signed packet: the runner that produced it, every step log, timing, manifest, signature and key. README gives the route that prints MATCH from a fresh checkout | README, "Verifying the local CI run" |
| D1 trailing spaces in the template | removed | `git diff --check` clean (`checks.txt`) |

## Also in this round

- Rebased from `04ae310` onto `06de6d6`, as the maintainers asked. One conflict, in the CI paragraph of `docs/testing/documentation.md`: this change's sentence is kept, with #32's "three check commands". The merges with #32's newer heads `21f788b` and `ed7e72b` are clean (`checks.txt`).
- The defconfig check now has Kconfig as its only parser (ruling, item 3). An unset line passes only when Kconfig writes it back exactly, so an option without a prompt also fails, such as `BR2_SKIP_LEGACY`, which the environment sets. Round 2's symbol list let that one pass. The real-Buildroot probe in `checks.txt` shows all five cases.
- Seen, not changed: line 1 of `res/rootfs_overlay/root/remove-usb.sh` reads `cho "" > .../UDC`. That is a typo of `echo`: it parses, then fails at run time. It is outside this change.
