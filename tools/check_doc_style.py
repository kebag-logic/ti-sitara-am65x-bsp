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
inline code, HTML comments, HTML start and end tags, images, link destinations and bare URLs. An image does not end
a paragraph: prose before or after it on the same paragraph is counted.

Paragraph boundaries follow CommonMark interruption: only a bullet or an ordered marker numbered 1 interrupts a
paragraph outside a list, and a definition-shaped line inside a paragraph is prose. A file that is not valid UTF-8
is a finding.
"""

import re
import sys

from doc_common import DEFINITION, ROOT, block_lines, documents, read_markdown, visible_lines, words

MAX_WORDS = 30
# A list item marker, "-", "+", "*", "N." or "N)", followed by whitespace; group 1 is the marker.
LIST_ITEM = re.compile(r"^\s*([-+*]|\d{1,9}[.)])\s+")
# A block quote marker run, such as "> " or "> > ".
QUOTE = re.compile(r"^\s*(?:>\s?)+")
# Lines that end the current paragraph and are not prose themselves: ATX headings, table rows, thematic breaks.
BOUNDARY = re.compile(r"^(?:#{1,6}(?:\s|$)|\||(?:[-*_][ \t]*){3,}$)")
# A setext underline turns the paragraph above it into a heading.
SETEXT_UNDERLINE = re.compile(r"^(?:=+|-+)$")
# Finding for a document that cannot be decoded.
NOT_UTF8 = "not valid UTF-8"


def interrupts(marker, in_list):
    """True when a list marker on a line inside an open paragraph starts a new list item.

    Inside a list any marker starts a sibling item. Outside one, CommonMark 5.3 lets only a bullet or an ordered
    marker numbered 1 interrupt a paragraph, so a wrapped line starting "2026. " continues the paragraph.
    """
    return in_list or marker[0] in "-+*" or marker[:-1] == "1"


def blocks(text):
    """Yield (first line number, paragraph text) for every prose paragraph and list paragraph.

    A list item starts a new paragraph; its wrapped, indented continuation lines join it. A quote marker is
    removed first, so a line holding only ">" separates two quote paragraphs. A reference definition ends no
    paragraph: inside one, a definition-shaped line is prose (CommonMark 4.7).

    Structure is read from block_lines(), where code spans are still present, so a line holding only code is not
    blank and a "+" after a code span is no list marker. The words come from visible_lines(), which has the same
    line lengths, so a marker's length cuts both lines at the same place.
    """
    paragraph = []  # the open paragraph's lines, quote and list markers removed
    first_line = 0
    is_list_item = False  # the open paragraph began with a list marker
    in_list = False  # a list is open, so any list marker starts a sibling item
    after_blank = False
    for (number, prose_line), line in zip(visible_lines(text), block_lines(text)):
        quote = QUOTE.match(line)
        cut = quote.end() if quote else 0
        cut += len(line[cut:]) - len(line[cut:].lstrip())
        content = line[cut:].rstrip()  # the line's structure, quote markers and indentation removed
        prose = prose_line[cut:].rstrip()  # the same span of the line, code and comments blanked
        if paragraph and SETEXT_UNDERLINE.match(content) and not is_list_item:
            paragraph = []  # the open lines are setext heading text, which is not counted
            continue
        if not content:
            after_blank = True
        elif after_blank:
            # An unindented line that is not a list item, after a blank line, closes any open list.
            in_list = in_list and (line[:1].isspace() or bool(LIST_ITEM.match(content)))
            after_blank = False
        boundary = (not content or BOUNDARY.match(content)
                    or (not paragraph and DEFINITION.match(content)))
        item = LIST_ITEM.match(content)
        starts_item = item and (not paragraph or interrupts(item[1], in_list))
        if boundary or starts_item:
            if paragraph:
                yield first_line, " ".join(paragraph)
                paragraph = []
            if boundary:
                continue
        if not paragraph:
            first_line = number
            is_list_item = bool(starts_item)
            in_list = in_list or is_list_item
        paragraph.append(prose[item.end():] if starts_item else prose)
    if paragraph:
        yield first_line, " ".join(paragraph)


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
        text = read_markdown(path)
        if text is None:
            print(f"{path.relative_to(root)}:1: {NOT_UTF8}")
            failures += 1
            continue
        for line, count, block in analyze(text):
            print(f"{path.relative_to(root)}:{line}: {count} words (maximum {MAX_WORDS}): {block}")
            failures += 1
    print(f"documentation style: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
