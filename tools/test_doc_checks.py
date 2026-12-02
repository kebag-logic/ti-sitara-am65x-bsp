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
        self.assertEqual(analyze("[a]: b " + "word " * 31)[0][1], 33)
        self.assertEqual(analyze('[a]: https://example.org/x "Title"'), [])

    def test_setext_heading_text_is_not_counted(self):
        self.assertEqual(analyze("word " * 31 + "\n=====\n"), [])
        self.assertEqual(analyze("word " * 31 + "\n-----\n"), [])


class LinkChecks(unittest.TestCase):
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
        for text in ('[x](absent.md "T")', "[x](absent.md 'T')", "[x](absent.md (T))", "[x](<absent file.md>)"):
            with self.subTest(text=text):
                self.assertEqual(len(self.findings(text)), 1)
        self.assertEqual(self.findings("[x](guide.md 'T') [y](guide.md (T))"), [])

    def test_nested_labels_and_images(self):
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
        self.assertEqual(len(self.findings("[unused]: absent.md")), 1)
        self.assertEqual(self.findings("[Guide][two  Words]\n\n[two words]: guide.md"), [])

    def test_html_attribute_forms(self):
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


class CommandLine(unittest.TestCase):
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
