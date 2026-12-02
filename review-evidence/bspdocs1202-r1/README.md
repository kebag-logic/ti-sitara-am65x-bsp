# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `67ce884017fdf0928af12baffe3ffcd8f0497442`.
- [Command output](checks.txt)
- [Moved files](moved-files.json)

## Scope

All 22 documentation files and assets were moved using a dedicated rename commit. This public base contains 14 topic Markdown READMEs and `README.silcons`.

The root README is a short entry point. The original overview remains under `docs/reference/`; build, board, audio, network, and testing guides have separate directories.

## Results

- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, nine tests including negative and boundary cases.
- Required privacy check: PASS, zero private lines against the full base SHA; changed PDF bytes scanned.
- Banned-token grep: PASS, zero matches in added text; PR body gate passed at 763 bytes.
- Protected files unchanged: `AGENTS.md`, `CONTRIBUTING.md`, `docs/virtual-testing.md`.
- PDF: 35 pages retained, 37 symbolic substitutions. Extracted word counts match per page after excluding substituted values.

## Limits

Historical statements are retained and flagged. External URLs, image builds, and hardware behavior were not validated by these documentation checks.

The PDF retains CC BY-NC-SA 4.0 licensing. Its companion page defines placeholders and explains the adaptation.
