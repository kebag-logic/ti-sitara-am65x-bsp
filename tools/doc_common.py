# SPDX-License-Identifier: Apache-2.0
"""Markdown parsing shared by the documentation gates, built on the markdown-it-py CommonMark parser.

Requirement: kebag-logic/ti-sitara-am65x-bsp#32 asks for documentation under docs/ with working internal links
and paragraphs of at most 30 words, checked by scripts in tools/ that CI can run. This module parses each
document once with a real CommonMark parser, so both gates read exactly the structure a renderer shows.

Setup: python3 -m pip install --require-hashes -r tools/requirements.txt   (markdown-it-py, pinned)

Scope: root *.md files plus every *.md file under docs/ (documents()).

Contract: the gates measure what CommonMark renders, plus GitHub's table extension.
- A link is a rendered link or image (link_open href, image src), a reference definition, or an href/src
  attribute in raw HTML, read with Python's HTML parser.
- A paragraph is the inline text between paragraph_open and paragraph_close.
- Code blocks, code spans, HTML comments, headings and tables are what CommonMark makes of them, never guessed.
- Anything CommonMark does not render as a link or a paragraph is out of scope.
"""

from html.parser import HTMLParser
from pathlib import Path
import re

try:
    from markdown_it import MarkdownIt
    from markdown_it import __version__ as PARSER_VERSION
except ImportError:  # fail closed with the setup command, not a traceback
    raise SystemExit("markdown-it-py is missing: python3 -m pip install --require-hashes -r tools/requirements.txt")

ROOT = Path(__file__).resolve().parents[1]

# Finding for a document that cannot be decoded.
NOT_UTF8 = "not valid UTF-8"

# CommonMark with raw HTML, plus GitHub's table extension. text_join is off, so a backslash escape stays a separate
# token: "\[x\](y)" is then known to be escaped text, not a broken link (see rendered_text()).
PARSER = MarkdownIt("commonmark", {"html": True}).enable("table").disable("text_join")

# A word is a run of letters or digits in any script; an underscore or a combining accent ends a run. A hyphenated
# compound or a single contraction counts once. [^\W_] is \w without the underscore: letters and digits only.
LETTERS = r"[^\W_]+"
WORD = re.compile(rf"{LETTERS}(?:['’]{LETTERS})?(?:-{LETTERS})*")
# A bare URL, which is an address to follow rather than prose, so its parts are not words.
URL = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S*")


def documents(root=ROOT):
    """Return the Markdown files both gates cover: root *.md files and every *.md file under docs/."""
    return sorted(set(root.glob("*.md")) | set((root / "docs").rglob("*.md")))


def read_markdown(path):
    """Return the text of path, or None when it is not valid UTF-8; each gate reports None as a finding."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None


def parse(text):
    """Return (tokens, references) for text.

    tokens is markdown-it-py's block token stream; each "inline" token holds its children. references maps each
    normalised reference label to {"href", "title", "map"}, the definitions CommonMark found (the first of any
    repeated label), with map the definition's [first line, end line) counted from 0.
    """
    env = {}
    tokens = PARSER.parse(text, env)
    return tokens, env.get("references", {})


def inline_children(inline):
    """Yield (line number, child) for each child of an inline token.

    The line counts soft and hard breaks and newlines inside raw tags; a code span or link destination wrapped over
    lines has no break, so a later child may report an earlier line of the same paragraph.
    """
    line = inline.map[0] + 1 if inline.map else 1
    for child in inline.children or []:
        yield line, child
        if child.type in ("softbreak", "hardbreak"):
            line += 1
        elif child.type == "html_inline":
            line += child.content.count("\n")  # a raw tag may span lines without a break token


def rendered_text(inline, keep_code=True, escape=None, boundary=""):
    """Return the text an inline token renders, without markup, images or raw HTML tags.

    Breaks become spaces. keep_code=False leaves code spans out. A backslash escape renders its character unless
    escape is given, which replaces it, so the caller can keep an escaped bracket from looking like link syntax.
    boundary is written at each link start and end. The default "" keeps a link label joined to the text around
    it, as rendered, so "well-[known](x)" stays one word; the link check passes a sentinel instead.
    """
    parts = []
    for _, child in inline_children(inline):
        if child.type == "text":
            parts.append(child.content)
        elif child.type == "text_special":
            parts.append(escape if escape is not None and child.info == "escape" else child.content)
        elif child.type == "code_inline" and keep_code:
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type in ("link_open", "link_close"):
            parts.append(boundary)
    return "".join(parts)


def words(text):
    """Count the words in text, bare URLs left out (see WORD and URL)."""
    return len(WORD.findall(URL.sub(" ", text)))


class _HtmlAttributes(HTMLParser):
    """Collect (line offset, attribute, value) for every attribute of every tag in a raw HTML fragment."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = []

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0] - 1
        self.found.extend((line, name.lower(), value or "") for name, value in attrs)


def html_attributes(html):
    """Return (line offset, name, value) for each tag attribute in raw HTML; comments and text yield nothing."""
    parser = _HtmlAttributes()
    parser.feed(html)
    parser.close()
    return parser.found


def html_sites(tokens):
    """Yield (line number, attribute, value) for each attribute of raw HTML, in blocks and inline."""
    for token in tokens:
        if token.type == "html_block":
            for offset, name, value in html_attributes(token.content):
                yield token.map[0] + 1 + offset, name, value
        elif token.type == "inline":
            for line, child in inline_children(token):
                if child.type == "html_inline":
                    for offset, name, value in html_attributes(child.content):
                        yield line + offset, name, value
