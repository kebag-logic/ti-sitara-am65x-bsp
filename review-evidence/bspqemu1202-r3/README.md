# Review evidence: QEMU virtual testing, round 3

This is the evidence for the pull request from branch `qemu-virtual-testing`.

- Head: `015799d4887b0737b50a2a5c6feaf909d3eec438`, tree `813e0c30015b6e896226980d9a559a81e43fb4df`.
- Base: `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`.
- Round 2 head: `b45eb5cf099600cdc7d89e6262edd9f1e4a14b02`. Its evidence is kept beside this one, in `../bspqemu1202-r2/`.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 2 finding, the fix, and the test or mutant that proves it |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, the reports each leg uploaded, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of `virtual-smoke.yml`, both `success` |
| `act/steps.txt` | the step results of `act pull_request` (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `act/virtual-smoke-report/` | the report that act run uploaded: `smoke.md`, `smoke.json`, the console and QEMU logs, the exit status |
| `act/artifact-zip.sha256` | the sha256 of the uploaded artifact zip |
| `selftest.txt` | `python3 -I tests/virtual/selftest.py -v` on an export of the head: 42 tests, OK |
| `failing-first.txt` | the same 42 tests against round 2's `tests/virtual`: 13 tests fail. Its header names the two shims that let the suite load |
| `mutants.py`, `mutants.txt` | 50 mutants of `tests/virtual`, each applied to a disposable copy; the self-tests kill all 50 |
| `reviewer-mutants-r987-2.txt`, `reviewer-mutants-r988-2.txt` | the reviewers' own mutant scripts at this head: 17 of 17 and 5 of 5 killed |
| `reviewer-probes-r987-2.txt`, `reviewer-probes-r988-2.txt`, `reviewer-start-probes-r988-2.txt` | the reviewers' own probe scripts at this head |
| `reviewer-probes-r988-2-port.diff` | the one change made to R988-2's `probes.py`: its `avb.env` rows, which this round's design reverses |
| `checks.txt` | the privacy check of every added line, shell syntax, the reviewers' docstring and paragraph scripts, the commit messages, the merge with PR #34 and its checks, and the real-image smoke runs |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspqemu1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspqemu1202-r3 | tar -x
cd review-evidence/bspqemu1202-r3
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head 015799d4887b0737b50a2a5c6feaf909d3eec438 \
  --base 7791ccc923a98c70d86637df26a0a0ee7677bf16
```

It prints `MATCH: signature valid; head 015799d…, base 7791ccc…; 2 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, the workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branch. `-B` keeps `local-ci/` as published.

The logs were checked for host paths before publication; the redaction would change nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. The script copies `tests/virtual` into `SCRATCH_DIR` once per mutant and prints `50/50 killed`.

## What is not here

The raw act log stays private, because it carries host paths and a host address. `act/steps.txt` holds the step results it showed.

The Milan bridge RAUC bundles that the smoke set also ran against are unreleased, so their reports are not public. `checks.txt` gives their verdicts.
