#!/usr/bin/env python3
"""Mutation probe, re-aimed at the round 6 code, for the round 4 documentation gates of PR #32 (markdown-it-py token-stream code).

Usage: python3 -I mutate_r6.py TOOLS_DIR SCRATCH_DIR
  TOOLS_DIR: tools/ of the reviewed tree (read only; never edited).
  SCRATCH_DIR: a disposable directory; each mutant is a fresh copy of TOOLS_DIR under it.
  Run with an interpreter that has the pinned markdown-it-py installed (tools/requirements.txt).

Each mutant changes one stated behaviour (a docstring, why-comment or docs/testing/documentation.md bullet) by a
single exact-text edit, then runs test_doc_checks.py against the copy. KILLED means at least one test fails;
SURVIVED means the suite does not pin that behaviour. A mutant whose edit text is not found is reported as
NOT-APPLIED, so a stale mutant cannot pass silently.
Exit status: always 0; the per-mutant verdict lines are the receipt.
"""
import shutil
import subprocess
import sys
from pathlib import Path

tools, scratch = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()

# (name, file, exact old text, replacement, behaviour the mutant removes)
MUTANTS = [
    ("softbreak-lines", "doc_common.py", "            line += 1\n", "            line += 0\n",
     "inline_children counts soft and hard breaks for the line number"),
    ("html-inline-lines", "doc_common.py", 'line += child.content.count("\\n")', "pass",
     "a raw tag spanning lines advances the line number"),
    ("escape-kept", "doc_common.py",
     'parts.append(escape if escape is not None and child.info == "escape" else child.content)',
     "parts.append(child.content)", "an escaped bracket is not link-shaped text"),
    ("link-boundary", "check_doc_links.py", 'escape="\\0", boundary="\\0")', 'escape="\\0")',
     "text before and after a link cannot join into link-shaped text"),
    ("slug-connector", "check_doc_links.py", '\n            or unicodedata.category(c) == "Pc")', ")",
     "slug keeps connector punctuation such as '_'"),
    ("slug-marks", "check_doc_links.py", 'unicodedata.category(c)[0] in "LMN"',
     'unicodedata.category(c)[0] in "LN"', "slug keeps combining marks"),
    ("html-src", "check_doc_links.py", 'LINK_ATTRIBUTES = ("href", "src")', 'LINK_ATTRIBUTES = ("href",)',
     "src attributes in raw HTML are checked"),
    ("html-name", "check_doc_links.py", 'ANCHOR_ATTRIBUTES = ("id", "name")', 'ANCHOR_ATTRIBUTES = ("id",)',
     "name attributes in raw HTML are anchors"),
    ("startendtag", "doc_common.py", "    handle_startendtag = handle_starttag\n", "",
     "self-closing tags are read (alias removed: default HTMLParser behaviour)"),
    ("bare-url", "doc_common.py", 'URL.sub(" ", text)', "text", "bare URLs add no words"),
    ("definitions", "check_doc_links.py", "for definition in references.values():", "for definition in []:",
     "every reference definition is checked"),
    ("html-block-attrs", "doc_common.py", 'if token.type == "html_block":', "if False:",
     "attributes of HTML blocks are read"),
    ("html-inline-attrs", "doc_common.py", '                if child.type == "html_inline":',
     "                if False:", "attributes of inline HTML are read"),
    ("text-join", "doc_common.py", '.disable("text_join")', "", "escapes stay separate tokens"),
    ("table", "doc_common.py", '.enable("table")', "", "GitHub tables are not paragraphs"),
    ("raw-html", "doc_common.py", '{"html": True}', '{"html": False}', "raw HTML is parsed"),
    ("heading-code", "check_doc_links.py", "yield token.map[0] + 1, rendered_text(inline), None",
     "yield token.map[0] + 1, rendered_text(inline, keep_code=False), None", "heading code spans are in the slug"),
    ("link-shaped-code", "check_doc_links.py", "rendered_text(token, keep_code=False, escape=",
     "rendered_text(token, keep_code=True, escape=", "code spans are not link-shaped text"),
    ("link-shaped-reference", "check_doc_links.py", r're.compile(r"\[[^\0]*?\][(\[]")',
     r're.compile(r"\[[^\0]*?\]\(")', "bracketed text followed by '[' is link-shaped"),
    ("max-words", "check_doc_style.py", "if count > MAX_WORDS:", "if count > MAX_WORDS + 1:", "the 30-word limit"),
    ("contraction", "doc_common.py", r"""(?:['’]{LETTERS})?""", "", "a contraction counts once"),
    ("underscore-word", "doc_common.py", r'LETTERS = r"[^\W_]+"', r'LETTERS = r"\w+"',
     "an underscore ends a run of letters (R986-4-F1)"),
    ("link-sentinel-words", "doc_common.py", 'boundary=""):', 'boundary="\\0"):',
     "a link label joins the words around it when counting (R986-4-F2)"),
    ("combining-accent", "doc_common.py", r'LETTERS = r"[^\W_]+"', 'LETTERS = r"(?:[^\\W_][\u0300-\u036f]*)+"',
     "a combining accent ends a run of letters (R985-5-F1)"),
    ("single-contraction", "doc_common.py", r"""(?:['’]{LETTERS})?""", r"""(?:['’]{LETTERS})*""",
     "only a single contraction counts once (R985-5-S2)"),
    ("link-boundary-noop", "doc_common.py", "parts.append(boundary)", "pass",
     "the link check's boundary sentinel is written at link edges"),
]

for name, file, old, new, behaviour in MUTANTS:
    copy = scratch / f"mutant-{name}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(tools, copy, ignore=shutil.ignore_patterns("__pycache__"))
    source = (copy / file).read_text(encoding="utf-8")
    if source.count(old) != 1:
        print(f"NOT-APPLIED {name}: edit text found {source.count(old)} times in {file}")
        continue
    (copy / file).write_text(source.replace(old, new), encoding="utf-8")
    run = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(copy), "-p",
                          "test_doc_checks.py"], cwd=copy, capture_output=True, text=True)
    verdict = "KILLED" if run.returncode else "SURVIVED"
    print(f"{verdict:8} {name}: {behaviour} [{file}]")
    shutil.rmtree(copy)
