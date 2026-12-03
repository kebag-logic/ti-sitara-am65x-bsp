# Review evidence: contribution workflow and CI checks, round 3

This is the evidence for the pull request from branch `bsp-workflow`.

- Head: `93dba0f41617878c242e6f934aa629b73ee56266`.
- Base: `docs-reorg` (PR #32) at `06de6d6738c45329ac37208e006464b1df76a0ce`, its round 5 head.
- Round 2 head: `a873c4d50daf31d2694e62bbdb4444197bcc6f65`, on `04ae310`. Its evidence is kept beside this one, in `../bspflow1202-r2/`.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 2 finding, the fix, and the test or mutant that proves it |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of every workflow at the head, seven legs, all `success` |
| `act/steps.txt` | the step results and check output of `act pull_request` for the four workflows (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04, `sh` is dash, `file` 5.45); `docs` runs #32's 57 parser tests |
| `selftest.txt` | `python3 -m unittest -v test_public_text test_host_scripts` in `tools/` at the head: 52 tests, OK |
| `failing-first.txt` | the same 52 tests against round 2's three scripts: 32 failures and 2 errors |
| `mutants.py`, `mutants.txt` | 61 mutants of the three checks, each applied to a disposable copy of `tools/`; the two suites kill all 61 |
| `reviewer-mutants-r989-2.txt` | R989-2's own mutant script, run as published: the five mutants whose text still exists are killed; `mutants.py` ports the others |
| `checks.txt` | the privacy check of every added line, the public-text check, `git diff --check`, the documentation checkers, the host tests, the ruleset's contexts, the pinned checkout, the commit messages, the merges with #32's newer heads, and the defconfig check's probe against Buildroot 2026.05 |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspflow1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspflow1202-r3 | tar -x
cd review-evidence/bspflow1202-r3
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head 93dba0f41617878c242e6f934aa629b73ee56266 \
  --base 06de6d6738c45329ac37208e006464b1df76a0ce
```

It prints `MATCH: signature valid; head 93dba0f…, base 06de6d6…; 7 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, every workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branches. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository. CONTRIBUTING section 2 states only the workflow subset that any local runner, `act` included, must reproduce.

## Replaying the mutants

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. The script copies `tools/` into `SCRATCH_DIR` once per mutant and prints `61/61 killed`. It needs git, bash, sh, file, make and python3.

## What is not here

The raw act log stays private, because it carries host paths. `act/steps.txt` holds the step results and check output it showed.

The `virtual-smoke` check arrives with PR #33 and has its own evidence there.
