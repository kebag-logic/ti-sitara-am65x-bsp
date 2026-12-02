#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Require every paragraph in the documentation to have at most 30 words.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 restyles the documentation to paragraphs of 30 words or fewer,
checked by a script in tools/ that CI can run. This is that check.

Setup: python3 -m pip install --require-hashes -r tools/requirements.txt
Usage: python3 tools/check_doc_style.py      (from any directory; the repository root is found from this file)

Exit status: 0 when no paragraph exceeds the limit, 1 when any finding is printed. Each finding is printed as
"path:line: N words (maximum 30): paragraph"; the last line is a summary.

A paragraph is what the CommonMark parser in doc_common renders as one: prose, list item and block quote
paragraphs alike. Its words are the rendered text, link labels included. Not counted: code spans, images, raw
HTML tags, link destinations and bare URLs. Headings, tables, code blocks, HTML blocks and reference definitions
are not paragraphs. A word is a run of letters or digits in any script; an underscore or a combining accent ends a
run. A hyphenated compound or a single contraction counts once, also when part of it is a link label. A file that is
not valid UTF-8 is a finding.
"""

import sys

from doc_common import NOT_UTF8, PARSER_VERSION, ROOT, documents, parse, read_markdown, rendered_text, words

MAX_WORDS = 30


def paragraphs(text):
    """Yield (first line number, rendered text) for every paragraph CommonMark finds in text, code spans left out."""
    tokens, _ = parse(text)
    for index, token in enumerate(tokens):
        if token.type == "paragraph_open":
            yield token.map[0] + 1, rendered_text(tokens[index + 1], keep_code=False)


def analyze(text):
    """Return (line, word count, paragraph) for every paragraph in text longer than MAX_WORDS."""
    found = []
    for line, paragraph in paragraphs(text):
        count = words(paragraph)
        if count > MAX_WORDS:
            found.append((line, count, " ".join(paragraph.split())))
    return found


def main(root=ROOT):
    """Check every document under root, print the findings and a summary, and return the exit status (0 or 1)."""
    failures = 0
    paths = documents(root)
    for path in paths:
        text = read_markdown(path)
        if text is None:
            print(f"{path.relative_to(root)}:1: {NOT_UTF8}")
            failures += 1
            continue
        for line, count, paragraph in analyze(text):
            print(f"{path.relative_to(root)}:{line}: {count} words (maximum {MAX_WORDS}): {paragraph}")
            failures += 1
    print(f"documentation style: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings; "
          f"markdown-it-py {PARSER_VERSION})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
