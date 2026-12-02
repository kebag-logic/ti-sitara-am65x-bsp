# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `a60a3c2e082a5421c6a6c61928a1a4212ec6f1cb` (round 2).
- Previous reviewed head: `67ce884017fdf0928af12baffe3ffcd8f0497442` (round 1).
- [Command output](checks.txt)
- [Round 1 probe sets at this head](probes.txt)
- [Response to each round 1 finding](findings-response.md)
- [Moved files](moved-files.json)

## Scope

All 22 documentation files and assets were moved in one dedicated rename commit, `a4866cc`. Round 2 adds no moves.

The public base has 15 topic Markdown READMEs, plus the root overview and `README.silcons`. The remaining five moves are the Buildroot README, the boot-flow page, and three assets.

The root README is a short entry point. The original overview remains under `docs/reference/`; build, board, audio, network, and testing guides have separate directories.

## Results

- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, 21 tests, including every round 1 probe case and the command-line exit status.
- Round 1 probe sets: 20 of 21 and 21 of 21 match. The one difference is the documented indented-code limit, which fails closed.
- Required privacy check: PASS, zero private lines against the full base SHA; changed PDF bytes scanned.
- Banned-token grep: PASS, zero matches in added lines and commit messages.
- Protected files unchanged: `AGENTS.md`, `CONTRIBUTING.md`, `docs/virtual-testing.md`.
- PDF: unchanged since round 1; 35 pages retained, 37 symbolic substitutions.

## Limits

Historical statements are retained and flagged. External URLs, image builds, and hardware behavior were not validated by these documentation checks.

The PDF retains CC BY-NC-SA 4.0 licensing. Its companion page defines placeholders and explains the adaptation.
