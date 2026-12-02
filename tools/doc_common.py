# SPDX-License-Identifier: Apache-2.0
"""Dependency-free Markdown scanning shared by the documentation gates.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 asks for documentation under docs/ with working internal links
and paragraphs of at most 30 words, checked by scripts in tools/ that CI can run. This module holds the Markdown
parsing both gates need, so the link gate and the style gate read the same constructs the same way.

Scope: root *.md files plus every *.md file under docs/ (documents()).

Recognised constructs (a CommonMark/GitHub subset):
- fenced code blocks (``` or ~~~), inline code spans and HTML comments are hidden from both gates. A fence closes
  only on a bare run of its character; a backtick fence with a backtick in its info string is inline code. Code
  spans and inline comments never cross a blank line or a block start (heading, table row, list item, quote), and
  are found left to right, so "<!--" inside code is code. Unmatched backticks or "<!--" stay visible text;
- inline links and images, with nested brackets in the label, one level of balanced parentheses in the destination,
  <angle> destinations, and titles in "double", 'single' or (parenthesised) form;
- full [text][label], collapsed [label][] and shortcut [label] references, with labels compared after case folding
  and whitespace collapsing;
- reference definitions [label]: destination, with an optional title;
- backslash-escaped brackets, which are literal text, not links.

Known limits, each of which can only add findings, never hide a link:
- indented code blocks (four leading spaces) are read as prose, so a link-like example there is checked and
  reported; write examples in fenced blocks instead;
- raw HTML blocks are read as prose, and text after "-->" on a comment's closing line stays visible;
- a block start that CommonMark would read as paragraph text (such as "2." inside a paragraph) still ends a code
  span, so the code text stays visible.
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
# Any HTML start or end tag; markup is not prose, so it adds no words.
HTML_MARKUP = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*\b[^<>]*>")

# A fence opener: three or more backticks or tildes, then an optional info string.
FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
# A fence closer holds nothing but the fence run; a run followed by an info string does not close.
FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})[ \t]*$")
# An HTML comment that starts a line begins a block, which may span blank lines until "-->".
COMMENT_BLOCK = re.compile(r"^ {0,3}<!--")
# Lines that start a new block and so end the paragraph before them: ATX heading, table row, list item, quote.
BLOCK_START = re.compile(r"^\s*(?:#{1,6}(?:\s|$)|\||(?:[-+*]|\d{1,9}[.)])(?:\s|$)|>)")
# Blocks that are exactly one line long: ATX headings and table rows.
SINGLE_LINE_BLOCK = re.compile(r"^\s*(?:#{1,6}(?:\s|$)|\|)")

# Link.problem values.
UNDEFINED = "undefined reference"
MALFORMED = "malformed link"


class Link(NamedTuple):
    """One link found in visible Markdown text.

    start, end: offsets of the whole construct in the scanned text.
    label: the bracketed label text (empty for HTML links).
    destination: the link target, or None when problem is set.
    problem: None for a usable link, else why no destination exists (UNDEFINED or MALFORMED).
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


