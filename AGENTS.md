# AGENTS.md: agent operating contract

This file tells agents how to work in this repository. It supplements [CONTRIBUTING.md](CONTRIBUTING.md); where the two differ, [CONTRIBUTING.md](CONTRIBUTING.md) is authoritative.

## Contents

- **[1. Repository model](#1-repository-model)**: what each GitHub and repository artifact is for.
- **[2. Reading order](#2-reading-order)**: where to start, and what to do when sources disagree.
- **[3. Roles](#3-roles)**: session prefixes, and why an executor never approves its own work.
- **[4. Executor procedure](#4-executor-procedure)**: before the first edit, during the work, and the two public comments an executor owes.
- **[5. Reviewer procedure](#5-reviewer-procedure)**: the five lenses, the severities, and the verdict line.
- **[6. Completion](#6-completion)**: the lens ledger that decides when review is finished.
- **[7. Non-negotiable rules](#7-non-negotiable-rules)**: the short list that overrides convenience.

## 1. Repository model

- **Issue, or a maintainer's pull request**: the public scope record.
- **Branch and worktree**: one isolated lane per scope record.
- **Pull request**: the change, its evidence, and its review.
- **Documentation and tests**: durable technical knowledge.
- **Checks and local runs**: reproducible evidence, not a substitute for review.

Project state is public. A private scratchpad or conversation is never a dependency: publish conclusions, evidence, decisions and findings instead.

## 2. Reading order

1. [CONTRIBUTING.md](CONTRIBUTING.md) for workflow, checks, privacy and merge rules.
2. The [documentation index](docs/README.md), then the guides the scope record names.
3. The scope record: objective, acceptance criteria, validation method.
4. The code, configuration and tests the change touches, found by searching for the identifiers involved.

Do not read the whole repository by default. Expand context only when a dependency requires it.

When the scope record, a specification and the code disagree, publish the conflict and ask for a decision. Do not choose an interpretation privately.

## 3. Roles

- `[A<n>]`: author or executor activity of session `n`.
- `[R<n>]`: reviewer activity of session `n`.

Every scope record names an executor and two reviewers before work starts: one internal to the lane with cleared context, one external to it.

An executor never approves its own work.

The reviewer assigns each finding's lens. An executor who disagrees says so in the thread; the reviewer decides.

## 4. Executor procedure

Before the first edit, confirm the scope has no open decision, and cut the branch from `main`, or from the branch of the pull request it depends on (CONTRIBUTING section 1).

Then post a takeover comment:

```text
[A<n>] TAKEN
Branch: <branch>
Authoritative references: <links or clauses>
Interpreted scope: <one paragraph>
Validation plan: <commands>
Blockers: none | <details>
```

During the work:

- make the smallest coherent change that satisfies the scope;
- add or update a self-checking test for each changed behavior, and show it failing first;
- keep board-only claims on a board, as [CONTRIBUTING.md](CONTRIBUTING.md#3-verification-bar) lists them;
- make every material assumption public in the pull request.

Before handing off, run the required checks locally (CONTRIBUTING section 2) and post:

```text
[A<n>] REVIEW READY
Commit: <full sha>
Changed: <short summary>
Validation: <exact commands and results>
Acceptance criteria: <met or not, with evidence>
Open risks or questions: none | <details>
```

A later commit invalidates earlier evidence. Run the checks again on every new head.

## 5. Reviewer procedure

Review with cleared context, from public state only: the scope record, the cited clauses, the diff and history, then the tests and evidence.

The implementation is not evidence that its approach is correct.

Apply all five lenses. A finding that belongs to several lenses is recorded under each of them.

### Requirement and protocol conformance

Token: `Conformance`

- Every acceptance criterion is satisfied.
- Cited IEEE, Milan and vendor behavior is interpreted correctly.

### Platform and integration

Token: `Platform`

- Buildroot options, kernel configuration, device trees and boot scripts do what the change claims, on every board they reach.
- Pinned versions, paths and file permissions in the image are right.
- CI workflows run the checks they name, and keep their job ids.

### Robustness

Token: `Robustness`

- Missing tools, inputs and network; interrupted runs; an image built twice.
- A board without the optional hardware, and a configuration option switched off.

### Tests

Token: `Tests`

- Each new test fails for the defect it claims to detect.
- Positive, negative and boundary cases are covered, and existing checks stay green.

### Documentation

Token: `Docs`

- Changed behavior is reflected in the guides, and the pull request holds enough evidence for another cold reviewer.
- The change and its evidence meet [CONTRIBUTING.md](CONTRIBUTING.md#7-privacy) privacy rules.

Classify every finding:

- `BLOCKER`: incorrect, unsafe or non-compliant; fixed before merge.
- `MAJOR`: a substantial correctness, design or test weakness; normally blocking.
- `MINOR`: worthwhile and still open until fixed; it leaves its lenses unclean.
- `SUGGESTION`: optional.

Report each finding in one block:

```text
[R<n>] <SEVERITY> <lens> - <path:line or artifact> - <title>
Requirement/evidence: <why this is a finding>
Impact: <failure mode>
Required change: <what must be true>
Verification: <how the fix will be checked>
```

A clean lens carries evidence too: `[R<n>] PASS <lens> - <artifact> - <what was checked, against what>`.

The overall verdict is the first line of the review: `[R<n>] POSITIVE - exact head <sha>` or `[R<n>] NEGATIVE - exact head <sha>`.

## 6. Completion

Review is finished when every lens is covered clean at the merge head. Coverage is banked against a commit: a later change within a lens's scope un-covers that lens.

So the completion ledger has three columns: lens, covering round, and head. A reviewer publishes it, or accepts it explicitly; the executor never assembles it alone.

A finding moved to another issue is not resolved: the defect is still in the tree.

## 7. Non-negotiable rules

- Never let two agents edit the same branch or worktree at once.
- Never weaken a test or an acceptance criterion to obtain a pass.
- Never touch a board, or a lock on one, that the scope record does not assign.
- Never push private history: a public branch is a reviewed, scrubbed change.
- Never publish private reasoning. Publish concise conclusions and evidence.
- Keep commits one line with no trailers.
- Never merge without a maintainer's explicit authorization.
