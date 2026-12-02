# Round 5 response to round 4 findings

- Reviewed head: `04ae310052beccb8b4f01e763503a8ebf2f350a5`.
- Round 5 head: `06de6d6738c45329ac37208e006464b1df76a0ce`, one commit.
- Files: `tools/doc_common.py`, `tools/check_doc_links.py`, `tools/check_doc_style.py`, `tools/test_doc_checks.py`, `docs/testing/documentation.md`, `docs/network/pb2-ethcap.md`.
- Tests: 50 became 57. Receipts: `checks.txt` and `probes.txt`.

## External review, round 4

- **F1, underscores in words.** Fixed.
  - `WORD` is now built from `LETTERS = [^\W_]+`, which is `\w` without the underscore: letters and digits, in any script.
  - Compounds, contractions, bare URLs and code spans keep their rules.
  - The Ethernet guide paragraph "No PHY interrupt." counted 31 words. It is split inside its bullet; no fact is removed. The full repository passes.
  - Test `StyleChecks.test_underscores_are_not_letters` covers three cases. `one_two` after 29 words counts 31, and a lone `_` adds no word. The original guide paragraph counts 31.
  - The reviewer's `review_probes.py` now gives `underscore_separator` 31/1 and `underscore_punctuation` 30/0 (`probes.txt` section 2).
  - Its `published_ethernet_guide` case reads line 159, which after the rewrap holds 20 words. The reviewer expected this fixture to mismatch once the wording was corrected.
- **F2, sentinels in word counts.** Fixed.
  - `rendered_text()` takes `boundary`, written at each link start and end. Its default is `""`, so the style check counts the text as rendered.
  - Only the link-shaped-text search passes `boundary="\0"`. Its escaped-bracket and real-link controls stay as tests.
  - The style check no longer replaces NUL in its printed paragraph, since none is written.
  - Test `StyleChecks.test_link_labels_join_the_text_around_them` covers the linked and plain compound and contraction after 29 words: each gives no finding.
  - The same test checks the linked compound after 30 words: it gives 31, printed as `well-known`.
  - `review_probes.py`: `linked_compound` and `linked_contraction` give 30/0, like their plain controls.

## Internal review, round 4

- **F1, stated behaviours without a test.** Fixed: each behaviour the reviewer listed has a test pinning the given finding.
  - `test_raw_html_src_and_html_block_attributes`: `<img src>` in an HTML block (line 2) and inline; `<a href>` inside a `<div>` block (line 2); a self-closing `<img src/>`.
  - `test_raw_html_name_and_id_anchors`: `<a name>` inline and `<div id>` as an HTML block are anchors; `#nospot` is a missing heading.
  - `test_link_boundaries_keep_text_from_joining_into_a_link_shape`: `[[a](guide.md)](y)` gives no finding.
  - `test_slugs_keep_marks_and_connectors`: `## snake_case` and a decomposed `## Café` give `snake_case` and `cafe` plus U+0301.
  - `test_raw_tag_over_two_lines_advances_the_line`: the link after `<span\nclass="x">` is reported on line 2.
  - `handle_startendtag = handle_starttag` is deleted. `HTMLParser`'s default already calls `handle_starttag`; the self-closing test pins that.
  - The reviewer's `mutate_r4.py`, re-aimed where code moved, gives KILLED for all 23 applicable mutants, including three new ones for the word fixes. `startendtag` reads NOT-APPLIED (`probes.txt` section 1).
- **R1.** Applied: five forms also run through both checks' exit status. The sentence is split into two paragraphs to stay within 30 words.
- **R2.** Applied: "CI must install `tools/requirements.txt` with `--require-hashes`, then run the three check commands above."
- **R3.** Applied in `documentation.md` and the link check's header: a repeated label keeps only its first definition.
- **R4.** Superseded by external F1. The underscore is no longer a word character, so the wording is the corrected rule.
  - `documentation.md`, `doc_common.py` and the style check header now say: an underscore or a combining accent ends a run.
  - They also say: a lone `_` is no word, and a compound partly in a link label counts once.
- **R5.** Applied: the `inline_children` docstring states that a wrapped code span or link destination may report an earlier line.
- **R6.** Applied: both test comments use the reviewer's wording.
- **S1, S2, S3.** Left open: suggestions, not required for this round.

## Not changed

- External URLs, image builds and hardware behaviour were not validated.
- `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head; the PR does not add them.
