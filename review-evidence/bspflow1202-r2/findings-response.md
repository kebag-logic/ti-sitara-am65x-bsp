# Round 1 findings and their fixes

#32 moved from `a60a3c2` through `d8037dd` to `04ae310` during this round. Round 2 is three commits on `04ae310`:

- `2f5f61c` is round 1's `ebd7f92` rebased. One line of `docs/testing/documentation.md` is merged with #32's: the `docs` workflow now installs the pinned parser first.
- `efb39e1` fixes the findings below.
- `a873c4d` follows #32's new parser, markdown-it-py 4.0.0. The `docs` job installs it with `--require-hashes` into a virtual environment. `host-tests` leaves the parser's tests to `docs`.

`a873c4d` also corrects CONTRIBUTING section 2: the base SHA is the workflows' only expression, and runner paths come from `$RUNNER_TEMP`.

Each row names the fix and its proof. A proof is either a test in `tools/test_public_text.py` or `tools/test_host_scripts.py`, or a mutant in `mutants.txt`, which those tests kill. Run `mutants.py` to replay the mutants.

`checks.txt` shows the new tests failing against round 1's scripts, and the defconfig probes against Buildroot 2026.05.

## Internal review [R989], round 1

| finding | fix | proof |
|---|---|---|
| F1: an unset line for an unknown or renamed symbol passed | An unset line is met only when the symbol has no value and names a current Kconfig option: one defined in Buildroot or the external tree, outside Config.in.legacy's legacy menu. Each dropped line now says why, and both branches have why-comments. | `Defconfigs.test_unset_unknown`, `test_unset_legacy`, `test_unset_overridden`; D1, D2, D4; the Buildroot 2026.05 probe in `checks.txt` |
| F2: an added line starting with `++ ` was read as a file header | Headers are read only between a file's `diff --git` line and its first hunk. Every hunk line starting with `+` is checked, and the file it names stays right. | `Range.test_added_line_that_looks_like_a_header`; P4 |
| F3: home paths without a slash and addresses with leading zeros passed | A home path runs to the end of its path component, slash or not. Dotted quads are read octet by octet, as decimal. The wrong comment is gone. | `Lines.test_home_paths`, `Lines.test_private_addresses`; P7, P8 |
| F4: commit messages and added file names were never scanned | Both are now scanned for every shape, merge messages included. CONTRIBUTING sections 2 and 7 say so. | `Range.test_file_names_and_commit_messages_are_scanned`, `Range.test_merge_message_is_scanned`; P9, P10, P11 |
| F5: a malformed allow entry or a missing git gave a traceback and exit 1 | Both exit 2 with one line. For an allow entry, the line names the file and line number. | `Lines.test_malformed_allow_entry`, `Range.test_tool_errors_exit_2`; P12, P13 |
| F6: three mutants survived | New cases: a URL's `/home/` page and `/srv/home/<name>/`, six pairs inside an IPv6 address or a longer hex run, and a base that moved after the fork point. | `mutants.txt`: P1, P2, P3 KILLED |
| F7: no self-checking test for `check_defconfigs.sh` or `run_host_tests.sh` | `tools/test_host_scripts.py` runs a copy of each script in a disposable repository. A stub Makefile stands in for Buildroot. `host-tests` runs it. | 13 tests; D1 to D7 and H1 to H7 KILLED; they fail against round 1's scripts (`checks.txt`) |
| F8: missing why-comments and incomplete headers | (a) The by-id pattern is written with groups, and a comment says why. (b) The all-zero MAC is named in code and docstring. (c) A comment says when a base is empty or all-zero. (d) `build.yml` points at the Build section of the guide. (e) `tests/virtual/` is marked as arriving with #33. (f) Every header says what it needs. | the diff |
| F9: "the signed local runner" was never defined | The workflows and the template no longer name it. CONTRIBUTING section 2 states the subset any local runner must reproduce. The signed runner stays the evidence tool of this archive. | the diff; the docs checks |
| F10: "16 tests" was wrong | This round's tally: 34 tests in the two suites of this change (21 and 13), which `host-tests` runs. `docs` runs #32's 50 parser tests. | `selftest.txt`, `act/steps.txt` |
| S1 | CONTRIBUTING section 9: the ruleset requires no approving review, so maintainers keep the two-review bar. | the diff |
| S2 | The clone no longer prints detached-HEAD advice. The exit codes are documented. The tree's tag is printed beside the `fetch.sh` pin, and a `BUILDROOT` that is not a Buildroot tree exits 2. | `Defconfigs.test_usage_errors`; D6, D7 |
| S3 | The `Platform` lens names CI workflows. CONTRIBUTING section 1 describes a pull request stacked on another. | the diff |
| S4 | CONTRIBUTING section 7: twelve lines in eleven tracked files already hold private-range addresses, and a change to one needs a maintainer's decision. | the diff |
| S5 | The docstring and CONTRIBUTING section 7 name the MAC forms the check does not see. Disk by-id paths are now refused. | `Lines.test_serial_paths`; P15 |
| RD1 | "Add every new document under `docs/` to the documentation index; root documents are linked from `README.md`." | the diff |

## External review [R990], round 1

| finding | fix | proof |
|---|---|---|
| F1 MAJOR: unknown unset symbols passed as resolved | As R989 F1. The three real defconfigs still pass, and the existing negative controls still fail. | as R989 F1 |
| F2 MAJOR: added text could masquerade as a diff header | As R989 F2. A later `+++ b/elsewhere` line inside the hunk no longer moves the file name. | `Range.test_added_line_that_looks_like_a_header`; P4, P14 (a form feed no longer splits a line) |
| F3 MAJOR: git-quoted file names bypassed the bytecode rule | Added file names come NUL-separated (`--name-only -z`), so they are never quoted. A quoted path in a diff header is decoded before it is named. | `Range.test_quoted_and_unusual_file_names`: tab, newline, non-ASCII, `.pyo`, `__pycache__/`; P5, P6 |
| F4 MAJOR: standard absolute shebangs escaped the syntax checks | The interpreter is the last path component of the shebang's program. The check follows `env` and its options, and `busybox`. `bash`, `sh`, `dash` and `ash` are parsed; `ksh`, `mksh`, `zsh`, `csh`, `tcsh` and `fish` fail, as nothing here parses them. | `HostTests`: eleven shebang forms, each passing on good syntax and failing on bad; H1 to H7 |
| F5 MINOR: no requirement traceability | The four scripts, both test files and the four workflows cite their WF requirements and pull request #34. Source comments carry no review or session label. | the diff |
| F6 MINOR: the published test count was wrong | As R989 F10. | as R989 F10 |
| F7 MINOR: the empty-input guard was unreachable | The defconfigs are listed with `nullglob` before any clone or make. An empty list exits 1 with its own message. | `Defconfigs.test_no_defconfigs`; D3; the empty-directory run in `checks.txt` |
