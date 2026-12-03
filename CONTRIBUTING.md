# Contributing

This repository is public. It holds the board support package for the AM62x boards: build scripts, kernel configuration, device trees, and a Buildroot external tree.

Short version: one scoped change per pull request into `main`, one-line commits, every required check green locally first, two positive reviews, and nothing that identifies a site.

## Contents

- **[1. Workflow](#1-workflow)**: from the scope record to the merge, one branch and one worktree per change.
- **[2. Required checks](#2-required-checks)**: the five checks a pull request must pass, and how to run each one locally.
- **[3. Verification bar](#3-verification-bar)**: what a change owes before review, and which claims only a board can prove.
- **[4. Commits](#4-commits)**: one line, no trailers.
- **[5. Code](#5-code)**: script headers, accurate comments, and the shell and Python conventions.
- **[6. Documentation](#6-documentation)**: short paragraphs, the index, and neutral names for equipment.
- **[7. Privacy](#7-privacy)**: what never reaches this repository, and what the `public-text` check can and cannot catch.
- **[8. Review](#8-review)**: the two reviews, the five lenses, and the verdict format.
- **[9. Merge](#9-merge)**: the merge bar, branch deletion, and the proposed branch ruleset for `main`.

## 1. Workflow

Every change of substance follows these steps, in this order.

1. **Scope record.** An issue states the objective, the acceptance criteria and the validation method. A pull request opened by a maintainer can be its own scope record.
2. **Branch.** Cut one branch from `main` and work in its own worktree. One branch, one worktree and one pull request per scope record.
3. **Work.** Meet the [verification bar](#3-verification-bar) on the branch. A pull request is not the place to discover that a check fails.
4. **Pull request.** Open it against `main` with the [template](.github/PULL_REQUEST_TEMPLATE.md). Post the self-test evidence as a comment: evidence, not approval.
5. **Review.** Two positive reviews with cleared context, one of them external to the lane. Fix the findings, then ask for a re-review of the new head.
6. **Merge.** A maintainer validates the candidate merge result, merges, and deletes the branch. Then check that the merged `main` still passes.

A change that needs another open pull request may branch from that pull request's branch. Its base moves to `main` once the other merges.

Prefix every pull request body and comment with the session's role: `[A<n>]` when authoring, `[R<n>]` when reviewing. [AGENTS.md](AGENTS.md) details both procedures.

## 2. Required checks

Each workflow runs one job, and the job id is the check's name. Keep job ids stable: the branch ruleset requires them by name.

| workflow | check | what it proves | local command |
|---|---|---|---|
| `.github/workflows/build.yml` | `buildroot-defconfigs` | every `br2-external/configs/*_defconfig` resolves against the Buildroot release `fetch.sh` pins: Kconfig keeps every line, and no line names a removed or renamed option | `tools/check_defconfigs.sh /tmp/defconfigs` |
| `.github/workflows/host-tests.yml` | `host-tests` | every tracked shell and Python file parses, found by an exact table of shebang lines, then by name; any other shebang fails; the unit tests of `tools/` pass, except the documentation checkers', which `docs` runs | `tools/run_host_tests.sh` |
| `.github/workflows/docs.yml` | `docs` | local links resolve; prose paragraphs stay within 30 words | the commands in [documentation checks](docs/testing/documentation.md) |
| `.github/workflows/privacy.yml` | `public-text` | the lines, file names and commit messages a pull request adds carry no private shapes | `python3 -I tools/check_public_text.py origin/main` |
| `.github/workflows/virtual-smoke.yml` | `virtual-smoke` | a built image boots under QEMU and passes the control-plane smoke set | `docs/virtual-testing.md`, added with the QEMU virtual testing change |

Run the workflows locally with `act` before review, instead of waiting for hosted runners. Hosted runs still happen; nothing should wait for them.

```sh
act pull_request -P ubuntu-24.04=catthehacker/ubuntu:full-latest -e event.json
```

The `public-text` job reads the base from the event. Under `act`, `event.json` names it: `{"pull_request": {"base": {"sha": "<full base sha>"}}}`.

Workflows keep to what `act` and other local runners reproduce: no `if:`, no cache, and no action beyond checkout and upload-artifact.

Their only expression is the pull request's base SHA; paths come from runner variables such as `$RUNNER_TEMP`. A workflow outside this subset cannot be run locally before review.

A pull request's CI evidence section names the head it ran, the runner, and each job's result.

The evidence is each job's log, plus the report a job uploads, such as `virtual-smoke`'s. Publish a local run's logs with host paths removed, never raw.

## 3. Verification bar

- Every change of behavior has a self-checking test, and that test fails without the change. Show the failing run.
- A defconfig change passes `buildroot-defconfigs`. Kconfig accepting a file is not proof: a dropped line builds a different image without warning.
- A kernel configuration, device tree or boot script change names the build command and the artifact it produced, with its sha256.
- Timing, latency, clock accuracy, PHY, audio interface and USB device controller claims are measured on a board. QEMU proves control-plane behavior only.
- A result keeps its conditions: board, image, kernel and the exact commit. A result without them is a historical note, not evidence.

## 4. Commits

- One line, imperative mood, at most 72 characters. The pull request carries the explanation; the commit names the change.
- No trailers of any kind and no generated-by lines. The `public-text` check refuses any non-merge commit message longer than one line.
- Squash merges keep the one-line title and an empty body. Cleanup goes in its own commit, separate from a functional change.

## 5. Code

- Every script starts with an SPDX line and a header comment: what it does, its usage, and what it needs.
- Comments explain why, and stay true when the code changes. A stale comment is a defect, not a nit.
- No dead code and no commented-out blocks. Version control keeps history.
- Host scripts are bash with `set -euo pipefail`. Scripts that run on a board are POSIX `sh`, because the board's shell is BusyBox `ash`.
- Python in `tools/` runs under `python3 -I` where it can, and uses the standard library only. The documentation gates' parser is the one exception, pinned in `tools/requirements.txt`.

## 6. Documentation

- Keep prose paragraphs and list items within 30 words. The `docs` check enforces it.
- Add every new document under `docs/` to the [documentation index](docs/README.md); root documents are linked from `README.md`.
- Name equipment by role: the board under test, the reference peer, the switch. Never by a site's nickname for it.
- Cite IEEE and Milan clauses for protocol behavior, not documents of an external test programme.

## 7. Privacy

This repository is public, and so is its history. Read every diff before pushing it.

Nothing below may appear in a file, a commit, a pull request or a CI artifact:

- names of sites, benches, hosts or boards, and people's home or data directory paths;
- a site's network addresses, a real device's MAC address, or any serial number;
- names of the tools or assistants used to write a change, and generated-by lines;
- identifiers of an external test programme's suites or plans.

Release kernels are built with neutral `KBUILD_BUILD_USER` and `KBUILD_BUILD_HOST`. Otherwise the boot banner names the builder and their host in every console log.

The `public-text` check scans added lines, file names and commit messages for home paths, private-network addresses, real MACs and by-id device paths. It also refuses bytecode and multi-line commit messages.

In a commit message, any line break Python's `str.splitlines()` knows, such as a CR, a form feed or U+2028, ends a line, as a newline does.

It takes file names, file types and added lines from git, never from patch text, so a renamed file counts as added in full.

It runs from any directory of the clone outside a submodule.

It reads commit messages from the commit objects, so no `log` setting of your clone, such as `log.showSignature`, changes what it sees.

It reads every added file as UTF-8 text, also one git calls binary, such as a log with a stray NUL byte.

A file that starts with a UTF-16 or UTF-32 byte-order mark is refused: convert it to UTF-8.

Six colon- or hyphen-joined pairs count as a MAC wherever they stand. So a key fingerprint or an IPv6 address written in pairs is refused too: use a placeholder.

It does not see a MAC written without separators, with spaces or dots, or in dotted triples, nor text in another encoding without a byte-order mark.

Nor does it see any name: reading the change remains the real check.

A default network a board ships with needs a maintainer's decision. It is then listed with its reason in `tools/public-text-allow.txt`, which starts empty.

Twelve lines in eleven tracked files already hold private-range addresses. Changing one of those lines, or renaming its file, fails `public-text` until a maintainer decides on its network.

## 8. Review

The merge bar is two positive reviews at the exact head: one internal to the lane with cleared context, one external to it. An author's own verdict counts as neither.

Reviewers apply five lenses: `Conformance`, `Platform`, `Robustness`, `Tests` and `Docs`. [AGENTS.md](AGENTS.md#5-reviewer-procedure) defines each lens, the severities and the verdict line.

A round that finds defects does not approve their fixes. The fixed head is reviewed again, and only that re-review can be positive.

## 9. Merge

A pull request merges when all of these hold at its head:

- the five required checks pass;
- two positive reviews name that exact head, and no `BLOCKER`, `MAJOR` or `MINOR` finding remains open;
- the candidate merge result is validated against the current `main`.

A maintainer merges. An agent merges only with a maintainer's explicit authorization for that pull request. Delete the branch at the merge: `gh pr merge <number> --merge --delete-branch`.

The branch ruleset for `main` is proposed in `.github/rulesets/integration-merge-bar.json`. It requires a pull request and the five checks, and forbids deletion and force pushes, with no bypass.

It requires no approving review on GitHub, because verdicts are posted as comments. So maintainers keep the two-review bar; the ruleset does not enforce it.

A maintainer applies it once all five workflows are on `main`. Before that, a required check without a workflow would block every pull request:

```sh
gh api -X POST repos/<owner>/<repo>/rulesets --input .github/rulesets/integration-merge-bar.json
```
