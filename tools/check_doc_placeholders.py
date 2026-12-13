#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the uppercase placeholders in shell commands against the table in docs/README.md.

docs/README.md says that uppercase names in commands stand for values of the reader's own setup, and lists each
one. This gate keeps that promise in both directions:
- every bare uppercase word in a shell code block (info string sh, bash or shell) is a listed placeholder, a part
  of one (USER1 in USER1@HOST1), or one of the LITERALS below that commands take as they are;
- every listed placeholder appears, as a whole word, in the code of some other document.

Setup: python3 -m pip install --require-hashes -r tools/requirements.txt
Usage: python3 tools/check_doc_placeholders.py      (from any directory)

Exit status: 0 without findings, 1 when any finding is printed as "path:line: message"; the last line is a summary.

A bare word has at least three characters, starts with a capital and holds only capitals, digits and underscores.
The block is read as the shell reads it: quotes may span lines, and # starts a comment only at the start of a word.
Not checked: quoted text (literal strings, such as grep patterns), comments, here-document bodies, URLs, $NAME and
${NAME} (shell variables), NAME= (an assignment), {{NAME}} (a template field), a word inside a path (/NAME), code
spans and blocks of any other language.
"""

import re
import sys

from doc_common import NOT_UTF8, PARSER_VERSION, ROOT, documents, inline_children, parse, read_markdown

TABLE = "docs/README.md"
TABLE_HEADING = "## Placeholders"
SHELL = {"sh", "bash", "shell"}
# Uppercase words commands take literally, not values of the reader's setup.
LITERALS = {
    "PB2", "MYIR",                                         # ./build.sh board names
    "TDM8", "S32_LE",                                      # the ALSA card and sample format
    "NAME", "SIZE", "MODEL", "TRAN",                       # lsblk columns
    "MCASP1_FET_EN", "MCASP1_BUF_BT_EN", "MCASP1_FET_SEL",  # the SK's GPIO line names
    "VERSION", "HEAD",                                     # the file, the git ref
}
BARE = re.compile(r"(?<![\w${./-])([A-Z][A-Z0-9_]{2,})(?![\w=}])")
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
URL = re.compile(r"\w+://\S*")


def placeholders(text):
    """The names in the first column of the table under the Placeholders heading; None without that heading."""
    if TABLE_HEADING not in text:
        return None
    section = text.split(TABLE_HEADING, 1)[1].split("\n## ", 1)[0]
    return {name for row in re.findall(r"^\| (.+?) \|", section, re.M) for name in re.findall(r"`([^`]+)`", row)}


def unquoted(line, quote):
    """line with quoted and escaped characters blanked and any comment cut, and the quote still open at its end.
    Every character the result keeps sits in its own column of line."""
    kept, escaped = [], False
    for i, ch in enumerate(line):
        if escaped or (ch == "\\" and quote != "'"):
            escaped = not escaped
            kept.append(" ")
        elif quote:
            quote = None if ch == quote else quote
            kept.append(" ")
        elif ch in "'\"":
            quote = ch
            kept.append(" ")
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            break
        else:
            kept.append(ch)
    return "".join(kept), quote


def command_lines(content):
    """Yield (offset, code) for each line of a shell block, as unquoted() keeps it; here-document bodies skipped."""
    quote = heredoc = None
    for offset, line in enumerate(content.splitlines()):
        if heredoc:
            heredoc = None if line.strip() == heredoc else heredoc
            continue
        code, quote = unquoted(line, quote)
        openers = [] if quote else [m for m in HEREDOC.finditer(line) if code.startswith("<<", m.start())]
        heredoc = openers[0].group(2) if openers else None
        yield offset, URL.sub(" ", code)


def shell_words(text):
    """Yield (line, word) for every bare uppercase word in the shell code blocks of text."""
    tokens, _ = parse(text)
    for token in tokens:
        if token.type == "fence" and (token.info.split() or [""])[0] in SHELL:
            for offset, code in command_lines(token.content):
                for word in BARE.findall(code):
                    yield token.map[0] + 2 + offset, word


def code_text(text):
    """All code of text: code blocks and code spans, joined."""
    tokens, _ = parse(text)
    parts = []
    for token in tokens:
        if token.type in ("fence", "code_block"):
            parts.append(token.content)
        elif token.type == "inline":
            parts.extend(child.content for _, child in inline_children(token) if child.type == "code_inline")
    return "\n".join(parts)


def used_in(name, code):
    """True when name appears in code as a whole word, not inside a longer one."""
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", code) is not None


def main(root=ROOT):
    """Check every document under root; print the findings and a summary; return the exit status."""
    known = placeholders(read_markdown(root / TABLE) or "")
    if known is None:
        print(f"{TABLE}:1: no '{TABLE_HEADING}' heading")
        print("documentation placeholders: FAIL (no table)")
        return 1
    allowed = known | LITERALS | {word for name in known for word in BARE.findall(name)}
    failures, used = 0, set()
    paths = documents(root)
    for path in paths:
        text = read_markdown(path)
        if text is None:
            print(f"{path.relative_to(root)}:1: {NOT_UTF8}")
            failures += 1
            continue
        for line, word in shell_words(text):
            if word not in allowed:
                print(f"{path.relative_to(root)}:{line}: {word} is not in the placeholders table of {TABLE}")
                failures += 1
        if path != root / TABLE:
            code = code_text(text)
            used |= {name for name in known if used_in(name, code)}
    for name in sorted(known - used):
        print(f"{TABLE}:1: placeholder {name} appears in no document's code")
        failures += 1
    print(f"documentation placeholders: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {len(known)} "
          f"placeholders, {failures} findings; markdown-it-py {PARSER_VERSION})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
