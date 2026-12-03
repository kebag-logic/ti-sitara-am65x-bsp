# Review evidence: QEMU virtual testing, round 5

This is the evidence for the pull request from branch `qemu-virtual-testing`.

- Head: `451a8586b6d71aa798ad24b842518175a1990c1e`.
- Base: `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`.
- Round 4 head: `7ddcf2efd3ab398d476d261915963b46d8f3444f`. Round 5 adds one commit on it. The evidence of earlier rounds is kept beside this one, in `../bspqemu1202-r4/` and before.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 4 finding, the construction that closes it, and the test, probe or mutant that proves it |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, the reports each leg uploaded, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of `virtual-smoke.yml`, both `success` |
| `act/steps.txt` | the step results of `act pull_request` (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `act/virtual-smoke-report/` | the report that act run uploaded: `smoke.md`, `smoke.json`, the console and QEMU logs, the exit status |
| `act/artifact-zip.sha256` | the sha256 of the uploaded artifact zip |
| `selftest.txt` | `python3 -I tests/virtual/selftest.py -v` on a clean clone at the head: 47 tests, OK |
| `failing-first.txt` | the same 47 tests against round 4's `tests/virtual`: 24 cases in 4 tests fail. Its header names the one shim, which only adds a constant's name |
| `reviewer-probes.txt` | R987-4's `pin_contract_probe.py` and `start_failure_probe.py`, and R988-4's `independent_probes.py` and `cache_probe.py`, run unchanged on round 4's tree and on the head |
| `mutants.py`, `mutants.txt` | 70 mutants of `tests/virtual`, each applied to a disposable copy; the self-tests kill all 70. S1 to S13 are new in round 5; S1 to S4 are the reviewers' own mutants |
| `checks.txt` | the privacy check of every added line, `git diff --check`, the scripts' shebangs, the reviewers' docstring and paragraph scripts, the commit messages, the trial merge with PR #34 and its checks, and the real-image smoke runs |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspqemu1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspqemu1202-r5 | tar -x
cd review-evidence/bspqemu1202-r5
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head 451a8586b6d71aa798ad24b842518175a1990c1e \
  --base 7791ccc923a98c70d86637df26a0a0ee7677bf16
```

It prints `MATCH: signature valid; head 451a858…, base 7791ccc…; 2 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, the workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branch. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. `mutants.py` copies `tests/virtual` into `SCRATCH_DIR` once per mutant, runs 8 at a time, and prints `70/70 killed`.

The reviewers' probe scripts are in their review packets; each takes a checkout and a scratch directory.

## What is not here

The raw act log stays private, because it carries host paths and a host address. `act/steps.txt` holds the step results it showed.

The Milan bridge RAUC bundles that the smoke set also ran against are unreleased, so their reports are not public. `checks.txt` gives their verdicts.