def read_markdown(path):
    """Return the text of path, or None when it is not valid UTF-8; each gate reports None as a finding."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None


def block_lines(text):
    """Return the lines of text with fenced code and HTML comment blocks blanked; other lines come back unchanged.

    Block structure (list markers, quotes, headings, blank lines) is read from these lines, before inline code
    and comments are hidden, as CommonMark parses blocks before inlines. visible_lines() keeps the same lengths.

    A fence opens on three or more backticks or tildes. A backtick fence whose info string holds a backtick is
    inline code, not a fence (CommonMark 4.5). A fence closes only on a line holding nothing but a run of the
    same character at least as long. A line starting with "<!--" opens a comment block that ends at "-->";
    unclosed, it hides the rest of the file, as a renderer does.
    """
    shown = []
    fence = None
    comment = False
    for line in text.splitlines():
        if fence:
            closing = FENCE_CLOSE.match(line)
            if closing and closing[1][0] == fence[0] and len(closing[1]) >= len(fence):
                fence = None
            shown.append("")
            continue
        if comment or COMMENT_BLOCK.match(line):
            # Search for "-->" from the line start inside a comment, else after the opening "<!--".
            close = line.find("-->", 0 if comment else line.index("<!--") + 4)
            comment = close < 0
            # Text after "-->" on the closing line stays visible; that can only add findings.
            shown.append("" if comment else " " * (close + 3) + line[close + 3:])
            continue
        opening = FENCE_OPEN.match(line)
        if opening and not (opening[1][0] == "`" and "`" in opening[2]):
            fence = opening[1]
            shown.append("")
            continue
        shown.append(line)
    return shown


def _segments(lines):
    """Yield (first index, last index + 1) for each run of lines that one code span or inline comment may cross.

    A run ends at a blank line and before any line that starts a new block (heading, table row, list item, quote);
    a heading or table row is a run of its own. Cutting a run too early only leaves more text visible to the gates.
    """
    start = None
    for index, line in enumerate(lines):
        if not line.strip() or BLOCK_START.match(line):
            if start is not None:
                yield start, index
            start = None
        if not line.strip():
            continue
        if start is None:
            start = index
        if SINGLE_LINE_BLOCK.match(line):
            yield start, index + 1
            start = None
    if start is not None:
        yield start, len(lines)


def _hide_inline(segment, keep_code):
    """Blank inline HTML comments, and code spans unless keep_code, in one segment; newlines and lengths stay.

    Scanning left to right gives code spans and comments CommonMark's precedence: "<!--" inside a code span is
    code, and a backtick inside a comment is comment. A backtick run with no closing run of the same length in the
    segment is literal text, as is "<!--" with no "-->" in the segment.
    """
    shown = list(segment)

    def blank(start, end):
        for index in range(start, end):
            if shown[index] != "\n":
                shown[index] = " "

    index = 0
    while index < len(segment):
        if segment[index] == "\\":
            index += 2
            continue
        if segment[index] == "`":
            run = len(re.match(r"`+", segment[index:])[0])
            closing = next((match for match in re.finditer(r"`+", segment[index + run:]) if len(match[0]) == run), None)
            if closing is None:
                index += run
                continue
            end = index + run + closing.end()
            if not keep_code:
                blank(index, end)
            index = end
            continue
        if segment.startswith("<!--", index):
            close = segment.find("-->", index + 4)
            if close < 0:
                index += 4
                continue
            blank(index, close + 3)
            index = close + 3
            continue
        index += 1
    return "".join(shown)


def visible_lines(text, keep_code=False):
    """Yield (line number, text) for every line, with what a reader does not see as prose blanked.

    Fenced code and HTML comments always come back blank; inline code spans too, unless keep_code (heading anchors
    keep their code text). Hidden text becomes spaces, so each line keeps the length of its block_lines() line,
    and blank placeholders keep line numbers stable, so findings point at the source line.
    """
    lines = block_lines(text)
    for start, end in _segments(lines):
        lines[start:end] = _hide_inline("\n".join(lines[start:end]), keep_code).split("\n")
    yield from enumerate(lines, 1)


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

    text must come from visible_lines(), with definition lines blanked.
    definitions maps normalize_label(label) to destination; a full or collapsed reference to an unknown label
    yields a Link with problem UNDEFINED. A shortcut [label] with no definition is literal text.
    Every "[" is tried, so an image inside a link label and the link around it are both reported.
    A bracketed label followed by "(" that does not parse as a link yields problem MALFORMED instead of passing
    silently.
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
                yield Link(origin, close + 2, label, None, MALFORMED, image)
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
                    yield Link(origin, second + 1, label, None, UNDEFINED, image)
                continue
        key = normalize_label(label)
        # A link label cannot hold unescaped brackets (CommonMark 4.7), so "[a [b] c]" is no shortcut reference;
        # its inner "[b]" is tried on its own.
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
    """Return the words a reader sees: link labels stay; images, destinations, URLs and HTML tags go.

    text must come from visible_lines(), so code spans and comments are already blank.
    """
    parts = []
    position = 0
    for link in outermost(links(text, definitions or {})):
        if link.problem == MALFORMED:
            # A malformed link renders as its raw text, so its words stay in the count.
            continue
        parts.append(text[position:link.start])
        if not link.image and link.label:
            parts.append(plain_text(link.label, definitions))
        position = link.end
    parts.append(text[position:])
    text = "".join(parts)
    text = re.sub(r"<https?://[^>]*>|https?://\S+", "", text)
    text = HTML_MARKUP.sub(" ", text)
    return re.sub(r"[*_~\\]", "", text)


def words(text, definitions=None):
    """Count words in the visible text; a hyphenated compound or an apostrophe contraction counts once."""
    return len(re.findall(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)?(?:-[A-Za-z0-9]+)*", plain_text(text, definitions)))
