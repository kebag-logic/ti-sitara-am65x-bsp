# SPDX-License-Identifier: Apache-2.0
"""Dependency-free Markdown scanning shared by the documentation gates.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 asks for documentation under docs/ with working internal links
and paragraphs of at most 30 words, checked by scripts in tools/ that CI can run. This module holds the Markdown
parsing both gates need, so the link gate and the style gate read the same constructs the same way.

Scope: root *.md files plus every *.md file under docs/ (documents()).

Recognised constructs (a CommonMark/GitHub subset):
- fenced code blocks (``` or ~~~) and HTML comments are hidden from both gates;
- inline links and images, with nested brackets in the label, one level of balanced parentheses in the destination,
  <angle> destinations, and titles in "double", 'single' or (parenthesised) form;
- full [text][label], collapsed [label][] and shortcut [label] references, with labels compared after case folding
  and whitespace collapsing;
- reference definitions [label]: destination, with an optional title;
- backslash-escaped brackets, which are literal text, not links.

Known limits: indented code blocks (four leading spaces) are read as prose, so a link-like example there is checked
and reported; write examples in fenced blocks instead. Raw HTML blocks are read as prose.
"""

from pathlib import Path
import re
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]

# A reference definition must fill its whole line: "[label]: destination" plus an optional quoted or parenthesised
# title. A line such as "[a]: b and more words" is not a definition in CommonMark, so it stays prose.
DEFINITION = re.compile(
    r"""^ {0,3}\[((?:\\.|[^\\\[\]])+)\]:[ \t]*(<[^<>\n]*>|\S+)"""
    r"""(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*$"""
)

# An HTML start tag, and the href/src attributes inside one, quoted or unquoted.
HTML_TAG = re.compile(r"<[A-Za-z][A-Za-z0-9-]*\b[^<>]*>")
HTML_URL = re.compile(r"""\b(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""", re.IGNORECASE)


class Link(NamedTuple):
    """One link found in visible Markdown text.

    start, end: offsets of the whole construct in the scanned text.
    label: the bracketed label text (empty for HTML links).
    destination: the link target, or None when problem is set.
    problem: None for a usable link, else why no destination exists (undefined reference, malformed link).
    image: True for ![...](...) images.
    """
    start: int
    end: int
    label: str
    destination: str | None
    problem: str | None
    image: bool


def documents(root=ROOT):
    """Return the Markdown files both gates cover: root *.md files and every *.md file under docs/."""
    return sorted(set(root.glob("*.md")) | set((root / "docs").rglob("*.md")))


def visible_lines(text):
    """Yield (line number, text) for every line; fenced code and HTML comments come back blank.

    Blank placeholders keep line numbers stable, so findings point at the source line.
    """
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


def hide_code_spans(text):
    """Replace inline code spans with spaces of equal length, so offsets and line numbers stay valid."""
    return re.sub(r"(`+)(?:(?!\1).)+?\1", lambda m: re.sub(r"[^\n]", " ", m[0]), text, flags=re.DOTALL)


def normalize_label(label):
    """Reference labels match case-insensitively with internal whitespace collapsed (CommonMark 4.7)."""
    return " ".join(label.split()).casefold()


def escaped(text, index):
    """True when the character at index is preceded by an odd number of backslashes."""
    count = 0
    while index - count - 1 >= 0 and text[index - count - 1] == "\\":
        count += 1
    return count % 2 == 1


def _closing_bracket(text, start):
    """Return the index of the "]" matching the "[" at start, or None; a label never spans a blank line."""
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "\n" and text.startswith("\n", index + 1):
            return None
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _skip_space(text, index):
    """Skip spaces, tabs and at most one line break, as CommonMark allows around a link destination."""
    newline = False
    while index < len(text) and text[index] in " \t\n":
        if text[index] == "\n":
            if newline:
                break
            newline = True
        index += 1
    return index


def _destination(text, index):
    """Parse a link destination at index; return (destination, next index) or None."""
    if text.startswith("<", index):
        end = text.find(">", index)
        if end < 0 or "\n" in text[index:end]:
            return None
        return text[index + 1:end], end + 1
    depth = 0
    start = index
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char.isspace():
            break
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                break
            depth -= 1
        index += 1
    if depth:
        return None
    return text[start:index], index


