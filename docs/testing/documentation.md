# Documentation checks

Run these checks from the repository root with Python 3.10 or later. They require no third-party packages or network access.

```sh
python3 tools/check_doc_links.py
python3 tools/check_doc_style.py
python3 -m unittest discover -s tools -p 'test_doc_checks.py'
```

## Scope

- Both checks read root Markdown documents and every Markdown file under `docs/`.
- Fenced code blocks and HTML comments are hidden from both checks.
- The shared parser is `tools/doc_common.py`. Its header lists the accepted Markdown syntax.

## Links

- Validate local inline links and images, reference links and definitions, and HTML `href` or `src` attributes.
- Accept double-quoted, single-quoted, and parenthesised link titles, `<angle>` destinations, and nested brackets in labels.
- Check both targets of an image placed inside a link label.
- Match reference labels case-insensitively, with internal whitespace collapsed.
- Report a reference to an undefined label, and any `](` that does not parse as a link.
- Resolve relative links from the containing document; resolve leading slashes from the repository root.
- Check fragments on Markdown targets against ATX headings, setext headings, and explicit `id` or `name` anchors.
- Ignore external URLs. External availability needs separate verification.
- Plain source paths and generated artifact names in code spans are documentation, not navigable links.

## Style

- Keep prose paragraphs and list paragraphs within 30 words.
- Count wrapped continuation lines together. Split long explanations into short paragraphs or related bullets.
- Count prose next to an image; the image itself adds no words.
- A quote line holding only `>` separates two quote paragraphs.
- Exclude headings, tables, reference definitions, fenced code, inline code, link destinations, images, URLs, HTML tags, and comments from word counts.
- Use one level-one title per document and subordinate section headings.
- Preserve historical results and limitations. Flag uncertain or stale claims instead of treating them as current evidence.

## Known limits

- Indented code blocks are read as prose. A link-like example there is checked and reported, so put examples in fenced blocks.
- Raw HTML blocks are read as prose and their words are counted.

## CI

The `docs` workflow runs the three commands above on every pull request and every push to `main`. Each check exits 1 when it prints a finding and 0 otherwise.

None of the commands requires a build, hardware, or network access.
