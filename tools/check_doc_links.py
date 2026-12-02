#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check local documentation links, images, references and heading fragments, offline.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 moves the documentation under docs/ and requires every internal
link to work, checked by a script in tools/ that CI can run. This is that check.

Usage: python3 tools/check_doc_links.py      (from any directory; the repository root is found from this file)

Exit status: 0 when every checked link resolves, 1 when any finding is printed. Each finding is printed as
"path:line: reason"; the last line is a summary.

Checked: inline links and images, reference links and definitions, and HTML href/src attributes in root *.md files
and docs/**/*.md (see doc_common for the accepted syntax). A target must exist inside the repository; a fragment
on a Markdown target must name one of its headings or explicit id/name anchors.

Also reported: a bracketed label followed by "(" that does not parse as a link ("malformed link"), a setext heading
written over several lines (its anchor is not computed), and a document that is not valid UTF-8.

Not checked: external URLs (any scheme or host), plain paths in code spans, fenced code, and HTML comments.
"""

import re
import sys
from urllib.parse import unquote, urlsplit

from doc_common import (DEFINITION, ROOT, documents, links, normalize_label, read_markdown,
                        visible_lines)

# An ATX heading: up to three spaces, 1-6 "#", text, and an optional closing "#" run.
ATX_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
# A setext underline; it turns the paragraph above it into a heading.
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
# A thematic break, which ends a paragraph without making it a heading.
THEMATIC_BREAK = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:_[ \t]*){3,}|(?:-[ \t]*){3,})$")
# Lines that open a list item, table row or quote; the lines after them continue that block, not a paragraph.
CONTAINER_LINE = re.compile(r"^\s*(?:[-+*]\s|\d{1,9}[.)]\s|\||>)")
# Explicit anchors: id="..." or name="..." attributes.
ID_ATTRIBUTE = re.compile(r"\b(?:id|name)=[\"']([^\"']+)[\"']")
# Finding for a document that cannot be decoded.
NOT_UTF8 = "not valid UTF-8"
# Finding for a setext heading written over several lines; its anchor is not computed (see headings()).
MULTILINE_SETEXT = "setext heading spans several lines; write it on one line so its anchor can be checked"


def slug(title):
    """Return GitHub's anchor for heading text: link labels and tags kept as text, lower case, punctuation dropped."""
    title = re.sub(r"!?\[([^]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]*>", "", title).strip().lower()
    return "".join(c for c in title if c.isalnum() or c in " _-").replace(" ", "-")


def headings(text):
    """Yield (line, title, problem) for every ATX and setext heading in text.

    A setext heading whose text spans several lines yields title None and problem MULTILINE_SETEXT: how a
    renderer joins those lines into an anchor is not pinned down here, so the gate reports the heading instead of
    guessing an anchor. A setext underline after a list item, table row or quote, or after their continuation
    lines, is a thematic break, not a heading.
    """
    paragraph = []  # lines of the open paragraph, which a setext underline would turn into a heading
    in_container = False  # the open block is a list item, table row or quote, so no setext heading can follow
    for number, line in visible_lines(text, keep_code=True):
        heading = ATX_HEADING.match(line)
        underline = SETEXT_UNDERLINE.match(line)
        if heading:
            yield number, heading[1], None
        elif underline and paragraph and not in_container:
            if len(paragraph) == 1:
                yield number, paragraph[0].strip(), None
            else:
                yield number, None, MULTILINE_SETEXT
        elif underline or THEMATIC_BREAK.match(line) or not line.strip():
            pass  # a break or a blank line ends the open block
        elif CONTAINER_LINE.match(line):
            paragraph, in_container = [], True
            continue
        elif not in_container:
            paragraph.append(line)
            continue
        else:
            continue  # a continuation line of the open list item, table row or quote
        paragraph, in_container = [], False


def anchors(text):
    """Return every fragment a link may use for this document.

    That is GitHub-style slugs of ATX and one-line setext headings, where a repeated slug gets -1, -2, ..., plus
    explicit id= and name= attributes.
    """
    slugs = set()
    for _, title, problem in headings(text):
        if problem:
            continue
        base = slug(title)
        candidate, suffix = base, 0
        while candidate in slugs:
            suffix += 1
            candidate = f"{base}-{suffix}"
        slugs.add(candidate)
    explicit = {anchor for _, line in visible_lines(text, keep_code=True) for anchor in ID_ATTRIBUTE.findall(line)}
    return slugs | explicit


def link_sites(text):
    """Yield (line, destination, problem) for every link in text, including each reference definition.

    problem is None for a link to check; otherwise destination is None and problem says why the link is unusable.
    """
    lines = list(visible_lines(text))
    definitions = {}
    for _, line in lines:
        match = DEFINITION.match(line)
        if match:
            definitions.setdefault(normalize_label(match[1]), match[2].strip("<>"))
    # Definition lines are checked once below; blank them so the inline scan does not read them as shortcut links.
    # Newlines stay, so a wrapped link destination still parses and offsets still map to line numbers.
    # A definition-shaped line inside a paragraph is text to CommonMark; checking it as a definition can only add
    # findings.
    body = "\n".join("" if DEFINITION.match(line) else line for _, line in lines)
    for link in links(body, definitions):
        yield body.count("\n", 0, link.start) + 1, link.destination, link.problem
    for number, line in lines:
        match = DEFINITION.match(line)
        if match:
            yield number, match[2].strip("<>"), None


def local_target(target, source, root):
    """Return the file a local link target names, or None for an external URL.

    A leading "/" is relative to the repository root, as GitHub renders it; any other path is relative to the
    linking document; an empty path ("#fragment" only) is the linking document itself.
    """
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return None
    path = unquote(parsed.path)
    if not path:
        return source
    if path.startswith("/"):
        return (root / path.lstrip("/")).resolve()
    return (source.parent / path).resolve()


def check(path, root=ROOT):
    """Return a list of (line, reason) findings for the Markdown file at path; empty means every link resolves."""
    text = read_markdown(path)
    if text is None:
        return [(1, NOT_UTF8)]
    failures = [(line, problem) for line, _, problem in headings(text) if problem]
    for line, target, problem in link_sites(text):
        if problem:
            failures.append((line, problem))
            continue
        destination = local_target(target, path, root)
        if destination is None:
            continue
        fragment = unquote(urlsplit(target).fragment)
        if not destination.is_relative_to(root.resolve()):
            failures.append((line, f"link leaves repository: {target}"))
        elif not destination.exists():
            failures.append((line, f"missing target: {target}"))
        elif fragment and destination.suffix == ".md":
            target_text = read_markdown(destination)
            if target_text is None:
                failures.append((line, f"target is not valid UTF-8: {target}"))
            elif fragment not in anchors(target_text):
                failures.append((line, f"missing heading: {target}"))
    return sorted(failures)


def main(root=ROOT):
    """Check every document under root, print the findings and a summary, and return the exit status (0 or 1)."""
    failures = 0
    paths = documents(root)
    for path in paths:
        for line, reason in check(path, root):
            print(f"{path.relative_to(root)}:{line}: {reason}")
            failures += 1
    print(f"documentation links: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
