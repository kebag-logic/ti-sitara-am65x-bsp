# SPDX-License-Identifier: Apache-2.0
"""Regression tests for the documentation gates required by kebag-logic/ti-sitara-am65x-bsp#32.

Usage: python3 -m unittest discover -s tools -p 'test_doc_checks.py'   (from the repository root)

Each test writes small Markdown fixtures into a temporary repository root and checks the findings, boundaries and
exit status of tools/check_doc_links.py and tools/check_doc_style.py.
"""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest

import check_doc_links
import check_doc_style
from check_doc_links import anchors, check
from check_doc_style import analyze
from doc_common import documents

THIRTY = " ".join(["word"] * 30)


class StyleChecks(unittest.TestCase):
    """Word counts and paragraph boundaries of tools/check_doc_style.py."""

    def test_limit_and_wrapped_lists(self):
        self.assertEqual(analyze(THIRTY), [])
        self.assertEqual(analyze(THIRTY + " extra")[0][1], 31)
        self.assertEqual(analyze("- " + THIRTY + "\n  continuation")[0][1], 31)
        self.assertEqual(analyze("- " + THIRTY + "\n\n  Next paragraph."), [])

    def test_quotes_are_prose(self):
        self.assertEqual(analyze("> " + "word " * 20 + "\n> " + "word " * 11)[0][1], 31)
        # A line holding only ">" separates two quote paragraphs.
        self.assertEqual(analyze("> " + "word " * 20 + "\n>\n> " + "word " * 11), [])

    def test_code_comments_and_tables(self):
        long_line = "word " * 40
        text = f"# {long_line}\n\n| {long_line} |\n\n<!-- {long_line} -->\n\n````sh\n```\n{long_line}\n````\n"
        self.assertEqual(analyze(text), [])
        self.assertEqual(analyze(f"Short `{long_line}` code."), [])

    def test_visible_link_labels_count(self):
        self.assertTrue(analyze("[" + "word " * 31 + "](target.md)"))
        self.assertEqual(analyze("[Short label](a/very/long/target.md)"), [])

    def test_prose_after_a_leading_image_counts(self):
        image = "![Diagram](asset%20(copy).png) "
        self.assertEqual(analyze(image + THIRTY), [])
        self.assertEqual(analyze(image + THIRTY + " extra")[0][1], 31)
        self.assertEqual(analyze(image + "\n" + THIRTY + " extra")[0][1], 31)

    def test_definition_like_prose_counts(self):
        # Not a definition (text follows the destination), so "a", "b" and the 31 words count: 33.
        self.assertEqual(analyze("[a]: b " + "word " * 31)[0][1], 33)
        self.assertEqual(analyze('[a]: https://example.org/x "Title"'), [])

    def test_definition_line_inside_a_paragraph_is_prose(self):
        # A definition cannot interrupt a paragraph: 20 words, "a", "b", then 9 words make one 31-word paragraph.
        self.assertEqual(analyze("word " * 20 + "\n[a]: b\n" + "word " * 9)[0][1], 31)

    def test_only_bullets_and_1_interrupt_a_paragraph(self):
        # "2026." continues the paragraph: 20 words, "2026", then 10 words make 31.
        self.assertEqual(analyze("word " * 20 + "\n2026. " + "word " * 10)[0][1], 31)
        self.assertEqual(analyze("word " * 20 + "\n1. " + "word " * 11), [])
        self.assertEqual(analyze("word " * 20 + "\n- " + "word " * 11), [])
        # Inside a list, any ordered marker starts a sibling item.
        self.assertEqual(analyze("1. " + "word " * 20 + "\n2. " + "word " * 11), [])

    def test_structure_is_read_before_code_is_hidden(self):
        # A line holding only code continues the paragraph, and "+" after a code span is no list marker.
        self.assertEqual(analyze("word " * 20 + "\n`code`\n" + "word " * 11)[0][1], 31)
        self.assertEqual(analyze("word " * 20 + "\n`a` + " + "word " * 11)[0][1], 31)

    def test_html_tags_add_no_words(self):
        for opening, closing in (("<span>", "</span>"), ("<b><i>", "</i></b>")):
            with self.subTest(tags=opening):
                self.assertEqual(analyze(opening + THIRTY + closing), [])
                self.assertEqual(analyze(opening + THIRTY + " extra" + closing)[0][1], 31)

    def test_setext_heading_text_is_not_counted(self):
        self.assertEqual(analyze("word " * 31 + "\n=====\n"), [])
        self.assertEqual(analyze("word " * 31 + "\n-----\n"), [])


