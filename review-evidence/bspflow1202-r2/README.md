# Review evidence: contribution workflow and CI checks, round 2

This is the evidence for the pull request from branch `bsp-workflow`.

- Head: `a873c4d50daf31d2694e62bbdb4444197bcc6f65`, tree `f8f02ae4773e412e6ed669cef1c4f5dcd13a131a`.
- Base: `docs-reorg` (PR #32) at `04ae310052beccb8b4f01e763503a8ebf2f350a5`.
- Round 1 head: `ebd7f92af06a7245abe6d4e2c0f5682c09fe8cbb`, on #32's earlier head `a60a3c2`. Its evidence is kept beside this one, in `../bspflow1202-r1/`.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. That previous commit archived round 2 at `9b25c1a`, before #32 moved again. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 1 finding, the fix, and the test or mutant that proves it |
| `local-ci/manifest.json` | the signed local runner's canonical manifest: the `push` and `pull_request` legs of every workflow at the head, seven legs, all `success` |
| `local-ci/manifest.json.sig`, `allowed_signers` | its SSH signature (namespace `milan-local-ci`) and the public key that verifies it |
| `act/steps.txt` | the step results and check output of `act pull_request` for the four workflows (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04, `sh` is dash); `docs` runs #32's 50 parser tests |
| `selftest.txt` | `python3 -m unittest -v test_public_text test_host_scripts` in `tools/` at the head: 34 tests, OK |
| `mutants.py`, `mutants.txt` | 32 mutants of the three checks, each applied to a disposable copy of `tools/`; the two suites kill all 32 |
| `checks.txt` | the privacy check of every added line, the public-text check, the documentation checkers, the host tests, the ruleset's contexts, the commit messages, the defconfig check and its probes against Buildroot 2026.05, and the new tests failing against round 1's scripts |

## Verifying the signature

```sh
ssh-keygen -Y verify -f local-ci/allowed_signers -I milan-local-ci -n milan-local-ci \
  -s local-ci/manifest.json.sig < local-ci/manifest.json
```

The manifest's `subject` names the head, the base and the merge tree it ran. Its `definitions` hold the sha256 of each workflow file at the head.

The signed local runner is the tool that produced this manifest. It is not part of the repository: CONTRIBUTING section 2 states only the workflow subset that any local runner, `act` included, must reproduce.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. The script copies `tools/` into `SCRATCH_DIR` once per mutant and prints `32/32 killed`. It needs git, bash, sh, make and python3.

## What is not here

The local runner's step logs stay private, because they carry host paths. The raw act log stays private for the same reason. The step results above are what those logs showed.

No workflow here uploads an artifact, so there is no report to attach. The `virtual-smoke` check arrives with PR #33 and has its own evidence there.
