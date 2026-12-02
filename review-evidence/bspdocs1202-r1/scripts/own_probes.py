"""Extra fault probes for the round 3 scanner. Usage: python3 -B own_probes.py REPO"""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "tools"))
import check_doc_links as L, check_doc_style as S
W = lambda n: " ".join(["word"] * n)
def lf(text):
    with tempfile.TemporaryDirectory() as t:
        r = Path(t); (r / "docs").mkdir(); (r / "docs/guide.md").write_text("# Guide\n")
        s = r / "docs/index.md"; s.write_text(text); return L.check(s, r)
link_cases = [  # (name, text, expect findings?)
 ("unclosed inline comment is literal", "Text <!-- here.\n\n[x](absent.md)\n", True),
 ("block comment across blank lines hides", "<!--\n\n[x](absent.md)\n\n-->\n", False),
 ("text after --> visible", "<!-- a --> [x](absent.md)\n", True),
 ("longer closing fence closes", "```\ncode\n`````\n[x](absent.md)\n", True),
 ("tilde inside backtick fence does not close", "```\n~~~\n[x](absent.md)\n```\n", False),
 ("code span across lines in a paragraph hidden", "Use `a\n[x](absent.md) b` now.\n", False),
 ("code span cannot cross a list item", "Use `a\n- [x](absent.md) b` now.\n", True),
 ("code span cannot cross a heading", "Use `a\n# H [x](absent.md) `\n", True),
 ("escaped backtick leaves the link visible", "A \\` b [x](absent.md) ` c\n", True),
 ("double backtick span with single inside", "``a ` [x](absent.md) b``\n", False),
 ("link after span on same line", "`code` [x](absent.md)\n", True),
 ("heading with code keeps anchor", "## Build `Image`\n\n[x](#build-image)\n", False),
 ("list continuation then --- is no heading", "- item\ncontinued\n---\n\n[x](#continued)\n", True),
 ("one-line setext still anchors", "Title\n---\n\n[x](#title)\n", False),
 ("thematic *** not a heading", "Text\n***\n\n[x](#text)\n", True),
 ("not utf-8 handled by gate", None, True),
]
for name, text, expect in link_cases:
    if text is None:
        with tempfile.TemporaryDirectory() as t:
            r = Path(t); (r / "docs").mkdir(); s = r / "docs/index.md"; s.write_bytes(b"\xff\xfe bad\n")
            got = L.check(s, r)
    else:
        got = lf(text)
    flag = "OK " if bool(got) == expect else "BAD"
    print(f"{flag} link  {name}: {got}")
style_cases = [  # (name, text, expected max words)
 ("paired span 30", "<span>" + W(30) + "</span>", 30),
 ("paired span 31", "<span>" + W(31) + "</span>", 31),
 ("nested tags 30", "<b><i>" + W(30) + "</i></b>", 30),
 ("nested tags 31", "<b><i>" + W(15) + "</i> " + W(16) + "</b>", 31),
 ("code-only line continues paragraph", W(20) + "\n`code`\n" + W(11), 31),
 ("plus after code span is not a list", W(20) + "\n`a` + " + W(11), 31),
 ("bullet interrupts paragraph", W(20) + "\n- " + W(11), 20),
 ("1. interrupts paragraph", W(20) + "\n1. " + W(11), 20),
 ("2. inside a list starts an item", "1. " + W(20) + "\n2. " + W(11), 20),
 ("definition after blank still excluded", W(5) + "\n\n[a]: https://example.org\n", 5),
 ("list closed by unindented para after blank, then 2.", "- a\n\n" + W(20) + "\n2. " + W(11), 32),
]
for name, text, expected in style_cases:
    counts = [S.words(b) for _, b in S.blocks(text)]
    got = max(counts, default=0)
    print(f"{'OK ' if got == expected else 'BAD'} style {name}: blocks={counts} expected max={expected}")
