#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Hold the uppercase placeholders in shell commands to the table in docs/README.md.

docs/README.md says that uppercase names in commands stand for values of the reader's own setup, and lists each
one. This gate keeps that promise in both directions:
- every bare uppercase word in a shell code block (info string sh, bash, shell or console) is a listed placeholder,
  or one of the LITERALS below that commands take as they are;
- every listed placeholder still appears in the code of some other document.

Setup: python3 -m pip install --require-hashes -r tools/requirements.txt
Usage: python3 tools/check_doc_placeholders.py      (from any directory)

Exit status: 0 without findings, 1 when any finding is printed as "path:line: message"; the last line is a summary.

A bare word has at least three characters, starts with a capital and holds only capitals, digits and underscores.
Not bare: $NAME and ${NAME} (shell variables), NAME= (an assignment), {{NAME}} (a template field), and anything
inside quotes or after a # comment mark.
"""

import re
import sys

from doc_common import NOT_UTF8, PARSER_VERSION, ROOT, documents, inline_children, parse, read_markdown

TABLE = "docs/README.md"
SHELL = {"sh", "bash", "shell", "console"}
# Uppercase words commands take literally, not values of the reader's setup.
LITERALS = {
    "PB2", "MYIR",                                         # ./build.sh board names
    "TDM8", "S32_LE",                                      # the ALSA card and sample format
    "NAME", "SIZE", "MODEL", "TRAN",                       # lsblk columns
    "MCASP1_FET_EN", "MCASP1_BUF_BT_EN", "MCASP1_FET_SEL",  # the SK's GPIO line names
    "VERSION", "HEAD",                                     # the file, the git ref
}
BARE = re.compile(r"(?<![\w${.-])([A-Z][A-Z0-9_]{2,})(?![\w=}])")
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def placeholders(text):
    """The names in the first column of the table under the Placeholders heading."""
    section = text.split("## Placeholders", 1)[1].split("\n## ", 1)[0]
    return {name for row in re.findall(r"^\| (.+?) \|", section, re.M) for name in re.findall(r"`([^`]+)`", row)}


def shell_words(text):
    """Yield (line, word) for every bare uppercase word in the shell code blocks of text."""
    tokens, _ = parse(text)
    for token in tokens:
        if token.type != "fence" or token.info.split()[:1] not in [[s] for s in SHELL]:
            continue
        for offset, line in enumerate(token.content.splitlines()):
            code = QUOTED.sub(" ", line.split(" #", 1)[0] if not line.startswith("#") else "")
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


def main(root=ROOT):
    """Check every document under root; print the findings and a summary; return the exit status."""
    failures = 0
    table = read_markdown(root / TABLE)
    known = placeholders(table)
    used = set()
    paths = documents(root)
    for path in paths:
        text = read_markdown(path)
        if text is None:
            print(f"{path.relative_to(root)}:1: {NOT_UTF8}")
            failures += 1
            continue
        for line, word in shell_words(text):
            if word not in known | LITERALS:
                print(f"{path.relative_to(root)}:{line}: {word} is not in the placeholders table of {TABLE}")
                failures += 1
        if path != root / TABLE:
            code = code_text(text)
            used |= {name for name in known if name in code}
    for name in sorted(known - used):
        print(f"{TABLE}:1: placeholder {name} appears in no document's code")
        failures += 1
    print(f"documentation placeholders: {'FAIL' if failures else 'OK'} ({len(paths)} documents, {len(known)} "
          f"placeholders, {failures} findings; markdown-it-py {PARSER_VERSION})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
