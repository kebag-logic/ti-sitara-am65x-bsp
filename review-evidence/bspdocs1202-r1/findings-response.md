# Round 4 response to round 3 findings

- Reviewed head: `d8037dd382acbc554f96a6c2a1b7899d93d9416f`.
- Round 4 head: `04ae310052beccb8b4f01e763503a8ebf2f350a5`.
- Delta commits:
  - `16e5d98`: both gates parse Markdown with markdown-it-py; tests, contract, setup.
  - `04ae310`: the documentation index sentence about the tunables tables.

## Ruling applied

Every open round 3 finding is in the gates' hand-written Markdown parser. The class is settled by a manager ruling, quoted here (items 1, 5 and 6):

> 1. **Markdown (link check, paragraph-length check):**
>    - Parse with a real CommonMark parser: markdown-it-py, version pinned in tools/requirements.txt and installed the way CI installs it.
>    - Walk its token stream: links are `link_open` hrefs plus reference definitions; paragraphs are `paragraph_open` .. `paragraph_close` inline text (the visible words).
>    - Delete the hand-rolled segmentation, fence and inline-hiding code.
>    - Contract: the gate measures what CommonMark renders. Anything CommonMark does not render as a link or paragraph is out of scope; say so in the doc.
>
> 5. **Tests:** each rule above gets the reviewers' synthetic counter-examples as regression cases, and each must FAIL before the fix and PASS after.
>
> 6. **What is left after this:** a later finding that is a CommonMark or git edge case outside these contracts is RESIDUE, not NEGATIVE.

How `16e5d98` meets each item:

- **Item 1, parser.**
  - `tools/requirements.txt` pins markdown-it-py 4.0.0 and mdurl 0.1.2, each with its wheel and source hashes.
  - The documented install is `python3 -m pip install --require-hashes -r tools/requirements.txt`. Each gate's summary line prints the parser version.
  - Without the package, each gate prints that command and exits 1.
  - 4.0.0 is the version the external review used as its reference renderer.
- **Item 1, token stream.** `tools/doc_common.py` parses once with CommonMark, raw HTML on, plus the table extension.
  - Links: `link_open` hrefs, `image` srcs, every reference definition (`env["references"]`, with its line), and `href`/`src` attributes of raw HTML tokens, read with Python's `html.parser`.
  - Paragraphs: the inline text between `paragraph_open` and `paragraph_close`.
  - Anchors: GitHub's slug of each heading's rendered text, plus `id`/`name` attributes of raw HTML tokens only.
- **Item 1, deleted code.** `block_lines`, `visible_lines`, `_segments`, `_hide_inline`, the link scanner, the style gate's `blocks`/`interrupts`, and every fence, comment, definition and boundary regex are gone. `doc_common.py` went from 397 to 139 lines; the style gate from 128 to 65.
- **Item 1, contract.** `docs/testing/documentation.md` gains "Contract" and "Out of scope" sections.
  - The out-of-scope list names text in code blocks, code spans and comments, and Markdown inside raw HTML blocks.
  - It also names undefined shortcut references, and words in HTML blocks, headings and table cells.
  - The round 3 "Known limits" section and its "can only add findings" claim are removed.
  - The module headers state the same contract.
- **Item 5, tests.** 29 tests became 50. Every counter-example from both round 3 reports is a regression case, each in its own subtest.
  - Run against `d8037dd`'s three gate modules, 44 tests or subtests fail. All 50 pass at this head (`probes.txt` section 3; `tests-before-round3-tools.txt`).
- **Item 6.** Recorded for the next round: a CommonMark edge case outside this contract is residue.

## Internal review, round 3

- **F1, fail-closed contract.** Fixed by construction.
  - All 16 silent link forms and all 9 undercount forms are regression cases. The reviewer's `probe_r3.py` gives 0 of 25 silent and 0 of 12 undercounts at this head (`probes.txt` section 1).
  - There is one contract, in `documentation.md`. The module headers state it, and the absolute claim is gone.
  - The style gate keeps round 3's word rule, now Unicode: a run of letters or digits, and a compound or contraction counts once. A lone `===` adds no word.
  - Undercount form 2 is therefore tested as a 31-word quote paragraph above an unquoted `===`: the paragraph is counted, not dropped.
- **F2, end-tag-shaped text.** Fixed: only what CommonMark parses as a raw HTML tag is left out. The literal `</not a tag …>` case counts 31 words, and is a test.
- **F3, untested behaviours.** The mutants target code that no longer exists. Each stated behaviour now has a test through the parser:
  - the style gate's non-UTF-8 path through `main()`, and a non-UTF-8 link target;
  - an escaped backtick, `~~~` inside a backtick fence, and a heading ending a would-be code span;
  - a list closing after a blank line, and a thematic break making no heading;
  - a link inside a shortcut label, the words of a malformed link, and a definition after a blank line whose 31-word title is not counted.
  - Round 3's claim that the non-UTF-8 path was tested was true only for the link gate's helper. Both gates' `main()` are now tested.
- **R1, residue.** Applied in `04ae310` with the reviewer's exact sentence.
- **S1.** Left open for the owner: SK step 3 names two of the build script's labels, and step 2 still says "three".
- **S2.** Done: `NOT_UTF8` is defined once, in `doc_common.py`.

## External review, round 3

- **F1, inline segmentation.** Fixed by construction: code spans are markdown-it-py's `code_inline` tokens.
  - `F1_setext_boundary`, `F1_thematic_boundary`, `F1_premature_split_repairing` and `F1_premature_split_words` are tests. Each exits 1 through `main()` (`CommandLine.test_counterexamples_fail_both_gates`).
- **F2, fence indentation and container scope.** Fixed by construction: fences are CommonMark's `fence` tokens.
  - `F2_indented_fence`, `F2_list_fence_scope` and `F2_indented_fence_words`, plus the tab-indented form, are tests.
- **F3, inline hiding inside destinations and attributes.** Fixed by construction: no text is hidden before parsing.
  - `` [x]: `absent.md` `` gives a missing target, and the quoted backtick inside an HTML attribute is attribute data. Both are tests.
- **F4, style boundaries.** Fixed by construction: paragraphs are CommonMark's.
  - The pipe line without a delimiter row, the paragraph above `> ---`, and the indented `#` continuation each count 31. All three are tests.
  - The round 3 fixture that blessed a pipe-only line as a table now uses a real table.
- The reviewer's `review_probes.py` exits 0 at this head (`probes.txt` section 2). All 12 new cases require exit 1 and get it.
- Two prior controls in that script assert round 3 limits that the contract replaces, so a scratch copy changes only those two expectations. The diff is in `probes.txt`.
  - `indented_code_fail_closed`: indented code is code, so its link-shaped text is out of scope.
  - `internal_multiline_definition_unused`: CommonMark reads `[unused]:` over two lines as a definition, and every definition is checked, so it is now a finding.

## Other changes in the delta

- A rendered `[text](` or `[text][`, which CommonMark shows literally, is reported as "text looks like a link but is not rendered as one". It replaces round 3's "malformed link" and "undefined reference" findings. Bare `](`, a bit range such as `[6:3]`, and spaced brackets are not reported.
- The multi-line setext heading finding now points at the heading's first line, not its underline.
- One heading anchor changes on the real guides: the `tdm8-validation.md` title holds the text `<->`, which CommonMark renders, so GitHub's slug keeps its hyphen. No link uses it.
- Link-site coverage on the guides: 131 sites with the round 3 parser, 134 with this one, with no site lost. The three extra sites are external autolinks.
- The root README and `documentation.md` gain the install command.
