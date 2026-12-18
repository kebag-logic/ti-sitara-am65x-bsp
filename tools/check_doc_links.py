#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check local documentation links, images, references and heading fragments, offline.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 moves the documentation under docs/ and requires every internal
link to work, checked by a script in tools/ that CI can run. This is that check.

Setup: python3 -m pip install --require-hashes -r tools/requirements.txt
Usage: python3 tools/check_doc_links.py      (from any directory; the repository root is found from this file)

Exit status: 0 when every checked link resolves, 1 when any finding is printed. Each finding is printed as
"path:line: reason"; the last line is a summary.

Checked, as the CommonMark parser in doc_common reads root *.md files, docs/**/*.md and other tracked Markdown: every rendered link and
image, every reference definition CommonMark keeps (the first of a repeated label), used or not, and every
href/src attribute in raw HTML. A target must exist inside the repository; a fragment on a Markdown target must
name one of its headings or HTML id/name anchors.

Also reported: rendered bracketed text followed at once by "(" or "[", a link CommonMark did not parse; a setext
heading written over several lines, whose anchor is not computed; a document that is not valid UTF-8; and a
docs/*.md path, named in any other file git tracks (a script or device tree comment), that does not exist.

Not checked: external URLs (any scheme or host), and anything CommonMark does not render as a link, such as text
in code blocks, code spans and HTML comments.
"""

import fnmatch
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote, urlsplit

from doc_common import (NOT_UTF8, PARSER_VERSION, ROOT, documents, html_sites, inline_children, parse,
                        read_markdown, rendered_text)

# Raw HTML attributes that hold a link target, and those that name an anchor.
LINK_ATTRIBUTES = ("href", "src")
ANCHOR_ATTRIBUTES = ("id", "name")
# Rendered bracketed text followed at once by "(" or "[": an inline link, or a full or collapsed reference, that
# did not parse. NUL marks a link boundary or an escape (see link_sites()), so neither can supply the brackets.
LINK_SHAPED = re.compile(r"\[[^\0]*?\][(\[]")
# Finding for link-shaped text, which CommonMark shows as literal text, such as "[x](a b.md)" or "[x][undefined]".
LINK_SHAPED_TEXT = "text looks like a link but is not rendered as one"
# Finding for a setext heading written over several lines; its anchor is not computed (see headings()).
MULTILINE_SETEXT = "setext heading spans several lines; write it on one line so its anchor can be checked"
# A guide path named outside the Markdown documents: in a script, a device tree or a configuration comment.
CODE_REFERENCE = re.compile(r"(?<![\w/.-])docs/[\w./-]+\.md\b")
# Not read for it: patches name the patched repository's pages, tests name the pages of their fixtures.
CODE_REFERENCE_SKIP = ("*.patch", "tools/test_*.py")


def slug(title):
    """Return GitHub's anchor for rendered heading text.

    Lower case; every character that is not a letter, mark, number, connector, hyphen or space is dropped; each
    space becomes a hyphen.
    """
    kept = (c for c in title.lower() if c in " -" or unicodedata.category(c)[0] in "LMN"
            or unicodedata.category(c) == "Pc")
    return "".join(kept).replace(" ", "-")


def headings(tokens):
    """Yield (line, rendered text, problem) for every heading CommonMark finds.

    A heading over several lines (a setext heading whose text wraps) yields text None and problem
    MULTILINE_SETEXT: how a renderer joins those lines into an anchor is not pinned down here, so the gate reports
    the heading instead of guessing an anchor.
    """
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        inline = tokens[index + 1]
        if any(child.type in ("softbreak", "hardbreak") for child in inline.children or []):
            yield token.map[0] + 1, None, MULTILINE_SETEXT
        else:
            yield token.map[0] + 1, rendered_text(inline), None


def anchors(text):
    """Return every fragment a link may use for this document.

    That is GitHub's slug of each one-line heading, where a repeated slug gets -1, -2, ..., plus each id or name
    attribute in raw HTML.
    """
    tokens, _ = parse(text)
    slugs = set()
    for _, title, problem in headings(tokens):
        if problem:
            continue
        base = slug(title)
        candidate, suffix = base, 0
        while candidate in slugs:
            suffix += 1
            candidate = f"{base}-{suffix}"
        slugs.add(candidate)
    explicit = {value for _, name, value in html_sites(tokens) if name in ANCHOR_ATTRIBUTES and value}
    return slugs | explicit


def link_sites(tokens, references):
    """Yield (line, destination, problem) for every link in a parsed document, each reference definition included.

    problem is None for a destination to check; otherwise destination is None and problem says what is wrong.
    """
    for token in tokens:
        if token.type != "inline":
            continue
        for line, child in inline_children(token):
            if child.type == "link_open":
                yield line, child.attrGet("href"), None
            elif child.type == "image":
                yield line, child.attrGet("src"), None
        # Escapes become NUL, so an escaped "\[x\](y)" is not link-shaped. Link boundaries become NUL too, so the
        # text before and after a real link, as in "[[a](b)](c)", cannot join into link-shaped text.
        if LINK_SHAPED.search(rendered_text(token, keep_code=False, escape="\0", boundary="\0")):
            yield token.map[0] + 1, None, LINK_SHAPED_TEXT
    for definition in references.values():
        yield definition["map"][0] + 1, definition["href"], None
    for line, name, value in html_sites(tokens):
        if name in LINK_ATTRIBUTES:
            yield line, value, None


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
    tokens, references = parse(text)
    failures = [(line, problem) for line, _, problem in headings(tokens) if problem]
    for line, target, problem in link_sites(tokens, references):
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


def code_references(root, documented):
    """Yield (name, line, target) for each docs/*.md path that a tracked file, other than documented, names and
    that does not exist. Outside a git work tree there is nothing to read."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=False).stdout
    for name in filter(None, listed.decode().split("\0")):
        if root / name in documented or any(fnmatch.fnmatch(name, skip) for skip in CODE_REFERENCE_SKIP):
            continue
        try:
            text = (root / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for target in CODE_REFERENCE.findall(line):
                if not (root / target).is_file():
                    yield name, number, target


def main(root=ROOT):
    """Check every document under root, print the findings and a summary, and return the exit status (0 or 1)."""
    failures = 0
    paths = set(documents(root))
    # Component and board READMEs also link into docs. Avoid generated trees
    # (including the kernel checkout) by restricting additions to tracked files.
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "*.md"],
                             capture_output=True, check=False)
    paths.update(root / name for name in tracked.stdout.decode().split("\0") if name)
    paths = sorted(paths)
    for path in paths:
        for line, reason in check(path, root):
            print(f"{path.relative_to(root)}:{line}: {reason}")
            failures += 1
    for name, line, target in code_references(root, set(paths)):
        print(f"{name}:{line}: names {target}, which does not exist")
        failures += 1
    print(f"documentation links: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings; "
          f"markdown-it-py {PARSER_VERSION})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
