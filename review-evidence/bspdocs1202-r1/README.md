# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `21f788b6fc8a9e2035a341d48dbf183843da3ea5` (round 6).
- Previous reviewed head: `06de6d6738c45329ac37208e006464b1df76a0ce` (round 5).
- [Command output](checks.txt)
- [Mutation probe before and after](probes.txt)
- [Response to each round 5 finding](findings-response.md)
- [Moved files](moved-files.json)
- Script: [mutation probe](scripts/mutate_r6.py)

## Scope

All 22 documentation files and assets were moved in one dedicated rename commit, `a4866cc`. Rounds 2 to 6 add no moves.

Round 6 adds two word-rule tests and changes nothing else. A combining accent ends a word, and only a single contraction counts once.

## Results

- Setup: `python3 -m pip install --require-hashes -r tools/requirements.txt` installs markdown-it-py 4.0.0 and mdurl 0.1.2.
- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, 59 tests, on Python 3.14 and 3.11.
- Mutation probe: against the round 5 tests, the `combining-accent` and `single-contraction` mutants survive. At this head, 25 of 25 applicable mutants are killed.
- Without markdown-it-py, each gate prints the install command and exits 1.
- Required privacy check: PASS, zero private lines against the full base SHA; the PDF bytes were scanned.
- Banned-token grep: PASS, zero matches in added lines and commit messages.
- Reserved workflow files `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head.

## Limits

The gates measure what CommonMark renders, as `docs/testing/documentation.md` states. External URLs, image builds, and hardware behavior were not validated.
