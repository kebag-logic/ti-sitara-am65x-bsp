<!-- Start the visible body with your role and session, for example [A1]. Keep every line free of site names, addresses and home paths (CONTRIBUTING.md section 7). -->
[A<n>]

## Contents

- **[Status](#status)**: verdict, test tally, and `branch` -> `main`.
- **[Linked Issue / roles](#linked-issue--roles)**: scope record, executor, reviewers.
- **[Description](#description)**: what changed and why.
- **[Requirements](#requirements)**: the acceptance criteria and requirement IDs this change meets.
- **[Risk](#risk)**: what could break, on which boards, and how it is contained.
- **[Authoritative references](#authoritative-references)**: clauses, datasheets, upstream documentation.
- **[How to get into the same state](#how-to-get-into-the-same-state)**: checkout and environment commands.
- **[How to validate](#how-to-validate)**: the exact commands a reviewer runs, and the expected result.
- **[CI evidence](#ci-evidence)**: the local runs of each required check, at the exact head.
- **[Known limitations / out of scope](#known-limitations--out-of-scope)**
- **[Definition of Done](#definition-of-done)**: the merge bar of CONTRIBUTING.md.

## Status

<!-- Example: GREEN: 5/5 required checks pass locally; feature-branch -> main -->

## Linked Issue / roles

Closes #
Relates to #
<!-- Or: "No separate issue: this pull request is the maintainer's scope record." -->

Executor: `[A<n>]`
Internal cleared-context reviewer: `[R<n>]`
External reviewer: `[R<n>]`

## Description

<!-- What changed and why. A short table of touched pieces reads best. -->

## Requirements

<!-- One row per acceptance criterion or requirement ID, with the evidence that meets it. -->

| ID | requirement | met by | evidence |
|---|---|---|---|
| | | | |

## Risk

<!-- Boards and images affected; what a regression would look like; how it is detected; how to roll back. "None" needs a reason. -->

- Affected boards and images:
- Failure mode if wrong:
- Detection:
- Rollback:

## Authoritative references

-

## How to get into the same state

```sh
# Exact commands to reproduce this branch and its environment.
```

## How to validate

```sh
# Exact commands a reviewer runs.
```

Expected result / pass criteria:

## CI evidence

<!-- For each required check: the runner (act and its image, or another local runner and its version), the exact head and base, the result, and where its log and any uploaded report are. -->

| check | runner | head | result |
|---|---|---|---|
| `buildroot-defconfigs` | | | |
| `host-tests` | | | |
| `docs` | | | |
| `public-text` | | | |
| `virtual-smoke` | | | |

Tests: <!-- the self-checking tests added or changed, and the failing-first run that shows each one can fail -->

## Known limitations / out of scope

-

## Definition of Done

- [ ] Scope record acceptance criteria are satisfied
- [ ] New or changed behavior has self-checking tests, shown failing first
- [ ] The five required checks pass locally at the exact head
- [ ] Self-test evidence is posted in a pull request comment
- [ ] Board-only claims carry board evidence, or are listed as limitations
- [ ] The diff, commits and attached evidence meet the privacy rules
- [ ] Internal cleared-context review is positive
- [ ] External review is positive
- [ ] Blocking, major and minor findings are fixed and re-reviewed
- [ ] No review round remains in flight
- [ ] Candidate merge result is validated
- [ ] Documentation is updated where needed
- [ ] The branch is deleted at the merge
