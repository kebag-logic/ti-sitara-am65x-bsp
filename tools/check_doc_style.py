#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Require every prose paragraph and list paragraph in the documentation to have at most 30 words.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 restyles the documentation to paragraphs of 30 words or fewer,
checked by a script in tools/ that CI can run. This is that check.

Usage: python3 tools/check_doc_style.py      (from any directory; the repository root is found from this file)

Exit status: 0 when no paragraph exceeds the limit, 1 when any finding is printed. Each finding is printed as
"path:line: N words (maximum 30): paragraph"; the last line is a summary.

Counted: visible words of paragraphs, list items with their wrapped continuation lines, block quotes, and link
labels. Not counted: headings (ATX and setext), table rows, thematic breaks, reference definitions, fenced code,
inline code, HTML comments and tags, images, link destinations and bare URLs. An image does not end a paragraph:
prose before or after it on the same paragraph is counted.
"""

import re
import sys

from doc_common import DEFINITION, ROOT, documents, visible_lines, words

MAX_WORDS = 30
# A list item marker: "-", "+", "*", "1." or "1)" followed by whitespace.
LIST_ITEM = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")
# A block quote marker run, such as "> " or "> > ".
QUOTE = re.compile(r"^\s*(?:>\s?)+")
# Lines that end the current paragraph and are not prose themselves: ATX headings, table rows, thematic breaks.
BOUNDARY = re.compile(r"^(?:#{1,6}(?:\s|$)|\||(?:[-*_][ \t]*){3,}$)")
# A setext underline turns the paragraph above it into a heading.
SETEXT_UNDERLINE = re.compile(r"^(?:=+|-+)$")


def blocks(text):
    """Yield (first line number, paragraph text) for every prose paragraph and list paragraph.

    A list item starts a new paragraph; its wrapped, indented continuation lines join it. A quote marker is
    removed first, so a line holding only ">" separates two quote paragraphs.
    """
    pending = []
    start = 0
    for number, line in visible_lines(text):
        content = QUOTE.sub("", line).strip()
        if pending and SETEXT_UNDERLINE.match(content) and not LIST_ITEM.match(pending[0][0]):
            pending = []  # the pending lines are setext heading text, which is not counted
            continue
        boundary = not content or BOUNDARY.match(content) or DEFINITION.match(content)
        item = LIST_ITEM.match(content)
        if boundary or item:
            if pending:
                yield start, " ".join(text for _, text in pending)
                pending = []
            if boundary:
                continue
        if not pending:
            start = number
        pending.append((content, LIST_ITEM.sub("", content)))
    if pending:
        yield start, " ".join(text for _, text in pending)


def analyze(text):
    """Return (line, word count, paragraph) for every paragraph in text longer than MAX_WORDS."""
    found = []
    for line, block in blocks(text):
        count = words(block)
        if count > MAX_WORDS:
            found.append((line, count, block))
    return found


def main(root=ROOT):
    """Check every document under root, print the findings and a summary, and return the exit status (0 or 1)."""
    failures = 0
    paths = documents(root)
    for path in paths:
        for line, count, block in analyze(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(root)}:{line}: {count} words (maximum {MAX_WORDS}): {block}")
            failures += 1
    print(f"documentation style: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
