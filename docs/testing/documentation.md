# Documentation checks

Run these checks from the repository root with Python 3.10 or later. They require no third-party packages or network access.

```sh
python3 tools/check_doc_links.py
python3 tools/check_doc_style.py
python3 -m unittest discover -s tools -p 'test_doc_checks.py'
```

## Links

- Check root Markdown documents and every Markdown file under `docs/`.
- Validate local file links, images, reference definitions, explicit reference links, HTML links, and Markdown heading fragments.
- Resolve relative links from the containing document; resolve leading slashes from the repository root.
- Ignore external URLs and fenced code examples. External availability needs separate verification.
- Use ATX headings (`# Heading`) and explicit link destinations. Shortcut references are checked through their definitions.
- Plain source paths and generated artifact names in code spans are documentation, not navigable links.

## Style

- Keep prose paragraphs and list paragraphs within 30 words.
- Count wrapped continuation lines together. Split long explanations into short paragraphs or related bullets.
- Headings, tables, fenced code, inline code, link destinations, and comments are excluded from prose word counts.
- Use one level-one title per document and subordinate section headings.
- Preserve historical results and limitations. Flag uncertain or stale claims instead of treating them as current evidence.

## CI

CI can run the three commands above directly. Each exits nonzero when a check fails; none requires a build, hardware, or network access.
