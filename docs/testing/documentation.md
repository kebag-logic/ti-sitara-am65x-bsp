# Documentation checks

Run these checks from the repository root with Python 3.10 or later. They need no build, hardware, or network access once the parser is installed.

```sh
python3 -m pip install --require-hashes -r tools/requirements.txt
python3 tools/check_doc_links.py
python3 tools/check_doc_style.py
python3 tools/check_doc_placeholders.py
python3 -m unittest discover -s tools -p 'test_doc_checks.py'
```

## Parser

- The checks parse Markdown with [markdown-it-py](https://github.com/executablebooks/markdown-it-py), a CommonMark parser, plus GitHub's table extension.
- `tools/requirements.txt` pins its version and that of its one dependency, with hashes. Each check prints the parser version in its summary line.
- The shared code is `tools/doc_common.py`. Both checks read the parser's token stream; neither scans Markdown text itself.

## Contract

Both checks read root Markdown documents and every Markdown file under `docs/`. They measure what CommonMark renders.

- A link is a rendered link or image, a reference definition, or an `href` or `src` attribute in raw HTML.
- A paragraph is the text CommonMark renders as one paragraph.
- Code blocks, code spans, HTML comments, headings, and tables are what CommonMark makes of them.
- Anything CommonMark does not render as a link or a paragraph is out of scope.

Out of scope, therefore:

- Text inside indented or fenced code blocks, code spans, and HTML comments, even when it looks like a link.
- Markdown inside a raw HTML block, which CommonMark does not parse. Attributes of its tags are still checked.
- A shortcut reference such as `[label]` with no definition, which renders as plain text.
- Words in HTML blocks, headings, and table cells, which are not paragraphs.

## Links

- Check every rendered inline link, image, and reference link, wherever CommonMark finds it: in lists, quotes, tables, and headings.
- Every CommonMark link form counts: quoted or parenthesised titles, `<angle>` destinations, nested label brackets, and an image inside a link label, whose two targets are both checked.
- Reference labels match case-insensitively, with internal whitespace collapsed.
- Check every reference definition CommonMark keeps, used or not, including definitions inside lists and quotes; a repeated label keeps only its first.
- Check `href` and `src` attributes in raw HTML, read with Python's HTML parser.
- Resolve relative links from the containing document; resolve leading slashes from the repository root.
- Check fragments on Markdown targets against heading anchors and HTML `id` or `name` attributes.
- A heading's anchor is GitHub's slug of its rendered text. Repeated slugs get `-1`, `-2`, and so on.
- Report rendered bracketed text followed at once by `(` or `[`. CommonMark shows such text literally, so an intended link was lost.
- Report a setext heading written over several lines; its anchor is not computed. Write such a heading on one line.
- Report a Markdown document that is not valid UTF-8.
- Ignore external URLs. External availability needs separate verification.
- Plain source paths and generated artifact names in code spans are documentation, not navigable links.

## Style

- Keep paragraphs within 30 words: prose, list item, and block quote paragraphs alike.
- Split long explanations into short paragraphs or related bullets.
- A word is a run of letters or digits, in any script; an underscore or a combining accent ends a run.
- A hyphenated compound or a single contraction counts once, also when part of it is a link label. A lone `+`, `|`, `_` or `===` is no word.
- Count link labels and literal text. Do not count code spans, images, raw HTML tags, link destinations, or bare URLs.
- Prose next to an image counts; the image adds no words.

Paragraph boundaries are CommonMark's. For example:

- Wrapped continuation lines of a paragraph or list item count together.
- A quote line holding only `>` separates two quote paragraphs.
- Only a bullet or an ordered marker numbered 1 interrupts a paragraph, so a wrapped line starting `2026.` continues it. Inside a list, any marker starts a new item.
- A reference definition after a blank line is not counted. Inside a paragraph, a definition-shaped line is prose and counts.
- Use one level-one title per document and subordinate section headings.
- Preserve historical results and limitations. Flag uncertain or stale claims instead of treating them as current evidence.

## Placeholders

[`check_doc_placeholders.py`](../../tools/check_doc_placeholders.py) checks shell commands against the [placeholders table](../README.md#placeholders).

- Each bare uppercase word in an `sh`, `bash` or `shell` code block is a listed placeholder, part of one (`USER1` of `USER1@HOST1`), or a literal the script lists.
- It reads a block as the shell does: a quote may span lines, and `#` starts a comment only at the start of a word.
- Not checked: quoted text, comments, here-document bodies, URLs, a word inside a path, `$NAME`, `${NAME}`, `NAME=` and `{{NAME}}`.
- Not checked either: code spans, and blocks of any other language or none. Write commands with a placeholder in a shell block.
- Each listed placeholder appears, as a whole word, in some other document's code, so no row goes stale.

## Where guides live

Every guide lives under `docs/`. Comments in scripts, device trees and configuration name the `docs/` page.

The link check reports a `docs/` path named in any file git tracks that does not exist, so a moved page shows up there too.

## Tests

`tools/test_doc_checks.py` has a regression test for each behaviour above.

It also covers each Markdown form that a review found hiding a link or words; five of them also run through both checks' exit status.

## CI

CI must install `tools/requirements.txt` with `--require-hashes`, then run the four check commands above. Each check exits 1 when it prints a finding and 0 otherwise.

Without markdown-it-py, each check prints the install command and exits 1.
