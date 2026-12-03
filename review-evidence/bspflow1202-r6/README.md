# Review evidence: contribution workflow and CI checks, round 6

This is the evidence for the pull request from branch `bsp-workflow`.

- Head: `b106ff04d767d87981ce8369f260836a13a939f4`.
- Base: `docs-reorg` (PR #32) at `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d`, its current head, unchanged since round 4.
- Round 5 head: `0aa7ad6ad23d2ed566e0213d3d0a88980e3aa942`. Round 6 adds one commit on it. The evidence of earlier rounds is kept beside this one, in `../bspflow1202-r5/` and before.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 5 finding, the construction that closes it, and the test, probe or mutant that proves it; then the three results of the reviewers' scripts that differ by construction |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of every workflow at the head, seven legs, all `success` |
| `act/steps.txt` | the step results and check output of `act pull_request` for the four workflows (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04, `sh` is dash); `docs` runs #32's 59 parser tests |
| `selftest.txt` | `python3 -B -m unittest -v test_public_text test_host_scripts` in `tools/` of a clean clone at the head: 90 tests, OK |
| `failing-first.txt` | the same 90 tests against round 5's `tools/`, with no shim: 20 cases in 13 tests fail. Its header says which new tests pass there, and why |
| `reviewer-probes.txt` | R989-5's `probes_r989_5.sh` and `mutants_r989_5.py`, and R990-5's `probes.py` and `mutations.py`, run unchanged at the head and at round 5's head. Two R990-5 scripts stop on their first assert at the head; a copy of each, with its diff shown, runs every case there |
| `mutants.py`, `mutants.txt` | 111 mutants of the checks, each applied to a disposable copy of `tools/`; the two suites kill all 111. U1 to U25 are new in round 6, with R989-5's four surviving mutants ported |
| `checks.txt` | the privacy check of every added line, the public-text check, `git diff --check`, the documentation checkers, the host tests, the ruleset's contexts, the pinned checkout, the commit messages, the trial merge with PR #33, and the defconfig check's probe against Buildroot 2026.05 |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspflow1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspflow1202-r6 | tar -x
cd review-evidence/bspflow1202-r6
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head b106ff04d767d87981ce8369f260836a13a939f4 \
  --base ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d
```

It prints `MATCH: signature valid; head b106ff0…, base ed7e72b…; 7 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, every workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branches. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository. CONTRIBUTING section 2 states only the workflow subset that any local runner, `act` included, must reproduce.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR [JOBS]
```

`CHECKOUT` is a checkout of the head. `mutants.py` copies `tools/` into `SCRATCH_DIR` once per mutant, runs `JOBS` at a time (8 by default), and prints `111/111 killed`; it needs git, bash, sh, make and python3.

## What is not here

The raw act log stays private, because it carries host paths. `act/steps.txt` holds the step results and check output it showed.

The `virtual-smoke` check arrives with PR #33 and has its own evidence there.
