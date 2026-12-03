# Review evidence: QEMU virtual testing, round 1

Evidence for the pull request from branch `qemu-virtual-testing` at head
`3b72340997a6265f18a4d844014de9c1dc646a4b` (tree
`02b23ed2a9a15a6c84d8fd8743a426cd01bd0a48`), base `main` at
`7791ccc923a98c70d86637df26a0a0ee7677bf16`.

This commit sits on top of that head, so the source it describes is its parent.
`MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `local-ci/manifest.json` | the signed local runner's canonical manifest: `push` and `pull_request` legs of `virtual-smoke.yml`, both `success` |
| `local-ci/manifest.json.sig`, `allowed_signers` | its SSH signature (namespace `milan-local-ci`) and the public key that verifies it |
| `act/steps.txt` | the step results of `act pull_request` (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `act/virtual-smoke-report/` | the report that act run uploaded: `smoke.md`, `smoke.json`, the console and QEMU logs, the exit status |
| `act/artifact-zip.sha256` | the sha256 of the uploaded artifact zip |
| `selftest.txt` | `python3 -I tests/virtual/selftest.py -v` at the head |
| `checks.txt` | the privacy check of every added line, PR #32's documentation checkers, shell syntax, the commit message |

## Verifying the signature

```sh
ssh-keygen -Y verify -f local-ci/allowed_signers -I milan-local-ci -n milan-local-ci \
  -s local-ci/manifest.json.sig < local-ci/manifest.json
```

The manifest's `subject` names the head, the base and the merge tree it ran.
Its `definitions` hold the sha256 of the workflow file at the head.

## What is not here

The local runner's step logs stay private: they carry host paths. The raw act
log stays private: it carries a host address. The step results and the report
above are what they showed.

The smoke set also ran against two unreleased Milan bridge RAUC bundles, as the
pull request describes. Those bundles and their reports are not public.