def _title(text, index):
    """Skip an optional "title", 'title' or (title) at index; return the next index or None if malformed."""
    if index >= len(text) or text[index] not in "\"'(":
        return index
    closing = ")" if text[index] == "(" else text[index]
    end = index + 1
    while end < len(text) and text[end] != closing:
        end += 2 if text[end] == "\\" else 1
    return end + 1 if end < len(text) else None


def _inline_tail(text, index):
    """Parse "(destination title)" starting at the "(" at index; return (destination, end) or None."""
    position = _skip_space(text, index + 1)
    if text.startswith(")", position):
        return "", position + 1
    parsed = _destination(text, position)
    if parsed is None:
        return None
    destination, position = parsed
    after = _skip_space(text, position)
    if after > position:
        after = _title(text, after)
        if after is None:
            return None
        after = _skip_space(text, after)
    elif not text.startswith(")", position):
        return None
    if not text.startswith(")", after):
        return None
    return destination, after + 1


def links(text, definitions):
    """Yield a Link for every inline link, image, reference link and HTML href/src in text.

    text must already have fenced code, comments, code spans and definition lines hidden.
    definitions maps normalize_label(label) to destination; a full or collapsed reference to an unknown label
    yields a Link with problem "undefined reference". A shortcut [label] with no definition is literal text.
    Every "[" is tried, so an image inside a link label and the link around it are both reported.
    A "](" that does not parse as a link yields problem "malformed link" instead of passing silently.
    """
    for start, char in enumerate(text):
        if char != "[" or escaped(text, start):
            continue
        close = _closing_bracket(text, start)
        if close is None:
            continue
        label = text[start + 1:close]
        image = start > 0 and text[start - 1] == "!" and not escaped(text, start - 1)
        origin = start - 1 if image else start
        if text.startswith("(", close + 1):
            parsed = _inline_tail(text, close + 1)
            if parsed is None:
                yield Link(origin, close + 2, label, None, "malformed link", image)
            else:
                yield Link(origin, parsed[1], label, parsed[0].strip(), None, image)
            continue
        if text.startswith("[", close + 1):
            second = _closing_bracket(text, close + 1)
            if second is not None:
                key = normalize_label(text[close + 2:second] or label)
                if key in definitions:
                    yield Link(origin, second + 1, label, definitions[key], None, image)
                else:
                    yield Link(origin, second + 1, label, None, "undefined reference", image)
                continue
        key = normalize_label(label)
        if key in definitions and "[" not in label:
            yield Link(origin, close + 1, label, definitions[key], None, image)
    for tag in HTML_TAG.finditer(text):
        for match in HTML_URL.finditer(tag[0]):
            target = next(group for group in match.groups() if group is not None)
            yield Link(tag.start(), tag.end(), "", target, None, False)


def outermost(found):
    """Keep links not nested inside an earlier link, in text order (an image inside a link label is dropped)."""
    result = []
    for link in sorted(found, key=lambda item: (item.start, -item.end)):
        if result and link.start < result[-1].end:
            continue
        result.append(link)
    return result


def plain_text(text, definitions=None):
    """Return the words a reader sees: link labels stay, images, destinations, code spans and URLs go."""
    text = hide_code_spans(text)
    parts = []
    position = 0
    for link in outermost(links(text, definitions or {})):
        if link.problem == "malformed link":
            continue
        parts.append(text[position:link.start])
        if not link.image and link.label:
            parts.append(plain_text(link.label, definitions))
        position = link.end
    parts.append(text[position:])
    text = "".join(parts)
    text = re.sub(r"<https?://[^>]*>|https?://\S+", "", text)
    text = HTML_TAG.sub(" ", text)
    return re.sub(r"[*_~\\]", "", text)


def words(text, definitions=None):
    """Count words in the visible text; a hyphenated compound or an apostrophe contraction counts once."""
    return len(re.findall(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)?(?:-[A-Za-z0-9]+)*", plain_text(text, definitions)))
