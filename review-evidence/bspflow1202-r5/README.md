# Review evidence: contribution workflow and CI checks, round 5

This is the evidence for the pull request from branch `bsp-workflow`.

- Head: `0aa7ad6ad23d2ed566e0213d3d0a88980e3aa942`.
- Base: `docs-reorg` (PR #32) at `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d`, its current head, unchanged since round 4.
- Round 4 head: `7c1521007db5a496b32089e331dfa82df4e26419`. Round 5 adds one commit on it. The evidence of earlier rounds is kept beside this one, in `../bspflow1202-r4/` and before.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 4 finding, the construction that closes it, and the test, probe or mutant that proves it; then the three results of the reviewers' scripts that differ by construction |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of every workflow at the head, seven legs, all `success` |
| `act/steps.txt` | the step results and check output of `act pull_request` for the four workflows (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04, `sh` is dash); `docs` runs #32's 59 parser tests |
| `selftest.txt` | `python3 -B -m unittest -v test_public_text test_host_scripts` in `tools/` of a clean clone at the head: 76 tests, OK |
| `failing-first.txt` | the same 76 tests against round 4's `tools/`, with no shim: 30 cases in 10 tests fail. Its header says which new tests pass there, and why |
| `reviewer-probes.txt` | R989-4's `probes_r989_4.sh` and `mutants_r989_4.py`, and R990-4's `independent_probes.py` and `additional_mutants.py`, run unchanged at the head |
| `mutants.py`, `mutants.txt` | 86 mutants of the checks, each applied to a disposable copy of `tools/`; the two suites kill all 86. T1 to T14 are new in round 5, with the two reviewer mutants re-pointed at rewritten lines |
| `checks.txt` | the privacy check of every added line, the public-text check, `git diff --check`, the documentation checkers, the host tests, the ruleset's contexts, the pinned checkout, the commit messages, the trial merge with PR #33, and the defconfig check's probe against Buildroot 2026.05 |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspflow1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspflow1202-r5 | tar -x
cd review-evidence/bspflow1202-r5
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head 0aa7ad6ad23d2ed566e0213d3d0a88980e3aa942 \
  --base ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d
```

It prints `MATCH: signature valid; head 0aa7ad6…, base ed7e72b…; 7 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, every workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branches. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository. CONTRIBUTING section 2 states only the workflow subset that any local runner, `act` included, must reproduce.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR [JOBS]
```

`CHECKOUT` is a checkout of the head. `mutants.py` copies `tools/` into `SCRATCH_DIR` once per mutant, runs `JOBS` at a time (8 by default), and prints `86/86 killed`; it needs git, bash, sh, make and python3.

## What is not here

The raw act log stays private, because it carries host paths. `act/steps.txt` holds the step results and check output it showed.

The `virtual-smoke` check arrives with PR #33 and has its own evidence there.
