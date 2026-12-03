# Review evidence: QEMU virtual testing, round 2

This is the evidence for the pull request from branch `qemu-virtual-testing`.

- Head: `b45eb5cf099600cdc7d89e6262edd9f1e4a14b02`, tree `ceb001e1f517ace529c89b72e10130bc12c68301`.
- Base: `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`.
- Round 1 head: `3b72340997a6265f18a4d844014de9c1dc646a4b`. Its evidence is kept beside this one, in `../bspqemu1202-r1/`.

This commit merges that head with round 1's evidence commit. So the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 1 finding, the fix, and the test or mutant that proves it |
| `local-ci/manifest.json` | the signed local runner's canonical manifest: the `push` and `pull_request` legs of `virtual-smoke.yml`, both `success` |
| `local-ci/manifest.json.sig`, `allowed_signers` | its SSH signature (namespace `milan-local-ci`) and the public key that verifies it |
| `act/steps.txt` | the step results of `act pull_request` (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `act/virtual-smoke-report/` | the report that act run uploaded: `smoke.md`, `smoke.json`, the console and QEMU logs, the exit status |
| `act/artifact-zip.sha256` | the sha256 of the uploaded artifact zip |
| `selftest.txt` | `python3 -I -B tests/virtual/selftest.py -v` on an export of the head: 33 tests, OK |
| `mutants.py`, `mutants.txt` | 33 mutants of `tests/virtual`, each applied to a disposable copy; the self-tests kill all 33 |
| `probes.txt` | the failure probes: a missing or failing QEMU, the profile's drift refusal, a corrupt tarball |
| `checks.txt` | the privacy check of every added line, PR #32's documentation checkers, shell syntax, the commit messages |

## Verifying the signature

```sh
ssh-keygen -Y verify -f local-ci/allowed_signers -I milan-local-ci -n milan-local-ci \
  -s local-ci/manifest.json.sig < local-ci/manifest.json
```

The manifest's `subject` names the head, the base and the merge tree it ran. Its `definitions` hold the sha256 of the workflow file at the head.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. The script copies `tests/virtual` into `SCRATCH_DIR` once per mutant and prints `33/33 killed`.

## What is not here

The local runner's step logs stay private, because they carry host paths. The raw act log stays private, because it carries a host address. The step results and the report above are what those logs showed.

The smoke set also ran at this head against two unreleased Milan bridge RAUC bundles. The current build passed all six checks under `--require all`. The earlier build, with the known control-relay defect, failed `relay-untag` alone. Those bundles and their reports are not public.
