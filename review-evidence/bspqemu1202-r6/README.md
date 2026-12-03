# Review evidence: QEMU virtual testing, round 6

This is the evidence for the pull request from branch `qemu-virtual-testing`.

- Head: `cdc6bfdcccd74520c28beb48591f23f46e0ff064`.
- Base: `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`.
- Round 5 head: `451a8586b6d71aa798ad24b842518175a1990c1e`. Round 6 adds one commit on it. The evidence of earlier rounds is kept beside this one, in `../bspqemu1202-r5/` and before.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 5 finding, the construction that closes it, and the test, probe or mutant that proves it |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, the reports each leg uploaded, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of `virtual-smoke.yml`, both `success` |
| `act/steps.txt` | the step results of `act pull_request` (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `act/virtual-smoke-report/` | the report that act run uploaded: `smoke.md`, `smoke.json`, the console and QEMU logs, the exit status |
| `act/artifact-zip.sha256` | the sha256 of the uploaded artifact zip |
| `selftest.txt` | `python3 -I tests/virtual/selftest.py -v` on a clean clone at the head, with Debian's dash on `PATH`: 57 tests, OK; and without it |
| `failing-first.txt` | the same 57 tests against round 5's `tests/virtual`, with no shim: 106 cases in 13 tests fail. Its header names the failures that only show a missing interface |
| `reviewer-probes.txt` | R987-5's `no_link_gap_probe.sh` and `own_mutants.py`, and R988-5's `profile_contract_probe.py` (under `sh` and Debian's dash) and `own_mutants.py`, run unchanged on round 5's tree and on the head |
| `mutants.py`, `mutants.txt` | 96 mutants of `tests/virtual`, each applied to a disposable copy; the self-tests kill all 96. S14 to S33 are new in round 6; K1p, K2, K8p, K10p, K12p and K16 are R987-5's own mutants, a `p` marking a port to a rewritten line |
| `checks.txt` | the privacy check of every added line, `git diff --check`, the scripts' shebangs, the reviewers' docstring and paragraph scripts, the commit messages, the trial merge with PR #34 and its checks, and the real-image smoke runs |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspqemu1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspqemu1202-r6 | tar -x
cd review-evidence/bspqemu1202-r6
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head cdc6bfdcccd74520c28beb48591f23f46e0ff064 \
  --base 7791ccc923a98c70d86637df26a0a0ee7677bf16
```

It prints `MATCH: signature valid; head cdc6bfd…, base 7791ccc…; 2 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, the workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branch. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. `mutants.py` copies `tests/virtual` into `SCRATCH_DIR` once per mutant, runs 8 at a time, and prints `96/96 killed`. Put Debian's dash first on `PATH`: S18, `echo` in place of `printf`, is killed only where `sh` expands a backslash. S15 makes the profile read a FIFO: the test stops at its timeout, but the reader stays blocked on the FIFO, so end it by hand after the run.

The reviewers' probe scripts are in their review packets; each takes a checkout and a scratch directory.

## What is not here

The raw act log stays private, because it carries host paths and a host address. `act/steps.txt` holds the step results it showed.

The Milan bridge RAUC bundles that the smoke set also ran against are unreleased, so their reports are not public. `checks.txt` gives their verdicts.
