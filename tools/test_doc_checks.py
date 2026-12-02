#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise failures and boundary cases for the offline documentation gates."""

from pathlib import Path
import tempfile
import unittest

from check_doc_links import anchors, check
from check_doc_style import analyze


class StyleChecks(unittest.TestCase):
    def test_limit_and_wrapped_lists(self):
        thirty = " ".join(["word"] * 30)
        self.assertEqual(analyze(thirty), [])
        self.assertEqual(analyze(thirty + " extra")[0][1], 31)
        self.assertEqual(analyze("- " + thirty + "\n  continuation")[0][1], 31)
        self.assertEqual(analyze("- " + thirty + "\n\n  Next paragraph."), [])

    def test_quotes_are_prose(self):
        self.assertEqual(analyze("> " + "word " * 20 + "\n> " + "word " * 11)[0][1], 31)

    def test_code_comments_and_tables(self):
        long_line = "word " * 40
        text = f"# {long_line}\n\n| {long_line} |\n\n<!-- {long_line} -->\n\n````sh\n```\n{long_line}\n````\n"
        self.assertEqual(analyze(text), [])
        self.assertEqual(analyze(f"Short `{long_line}` code."), [])

    def test_visible_link_labels_count(self):
        self.assertTrue(analyze("[" + "word " * 31 + "](target.md)"))
        self.assertEqual(analyze("[Short label](a/very/long/target.md)"), [])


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

    def test_references_and_html(self):
        self.assertEqual(self.findings(
            "[Guide][ref]\n[ref][]\n[ref]\n[ref]: guide.md#guide\n"
            '<img src="../asset%20(copy).png">\n'
        ), [])
        self.assertEqual(len(self.findings("[Guide][undefined]")), 1)
        self.assertEqual(len(self.findings("[unused]: absent.md")), 1)

    def test_ignore_external_urls_code_and_comments(self):
        self.assertEqual(self.findings(
            "[Web](https://example.org/absent)\n"
            "`[Example](absent.md)`\n<!-- [Comment](absent.md) -->\n"
            "~~~text\n[Code](absent.md)\n~~~\n"
        ), [])

    def test_anchors_and_explicit_ids(self):
        self.assertEqual(anchors('# One\n## One\n## One\n<a id="custom"></a>'),
                         {"one", "one-1", "one-2", "custom"})


if __name__ == "__main__":
    unittest.main()
