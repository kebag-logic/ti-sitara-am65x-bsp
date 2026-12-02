# Round 2 response to round 1 findings

- Reviewed head: `67ce884017fdf0928af12baffe3ffcd8f0497442`.
- Round 2 head: `a60a3c2e082a5421c6a6c61928a1a4212ec6f1cb`.
- Delta commits:
  - `0b26fd7`: the gates, their tests, and the gate contract.
  - `a60a3c2`: the guide text.

## Internal review, round 1

- **F1, placeholders as defaults.**
  - The default columns in the three audio guides now name each board's tracked `tdm8.env` file.
  - The notes say the shipped addresses are distinct, which the tracked files confirm.
  - The Ethernet Cap guide uses `CAP_ADDRESS` and `USB0_ADDRESS`. The manual steps use `ETH1_ADDRESS` and `USB0_ADDRESS`.
  - The `interfaces` row describes the shipped static address without repeating it.
  - The vendor factory hostname `myd-am62x` is restored.
  - The index states both labelling rules.
- **F2, local account name.** The recovery paragraph now says "the console user is in `dialout`".
- **F3, unpublished references.** The AVB guide states that the porting plan and validation procedure are not published. The unparseable phrase is gone.
- **F4, split sentence.** The P0 bootloader sentence is rejoined. The paragraph is split at a sentence boundary instead.
- **F5, SRAM note.** The note now matches the image: the SDK 08.00 R5 SPL layout, plus the SDK 08.01 TF-A relocation note.
- **F6, unchecked forms.**
  - A shared parser in `tools/doc_common.py` now reads single-quoted and parenthesised titles, images inside link labels, and nested label brackets.
  - It also handles setext headings, trailing spaces after a heading, and escaped brackets.
  - A `](` that does not parse is reported as `malformed link`.
  - The style check counts prose next to an image.
  - `docs/testing/documentation.md` lists every accepted form and both known limits.
  - Tests cover each case, the document scope, and the exit status.
- **F7, script readability.**
  - Link resolution is a named function, `local_target`, with a docstring for each rule.
  - Each pattern has a comment, and every function has a docstring.
  - `link_sites` returns an explicit `problem` field instead of a `None` sentinel. Each `main` returns 0 or 1.
  - The `documents` docstring is corrected.
  - The two CLI scripts are mode 100755; the library and test modules have no shebang.
  - Each module header states usage, exit status, and limits.

## External review, round 1

- **F1, host account.** Fixed together with internal F2.
- **F2, link forms.** Single-quoted and parenthesised titles and unquoted HTML attributes are now checked. Reference labels are compared with whitespace collapsed. All four cases are tested.
- **F3, image-led prose.** Images no longer end a paragraph and add no words. A test covers the 30 and 31 word boundary after a leading image.
- **F4, inventory count.** The public base has 15 topic Markdown READMEs. The PR body and this archive now say 15, and the 22-file total is unchanged.
- **F5, dead import.** The unused `Path` import is removed. No unused imports remain in the four modules.
- **F6, traceability.** Each module header names #32 and the clause of its scope that the module enforces.
- **Residue R1.** Both malformed sentences in the MYIR guide are fixed.

## Internal residue

- R1: the count is now 15 in the PR body and in this archive.
- R2: the `sd-card.md` typos are fixed.
- R3: lower-case file-stem link labels now use the index titles, 64 sites in all.
- R4: the overview is titled "Original repository overview" and records its original title.
- R5: the gPTP sentence restores its causal link.
- R6: the `fetch.sh` gap names `LINUX_REPO` and the three empty clone destinations.

## Suggestions

- S4 is done: setext and trailing-space headings and escaped brackets are now supported. Indented code blocks are documented as a limit, and their links are still reported.
- S1, S2, S3 and S5 are open; they are listed for the owner, not dropped:
  - S1: this PR adds no CI workflow; wiring the three documented commands into CI is left to the owner.
  - S2: the PDF is not changed again; its colophon and companion page keep the change notice.
  - S3: the repeated historical banner is kept.
  - S5: no new README is added outside `docs/`.

## Probe results at the round 2 head

- Internal probe set: 20 of 21 match. The remaining case is a link inside an indented code block, the documented limit. It fails closed.
- External probe set: 21 of 21 match.
- Link-site coverage on the current guides is unchanged: 126 sites before and after the parser change.