class LinkChecks(unittest.TestCase):
    """Findings of tools/check_doc_links.py for one document, docs/index.md, in a temporary repository."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "docs").mkdir()
        self.source = self.root / "docs" / "index.md"
        (self.root / "docs" / "guide.md").write_text("# Guide\n\n## Build `Image`\n\n## Repeat\n\n## Repeat\n")
        (self.root / "asset (copy).png").write_bytes(b"fixture")

    def findings(self, text):
        self.source.write_text(text)
        return check(self.source, self.root)

    def test_relative_root_encoded_and_fragment_links(self):
        self.assertEqual(self.findings(
            "# Index\n[Guide](guide.md#build-image)\n"
            "[Root](/docs/guide.md#repeat-1)\n[Self](#index)\n"
            "![Asset](../asset%20(copy).png)\n"
            "[Wrapped](\n guide.md \"Title\")\n"
        ), [])

    def test_missing_paths_anchors_and_escaping(self):
        result = self.findings("[Missing](absent.md)\n[Anchor](guide.md#absent)\n[Escape](../../outside.md)")
        self.assertEqual([line for line, _ in result], [1, 2, 3])
        self.assertIn("missing target", result[0][1])
        self.assertIn("missing heading", result[1][1])
        self.assertIn("leaves repository", result[2][1])

    def test_every_title_form_is_checked(self):
        # Each form yields exactly one finding: the missing target behind the title.
        for text in ('[x](absent.md "T")', "[x](absent.md 'T')", "[x](absent.md (T))", "[x](<absent file.md>)"):
            with self.subTest(text=text):
                self.assertEqual(len(self.findings(text)), 1)
        self.assertEqual(self.findings("[x](guide.md 'T') [y](guide.md (T))"), [])

    def test_nested_labels_and_images(self):
        # One finding each: the outer link's missing target; then the inner image's missing target.
        self.assertEqual(len(self.findings("[a [b] c](absent.md)")), 1)
        result = self.findings("[![b](../asset%20(copy).png)](absent.md)")
        self.assertEqual([reason for _, reason in result], ["missing target: absent.md"])
        self.assertEqual(len(self.findings("[![b](absent.png)](guide.md)")), 1)

    def test_malformed_link_is_reported(self):
        self.assertEqual(self.findings("[x](absent.md 'unterminated)"), [(1, "malformed link")])

    def test_escaped_brackets_are_text(self):
        self.assertEqual(self.findings(r"\[x\](absent.md)"), [])

    def test_references_and_html(self):
        self.assertEqual(self.findings(
            "[Guide][ref]\n[ref][]\n[ref]\n[ref]: guide.md#guide\n"
            '<img src="../asset%20(copy).png">\n'
        ), [])
        self.assertEqual(self.findings("[Guide][undefined]"), [(1, "undefined reference")])
        # An unused definition is still checked: one missing-target finding.
        self.assertEqual(len(self.findings("[unused]: absent.md")), 1)
        self.assertEqual(self.findings("[Guide][two  Words]\n\n[two words]: guide.md"), [])

    def test_html_attribute_forms(self):
        # Each attribute form yields one finding: a missing target, or for the last a missing heading.
        for text in ('<a href="absent.md">x</a>', "<a href='absent.md'>x</a>", "<a href=absent.md>x</a>",
                     '<a href="guide.md#nope">x</a>'):
            with self.subTest(text=text):
                self.assertEqual(len(self.findings(text)), 1)

    def test_ignore_external_urls_code_and_comments(self):
        self.assertEqual(self.findings(
            "[Web](https://example.org/absent)\n"
            "`[Example](absent.md)`\n<!-- [Comment](absent.md) -->\n"
            "~~~text\n[Code](absent.md)\n~~~\n"
        ), [])

    def test_fence_closes_only_on_a_bare_run(self):
        # "```sh" inside a fence is content, so the fence closes on the bare run after it.
        self.assertEqual(self.findings("```\ncode\n```sh\n```\n\n[x](absent.md)\n"), [(6, "missing target: absent.md")])
        # A backtick in the info string makes "```a```" inline code, not a fence opener.
        self.assertEqual(self.findings("```a``` text\n\n[x](absent.md)\n"), [(3, "missing target: absent.md")])

    def test_code_spans_and_comments_do_not_leak(self):
        # "<!--" inside a code span is code, not the start of a comment.
        self.assertEqual(len(self.findings("Use `<!--` here.\n\n[x](absent.md)\n\nEnd `-->` here.\n")), 1)
        # A code span never crosses a blank line, so stray backticks in two paragraphs hide nothing.
        self.assertEqual(len(self.findings("A lone ` here.\n\n[x](absent.md)\n\nAnother ` there.\n")), 1)
        # An inline "<!--" without "-->" in its paragraph is literal text.
        self.assertEqual(len(self.findings("Text <!-- here.\n\n[x](absent.md)\n")), 1)
        # A comment block that starts a line may span blank lines.
        self.assertEqual(self.findings("<!--\n\n[x](absent.md)\n\n-->\n"), [])

    def test_unreadable_documents_are_findings(self):
        self.source.write_bytes(b"\xff\xfe\n")
        self.assertEqual(check(self.source, self.root), [(1, "not valid UTF-8")])

    def test_indented_code_is_read_as_prose(self):
        # Documented limit: indented code blocks are not recognised, so the example fails closed.
        self.assertEqual(len(self.findings("Text.\n\n    [x](absent.md)\n")), 1)

    def test_anchors_and_explicit_ids(self):
        self.assertEqual(anchors('# One\n## One\n## One\n<a id="custom"></a>'),
                         {"one", "one-1", "one-2", "custom"})

    def test_setext_and_trailing_space_headings(self):
        self.assertEqual(anchors("Title\n=====\n\nSub title\n---\n\n## Spaced  \n"),
                         {"title", "sub-title", "spaced"})
        self.assertEqual(anchors("- item\n---\n"), set())
        self.assertEqual(anchors("- item\ncontinued\n---\n"), set())

    def test_multiline_setext_heading_is_reported(self):
        # No anchor is guessed for a heading over several lines; the heading itself is a finding.
        result = self.findings("[x](#heading)\n\nLong\nheading\n-------\n")
        self.assertEqual([line for line, _ in result], [1, 5])
        self.assertIn("missing heading", result[0][1])
        self.assertIn("setext heading spans several lines", result[1][1])


class CommandLine(unittest.TestCase):
    """Document scope, printed findings and exit status of both gates' main() on a temporary repository."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "docs" / "nested").mkdir(parents=True)
        (self.root / "other").mkdir()
        (self.root / "README.md").write_text("# Root\n\n[Guide](docs/nested/guide.md)\n")
        (self.root / "docs" / "nested" / "guide.md").write_text("# Guide\n")
        (self.root / "other" / "notes.md").write_text("[x](absent.md) " + "word " * 40 + "\n")

    def run_main(self, module):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = module.main(self.root)
        return status, output.getvalue()

    def test_documents_scope(self):
        found = [path.relative_to(self.root).as_posix() for path in documents(self.root)]
        self.assertEqual(found, ["README.md", "docs/nested/guide.md"])

    def test_exit_status(self):
        for module in (check_doc_links, check_doc_style):
            with self.subTest(module=module.__name__):
                self.assertEqual(self.run_main(module)[0], 0)
        (self.root / "docs" / "bad.md").write_text("[x](absent.md)\n\n" + "word " * 31 + "\n")
        for module, finding in ((check_doc_links, "docs/bad.md:1: missing target"),
                                (check_doc_style, "docs/bad.md:3: 31 words")):
            with self.subTest(module=module.__name__):
                status, output = self.run_main(module)
                self.assertEqual(status, 1)
                self.assertIn(finding, output)


if __name__ == "__main__":
    unittest.main()
