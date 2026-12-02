#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check local Markdown links, images, reference links and heading fragments offline."""

from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
from doc_common import ROOT, documents, visible_lines

# Destinations may contain one level of balanced parentheses or an optional title.
INLINE = re.compile(r"!?\[[^\]\n]*\]\(\s*(<[^>]+>|(?:[^\s()]|\([^()]*\))+)(?:\s+\"[^\"]*\")?\s*\)")
DEFINITION = re.compile(r"^\s*\[([^]]+)\]:\s*(<[^>]+>|\S+)")
REFERENCE = re.compile(r"!?\[([^]\n]+)\]\[([^]\n]*)\]")


def anchors(text):
    """GitHub-style heading slugs, including repeated headings and explicit IDs."""
    result = set()
    for _, line in visible_lines(text):
        result.update(re.findall(r"\b(?:id|name)=[\"']([^\"']+)[\"']", line))
        match = re.match(r"^ {0,3}#{1,6}\s+(.+?)(?:\s+#+)?$", line)
        if not match:
            continue
        title = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", match[1])
        title = re.sub(r"<[^>]*>", "", title).lower()
        slug = "".join(c for c in title if c.isalnum() or c in " _-").replace(" ", "-")
        candidate, suffix = slug, 0
        while candidate in result:
            suffix += 1
            candidate = f"{slug}-{suffix}"
        result.add(candidate)
    return result


def targets(text):
    lines = list(visible_lines(text))
    definitions = {}
    for _, line in lines:
        match = DEFINITION.match(line)
        if match:
            definitions[match[1].casefold()] = match[2].strip("<>")
    # Keep newlines so wrapped link destinations work and diagnostics remain accurate.
    visible = "\n".join(line if not DEFINITION.match(line) else "" for _, line in lines)
    visible = re.sub(r"`+[^`]*`+", lambda m: "\n" * m[0].count("\n"), visible)
    for match in INLINE.finditer(visible):
        yield visible[:match.start()].count("\n") + 1, match[1].strip("<>")
    for match in REFERENCE.finditer(visible):
        key = (match[2] or match[1]).casefold()
        yield visible[:match.start()].count("\n") + 1, definitions.get(key)
    for match in re.finditer(r"\b(?:href|src)=[\"']([^\"']+)[\"']", visible):
        yield visible[:match.start()].count("\n") + 1, match[1]
    # Also validate unused reference definitions and shortcut reference links.
    for number, line in lines:
        match = DEFINITION.match(line)
        if match:
            yield number, match[2].strip("<>")


def check(path, root=ROOT):
    failures = []
    for line, target in targets(path.read_text(encoding="utf-8")):
        if target is None:
            failures.append((line, "undefined reference"))
            continue
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc:
            continue
        name = unquote(parsed.path)
        destination = ((root / name.lstrip("/")) if name.startswith("/") else path.parent / name) if name else path
        destination = destination.resolve()
        if not destination.is_relative_to(root.resolve()):
            failures.append((line, f"link leaves repository: {target}"))
        elif not destination.exists():
            failures.append((line, f"missing target: {target}"))
        elif parsed.fragment and destination.suffix == ".md":
            if unquote(parsed.fragment) not in anchors(destination.read_text(encoding="utf-8")):
                failures.append((line, f"missing heading: {target}"))
    return failures


def main():
    failures = 0
    paths = documents()
    for path in paths:
        for line, reason in check(path):
            print(f"{path.relative_to(ROOT)}:{line}: {reason}")
            failures += 1
    print(f"documentation links: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {failures} findings)")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
