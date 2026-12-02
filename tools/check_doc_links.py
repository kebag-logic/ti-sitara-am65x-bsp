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

Not checked: external URLs (any scheme or host), plain paths in code spans, fenced code, and HTML comments.
A "](" that does not parse as a link is reported as "malformed link" rather than skipped.
"""

import re
import sys
from urllib.parse import unquote, urlsplit

from doc_common import DEFINITION, ROOT, documents, hide_code_spans, links, normalize_label, visible_lines

# An ATX heading: up to three spaces, 1-6 "#", text, and an optional closing "#" run.
ATX_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
# A setext underline; it turns the paragraph line above it into a heading.
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
# Lines that cannot be the text of a setext heading.
NOT_SETEXT_TEXT = re.compile(r"^\s*(?:[-+*]\s|\d+[.)]\s|#|\||>|$)")


def slug(title):
    """Return GitHub's anchor for heading text: link labels and tags kept as text, lower case, punctuation dropped."""
    title = re.sub(r"!?\[([^]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]*>", "", title).strip().lower()
    return "".join(c for c in title if c.isalnum() or c in " _-").replace(" ", "-")


def anchors(text):
    """Return every fragment a link may use for this document.

    That is GitHub-style slugs of ATX and setext headings (repeats get -1, -2, ...) plus explicit id= and name=
    attributes.
    """
    result = set()
    previous = ""
    for _, line in visible_lines(text):
        result.update(re.findall(r"\b(?:id|name)=[\"']([^\"']+)[\"']", line))
        heading = ATX_HEADING.match(line)
        if heading:
            title = heading[1]
        elif SETEXT_UNDERLINE.match(line) and previous.strip() and not NOT_SETEXT_TEXT.match(previous):
            title = previous.strip()
        else:
            previous = line
            continue
        previous = ""
        base = slug(title)
        candidate, suffix = base, 0
        while candidate in result:
            suffix += 1
            candidate = f"{base}-{suffix}"
        result.add(candidate)
    return result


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
    body = hide_code_spans("\n".join("" if DEFINITION.match(line) else line for _, line in lines))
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
    failures = []
    for line, target, problem in link_sites(path.read_text(encoding="utf-8")):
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
            if fragment not in anchors(destination.read_text(encoding="utf-8")):
                failures.append((line, f"missing heading: {target}"))
    return failures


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
