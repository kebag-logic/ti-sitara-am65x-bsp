# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `d8037dd382acbc554f96a6c2a1b7899d93d9416f` (round 3).
- Previous reviewed head: `a60a3c2e082a5421c6a6c61928a1a4212ec6f1cb` (round 2).
- [Command output](checks.txt)
- [Probe results at this head](probes.txt), from [the additional probes](scripts/own_probes.py) and [the coverage comparison](scripts/compare_sites.py)
- [Response to each round 2 finding](findings-response.md)
- [Moved files](moved-files.json)

## Scope

All 22 documentation files and assets were moved in one dedicated rename commit, `a4866cc`. Rounds 2 and 3 add no moves.

The public base has 15 topic Markdown READMEs, plus the root overview and `README.silcons`. The remaining five moves are the Buildroot README, the boot-flow page, and three assets.

The root README is a short entry point. The original overview remains under `docs/reference/`; build, board, audio, network, and testing guides have separate directories.

## Results

- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, 29 tests, including every round 2 probe form and the command-line exit status.
- Round 2 probe sets: no silent link and no undercounted paragraph remain. The indented-code limit is documented and fails closed.
- Link sites: 127 on the round 2 head's guides and 128 on this head's guides, the same with the round 2 parser and the new one.
- Required privacy check: PASS, zero private lines against the full base SHA; changed PDF bytes scanned.
- Banned-token grep: PASS, zero matches in added lines and commit messages.
- Reserved workflow files `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head; the PR does not add them.
- PDF: unchanged since round 1; 35 pages retained, 37 symbolic substitutions.

## Limits

Historical statements are retained and flagged. External URLs, image builds, and hardware behavior were not validated by these documentation checks.

The PDF retains CC BY-NC-SA 4.0 licensing. Its companion page defines placeholders and explains the adaptation.
