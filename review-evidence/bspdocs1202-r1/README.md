# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `ed7e72b9fe73dc2b30f2003b82fb0f1c9c658f2d` (round 7).
- Previous reviewed head: `21f788b6fc8a9e2035a341d48dbf183843da3ea5` (round 6).
- [Command output](checks.txt)
- [Mutation probe](probes.txt)
- [Response to each round 6 finding](findings-response.md)
- [Moved files](moved-files.json)
- Script: [mutation probe](scripts/mutate_r6.py), unchanged from round 6.

## Scope

All 22 documentation files and assets were moved in one dedicated rename commit, `a4866cc`. Rounds 2 to 7 add no moves.

Round 7 writes every non-ASCII test input as a named `\u` escape. The test module's syntax tree is unchanged, so test behaviour is unchanged.

## Results

- Setup: `python3 -m pip install --require-hashes -r tools/requirements.txt` installs markdown-it-py 4.0.0 and mdurl 0.1.2.
- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, 59 tests, on Python 3.14 and 3.11.
- `tools/test_doc_checks.py` is pure ASCII; no tools source holds a raw U+0308.
- Mutation probe: 25 of 25 applicable mutants are killed, including `combining-accent`.
- Without markdown-it-py, each gate prints the install command and exits 1.
- Required privacy check: PASS, zero private lines against the full base SHA; the PDF bytes were scanned.
- Banned-token grep: PASS, zero matches in added lines and commit messages.
- Reserved workflow files `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head.

## Limits

The gates measure what CommonMark renders, as `docs/testing/documentation.md` states. External URLs, image builds, and hardware behavior were not validated.
