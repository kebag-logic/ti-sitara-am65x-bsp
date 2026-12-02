# Review evidence: contribution workflow and CI checks, round 1

Evidence for the pull request from branch `bsp-workflow` at head
`ebd7f92af06a7245abe6d4e2c0f5682c09fe8cbb`, base `docs-reorg` (PR #32) at
`a60a3c2e082a5421c6a6c61928a1a4212ec6f1cb`.

This commit sits on top of that head, so the source it describes is its parent.
`MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `local-ci/manifest.json` | the signed local runner's canonical manifest: the `push` and `pull_request` legs of every workflow at the head, seven legs, all `success` |
| `local-ci/manifest.json.sig`, `allowed_signers` | its SSH signature (namespace `milan-local-ci`) and the public key that verifies it |
| `act/steps.txt` | the step results and check output of `act pull_request` for the four workflows (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `checks.txt` | the privacy check of every added line, the documentation checkers, the host tests, the ruleset's contexts, the commit message, and the failing-first runs of the three new checks |

## Verifying the signature

```sh
ssh-keygen -Y verify -f local-ci/allowed_signers -I milan-local-ci -n milan-local-ci \
  -s local-ci/manifest.json.sig < local-ci/manifest.json
```

The manifest's `subject` names the head, the base and the merge tree it ran.
Its `definitions` hold the sha256 of each workflow file at the head.

## What is not here

The local runner's step logs stay private: they carry host paths. The raw act
log stays private for the same reason. The step results above are what they
showed.

No workflow here uploads an artifact, so there is no report to attach. The
`virtual-smoke` check arrives with PR #33 and has its own evidence there.
