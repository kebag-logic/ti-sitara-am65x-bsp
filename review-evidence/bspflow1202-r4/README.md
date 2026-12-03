# Review evidence: contribution workflow and CI checks, round 4

This is the evidence for the pull request from branch `bsp-workflow`.

- Head: `7c1521007db5a496b32089e331dfa82df4e26419`.
- Base: `docs-reorg` (PR #32) at `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d`, its current head.
- Round 3 head: `93dba0f41617878c242e6f934aa629b73ee56266`, on #32's earlier `06de6d6`. Round 4 rebases its four commits onto `ed7e72b` unchanged, then adds one. Round 3's evidence is kept beside this one, in `../bspflow1202-r3/`.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 3 finding, the construction that closes its class, and the test, probe or mutant that proves it |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of every workflow at the head, seven legs, all `success` |
| `act/steps.txt` | the step results and check output of `act pull_request` for the four workflows (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04, `sh` is dash); `docs` runs #32's 59 parser tests |
| `selftest.txt` | `python3 -B -m unittest -v test_public_text test_host_scripts` in `tools/` at the head: 67 tests, OK |
| `failing-first.txt` | the same 67 tests against round 3's tools: 65 failures. Its header names the one shim and says which test passes there, and why |
| `probes-r3-vs-r4.txt`, `probe_r3_vs_r4.py` | each reviewer counter-example of round 3 through round 3's tools and round 4's, by exit status: 17 of 18 wrong at round 3, none at round 4 |
| `signature-test-fail-first.txt`, `signature_test_fail_first.sh` | the `log.showSignature` test against round 3's checker and round 4's first commit, each with and without R989-3's M4 |
| `mutants.py`, `mutants.txt` | 70 mutants of the checks, each applied to a disposable copy of `tools/`; the two suites kill all 70 |
| `reviewer-mutants-r989-3.txt` | R989-3's `reviewer_mutants.py`, run as published: the five mutants whose text still exists are killed; `mutants.py` re-points the other eight, all killed |
| `reviewer-mutants-r990-3.txt` | R990-3's `additional-mutants.py`, run as published: M1, M2 and the control C1 killed |
| `checks.txt` | the privacy check of every added line, the public-text check, `git diff --check`, the documentation checkers, the host tests, the ruleset's contexts, the pinned checkout, the commit messages, the trial merge with PR #33, and the defconfig check's probe against Buildroot 2026.05 |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspflow1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspflow1202-r4 | tar -x
cd review-evidence/bspflow1202-r4
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head 7c1521007db5a496b32089e331dfa82df4e26419 \
  --base ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d
```

It prints `MATCH: signature valid; head 7c15210…, base ed7e72b…; 7 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, every workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branches. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository. CONTRIBUTING section 2 states only the workflow subset that any local runner, `act` included, must reproduce.

## Replaying the mutants and the probes

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
python3 -I probe_r3_vs_r4.py ROUND3_TOOLS ROUND4_TOOLS SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. `mutants.py` copies `tools/` into `SCRATCH_DIR` once per mutant and prints `70/70 killed`; it needs git, bash, sh, make and python3. `ROUND3_TOOLS` is `tools/` at `e9d774c` and `ROUND4_TOOLS` is `tools/` at the head.

## What is not here

The raw act log stays private, because it carries host paths. `act/steps.txt` holds the step results and check output it showed.

The `virtual-smoke` check arrives with PR #33 and has its own evidence there.
