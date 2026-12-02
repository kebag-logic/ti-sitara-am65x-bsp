#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Require prose paragraphs and list paragraphs of at most 30 words."""

import re
from doc_common import ROOT, documents, visible_lines, words

MAX_WORDS = 30
LIST = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")


def blocks(text):
    """Treat wrapped list text as one paragraph, including indented continuations."""
    pending = []
    start = 0
    for number, line in visible_lines(text):
        stripped = line.strip()
        boundary = not stripped or re.match(r"^(?:#{1,6}\s|\||[-*_]{3,}$|!\[|\[[^]]+\]:)", stripped)
        item = LIST.match(line)
        if boundary or item:
            if pending:
                yield start, " ".join(pending)
                pending = []
            if boundary:
                continue
        if not pending:
            start = number
        pending.append(LIST.sub("", line).strip().lstrip("> "))
    if pending:
        yield start, " ".join(pending)


def analyze(text):
    return [(line, words(block), block) for line, block in blocks(text) if words(block) > MAX_WORDS]


def main():
    failures = 0
    paths = documents()
    for path in paths:
        for line, count, block in analyze(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(ROOT)}:{line}: {count} words (maximum {MAX_WORDS}): {block}")
            failures += 1
    print(f"documentation style: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings)")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
