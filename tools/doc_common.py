#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shared, dependency-free Markdown scanning for documentation checks."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def documents(root=ROOT):
    """Check root entry points and the entire documentation tree."""
    return sorted(set(root.glob("*.md")) | set((root / "docs").rglob("*.md")))


def visible_lines(text):
    """Yield prose lines, preserving line numbers and hiding code/comments."""
    fence = None
    comment = False
    for number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            run = marker[1]
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence):
                fence = None
            yield number, ""
            continue
        if fence:
            yield number, ""
            continue
        if comment:
            if "-->" not in line:
                yield number, ""
                continue
            line = line.split("-->", 1)[1]
            comment = False
        while "<!--" in line:
            before, after = line.split("<!--", 1)
            if "-->" in after:
                line = before + after.split("-->", 1)[1]
            else:
                line = before
                comment = True
        yield number, line


def plain_text(text):
    """Count visible labels, not destinations or executable code spans."""
    text = re.sub(r"`+[^`]*`+", "", text)
    text = re.sub(r"!?\[([^]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^]]*)\]\[[^]]*\]", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"[*_~]", "", text)


def words(text):
    return len(re.findall(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)?(?:-[A-Za-z0-9]+)*", plain_text(text)))
