# Review evidence: QEMU virtual testing, round 4

This is the evidence for the pull request from branch `qemu-virtual-testing`.

- Head: `7ddcf2efd3ab398d476d261915963b46d8f3444f`.
- Base: `main` at `7791ccc923a98c70d86637df26a0a0ee7677bf16`.
- Round 3 head: `015799d4887b0737b50a2a5c6feaf909d3eec438`. Round 4 adds two commits on it. Round 3's evidence is kept beside this one, in `../bspqemu1202-r3/`.

This commit merges that head with the previous evidence commit, so the source it describes is its first parent. `MANIFEST.json` lists every file here with its sha256.

## Contents

| path | what it is |
|---|---|
| `findings-response.md` | every round 3 finding, the construction that closes its class, and the test, probe or mutant that proves it |
| `local-ci/` | the complete signed local run: the runner that produced it, every step log, `timing.json`, the reports each leg uploaded, `manifest.json`, its signature and the public key. The `push` and `pull_request` legs of `virtual-smoke.yml`, both `success` |
| `act/steps.txt` | the step results of `act pull_request` (act 0.2.89, `catthehacker/ubuntu:full-latest`, Ubuntu 24.04) |
| `act/virtual-smoke-report/` | the report that act run uploaded: `smoke.md`, `smoke.json`, the console and QEMU logs, the exit status |
| `act/artifact-zip.sha256` | the sha256 of the uploaded artifact zip |
| `selftest.txt` | `python3 -I tests/virtual/selftest.py -v` on an export of the head: 44 tests, OK |
| `failing-first.txt` | the same 44 tests against round 3's `tests/virtual`, with no shim: the failing tests, by case count |
| `probes-r3-vs-r4.txt`, `probe_r3_vs_r4.py` | 16 constructs from R987-3 and R988-3, at three positions in each of the three service scripts, through round 3's profile and round 4's: exit status, whether the script changed, and whether the probe's command ran on the host |
| `mutants.py`, `mutants.txt` | 57 mutants of `tests/virtual`, each applied to a disposable copy; the self-tests kill all 57 |
| `reviewer-mutants-r987-3.txt`, `reviewer_mutants_r987_3_on_r4.py` | R987-3's `reviewer_mutants_r3.py` at this head, its list loaded unchanged: every valid mutant killed; the rows of the deleted reader are listed as such, and the rewritten ones re-pointed |
| `reviewer-mutants-r988-3.jsonl` | R988-3's `mutations.py`, run as published with this round's `mutants.py` |
| `reviewer-mutants-r988-3-ports.txt`, `reviewer_mutants_r988_3_ports.py` | R988-3's OWN-index re-pointed at the line that now takes ADP's index, and its OWN-cache probe |
| `checks.txt` | the privacy check of every added line, `git diff --check`, the scripts' shebangs, the reviewers' docstring and paragraph scripts, the commit messages, the trial merge with PR #34 and its checks, and the real-image smoke runs |

## Verifying the local CI run

This route needs git, `ssh-keygen`, and python3 with PyYAML. From an empty directory:

```sh
git clone -q https://github.com/kebag-logic/ti-sitara-am65x-bsp bsp
git -C bsp fetch -q origin bspqemu1202-review-evidence
git -C bsp archive FETCH_HEAD review-evidence/bspqemu1202-r4 | tar -x
cd review-evidence/bspqemu1202-r4
python3 -B local-ci/local_ci.py verify --out local-ci --allowed-signers local-ci/allowed_signers \
  --repo-dir ../../bsp --head 7ddcf2efd3ab398d476d261915963b46d8f3444f \
  --base 7791ccc923a98c70d86637df26a0a0ee7677bf16
```

It prints `MATCH: signature valid; head 7ddcf2e…, base 7791ccc…; 2 job legs across ['pull_request', 'push'], all success`, then the manifest's sha256.

`verify` checks the signature and the manifest's canonical form. It recomputes the subject, the merge tree, the workflow's digest and the job plan from the clone. Then it checks every step log against its digest, and the runner copy against `environment.runner_sha256`.

The evidence branch holds the head as its first parent, so the fetch above brings the head and its base, whatever happens to the pull request branch. `-B` keeps `local-ci/` as published.

The logs were redacted for host paths before the manifest was signed; in this run the redaction changed nothing. The signing key's fingerprint is `SHA256:dRI12tvJkhueTEGqsRutn2L+dT/5qqOCsCVzBU5CI7k`.

The runner is a local tool, not part of this repository.

## Replaying the mutants and the probes

```sh
python3 -I mutants.py CHECKOUT SCRATCH_DIR
python3 -I probe_r3_vs_r4.py ROUND3_TREE ROUND4_TREE SCRATCH_DIR
```

`CHECKOUT` is a checkout of the head. `mutants.py` copies `tests/virtual` into `SCRATCH_DIR` once per mutant and prints `57/57 killed`. `ROUND3_TREE` and `ROUND4_TREE` are `tests/virtual` at `015799d` and at the head; the probes and fixtures come from the round 4 `selftest.py`.

## What is not here

The raw act log stays private, because it carries host paths and a host address. `act/steps.txt` holds the step results it showed.

The Milan bridge RAUC bundles that the smoke set also ran against are unreleased, so their reports are not public. `checks.txt` gives their verdicts.
