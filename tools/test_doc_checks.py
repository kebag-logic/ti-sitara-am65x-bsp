# SPDX-License-Identifier: Apache-2.0
"""Regression tests for the documentation gates required by kebag-logic/ti-sitara-am65x-bsp#32.

Setup: python3 -m pip install --require-hashes -r tools/requirements.txt
Usage: python3 -m unittest discover -s tools -p 'test_doc_checks.py'   (from the repository root)

Each test writes small Markdown fixtures into a temporary repository root and checks the findings, boundaries and
exit status of tools/check_doc_links.py and tools/check_doc_style.py. The gates measure what CommonMark renders,
so every expected result below is what a CommonMark renderer with GitHub tables shows for the fixture.
"""

import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

import check_doc_links
import check_doc_placeholders
import check_doc_style
from check_doc_links import anchors, check
from check_doc_style import analyze
from doc_common import documents

THIRTY = " ".join(["word"] * 30)


def run_main(module, root):
    """Run a gate's main() on root; return (exit status, printed output)."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        status = module.main(root)
    return status, output.getvalue()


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

    def test_code_comments_headings_and_tables_are_not_paragraphs(self):
        long_line = "word " * 40
        text = (f"# {long_line}\n\n| {long_line} |\n|---|\n| {long_line} |\n\n<!-- {long_line} -->\n\n"
                f"````sh\n```\n{long_line}\n````\n\n    {long_line}\n")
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

    def test_definition_after_a_blank_line_is_not_counted(self):
        # A definition after a blank line is not a paragraph: its 31-word title adds no words, so nothing is reported.
        title = " ".join(["word"] * 31)
        self.assertEqual(analyze("word " * 20 + f'\n\n[a]: target.md "{title}"\n'), [])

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

    def test_list_closes_after_a_blank_line(self):
        # After a blank line, an unindented paragraph closes the list, so "2." no longer interrupts it:
        # 20 words, "2", then 11 words make 32.
        self.assertEqual(analyze("- item\n\n" + "word " * 20 + "\n2. " + "word " * 11)[0][1], 32)

    def test_structure_is_read_before_code_is_hidden(self):
        # A line holding only code continues the paragraph, and "+" after a code span is no list marker.
        self.assertEqual(analyze("word " * 20 + "\n`code`\n" + "word " * 11)[0][1], 31)
        # "+" holds no letter or digit, so it adds no word: 20 + 11 = 31.
        self.assertEqual(analyze("word " * 20 + "\n`a` + " + "word " * 11)[0][1], 31)

    def test_html_tags_add_no_words(self):
        for opening, closing in (("<span>", "</span>"), ("<b><i>", "</i></b>")):
            with self.subTest(tags=opening):
                self.assertEqual(analyze(opening + THIRTY + closing), [])
                self.assertEqual(analyze(opening + THIRTY + " extra" + closing)[0][1], 31)

    def test_word_rule(self):
        # A bare URL adds no words; a hyphenated compound and a contraction count once each.
        self.assertEqual(analyze(THIRTY + " https://example.org/one/two/three"), [])
        self.assertEqual(analyze("word " * 28 + "well-known don't"), [])
        self.assertEqual(analyze("word " * 29 + "well-known don't")[0][1], 31)

    def test_underscores_are_not_letters(self):
        # An underscore ends a run of letters, so "one_two" is two words: 29 + 2 = 31.
        self.assertEqual(analyze("word " * 29 + "one_two")[0][1], 31)
        # A lone "_" holds no letter or digit, so it adds no word.
        self.assertEqual(analyze(THIRTY + " _"), [])
        # A guide paragraph that once read as 30 words: "INT/PWDN_N" is "INT", "PWDN" and "N", so it holds 31.
        paragraph = ("* **No PHY interrupt.** INT/PWDN_N is an open-drain level interrupt, and the DaVinci GPIO "
                     "controller takes only edge triggers, so phylib polls (about 1 s to see a link change).")
        self.assertEqual(analyze(paragraph)[0][1], 31)

    def test_combining_accents_end_a_run(self):
        # "nai\u0308ve" is "nai", a combining diaeresis (U+0308) and "ve"; the accent ends a run, so it is two words.
        # 28 + 2 = 30 is within the limit; 29 + 2 = 31 is reported.
        naive = "nai\u0308ve"
        self.assertEqual(analyze("word " * 28 + naive), [])
        self.assertEqual(analyze("word " * 29 + naive)[0][1], 31)

    def test_only_a_single_contraction_counts_once(self):
        # "rock'n'roll" holds two apostrophes: "rock'n" is one contraction and "roll" is a second word.
        # 28 + 2 = 30 is within the limit; 29 + 2 = 31 is reported.
        self.assertEqual(analyze("word " * 28 + "rock'n'roll"), [])
        self.assertEqual(analyze("word " * 29 + "rock'n'roll")[0][1], 31)

    def test_link_labels_join_the_text_around_them(self):
        # A link adds no word boundary: "well-[known](...)" renders as the compound "well-known", one word.
        # "\u2019" is the typographic apostrophe (RIGHT SINGLE QUOTATION MARK), which also joins a contraction.
        for word in ("well-[known](https://example.org)", "do[n\u2019t](https://example.org)", "well-known", "don\u2019t"):
            with self.subTest(word=word):
                self.assertEqual(analyze("word " * 29 + word), [])
        # The same linked compound after 30 words still fails, printed as rendered.
        found = analyze(THIRTY + " well-[known](https://example.org)")
        self.assertEqual(found[0][1], 31)
        self.assertTrue(found[0][2].endswith(" well-known"))

    def test_setext_heading_text_is_not_counted(self):
        self.assertEqual(analyze("word " * 31 + "\n=====\n"), [])
        self.assertEqual(analyze("word " * 31 + "\n-----\n"), [])

    def test_malformed_link_text_counts(self):
        # A link that does not parse is literal text: 29 words, then "x", "absent", "md" and "unterminated": 33.
        self.assertEqual(analyze("word " * 29 + "[x](absent.md 'unterminated)")[0][1], 33)


class StyleCounterexamples(unittest.TestCase):
    """Paragraphs a CommonMark renderer shows with at least 31 words; each must be reported."""

    def assertReported(self, text, count):
        """Each fixture is its own subtest, so every one is reported on its own."""
        with self.subTest(text=text):
            found = analyze(text)
            self.assertEqual([found_count for _, found_count, _ in found], [count])

    def test_quoted_paragraph_before_an_unquoted_underline(self):
        # A lazy line cannot be a setext underline: the quote paragraph stays a paragraph.
        self.assertReported("> " + "word " * 31 + "\n---\n", 31)
        # "===" is lazy paragraph text; it holds no letter or digit, so it adds no word.
        self.assertReported("> " + "word " * 31 + "\n===\n", 31)

    def test_paragraph_before_a_quoted_thematic_break(self):
        self.assertReported("word " * 31 + "\n> ---\n", 31)

    def test_pipe_line_without_a_delimiter_row_is_prose(self):
        self.assertReported("| " + "word " * 31 + "\n", 31)
        self.assertReported("word " * 20 + "\n| " + "word " * 11 + "\n", 31)
        self.assertReported("word " * 20 + "\n    | " + "word " * 11 + "\n", 31)

    def test_indented_continuation_lines_are_prose(self):
        # Indented code cannot interrupt a paragraph, so "#" there is text; it holds no letter or digit.
        self.assertReported("word " * 20 + "\n    # " + "word " * 11 + "\n", 31)

    def test_words_in_any_script_count(self):
        # "\u00e9" is a Latin e with acute accent; "\u0441\u043b\u043e\u0432\u043e" is the Cyrillic word "slovo".
        self.assertReported("\u00e9 " * 31, 31)
        self.assertReported("\u0441\u043b\u043e\u0432\u043e " * 31, 31)

    def test_email_autolinks_count(self):
        # The address is shown as link text: 30 words, then "user", "example" and "org" make 33.
        self.assertReported(THIRTY + " <user@example.org>", 33)

    def test_tag_shaped_text_that_is_not_html_counts(self):
        # Not valid HTML tags, so the renderer shows them as text. 20 words, "x", "1", nine more and "end": 32.
        self.assertReported("word " * 20 + "<x=1 two three four five six seven eight nine ten> end", 32)
        self.assertReported("word " * 20 + "</not a tag with ten literal words shown here now> end", 31)

    def test_code_spans_end_where_commonmark_ends_them(self):
        # The span "`a\n2. b`" closes on its own backtick; the 31 words after it and the "c" of "`c" are prose: 32.
        self.assertReported("`a\n2. b` " + "word " * 31 + "`c\n", 32)

    def test_an_indented_fence_line_is_code_and_hides_nothing_after_it(self):
        self.assertReported("    ```\n\n" + "word " * 31 + "\n", 31)


class LinkFixture(unittest.TestCase):
    """A temporary repository with docs/guide.md and an asset; findings() checks text written to docs/index.md."""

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


class LinkChecks(LinkFixture):
    """Findings of tools/check_doc_links.py for one document, docs/index.md."""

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
        # One finding each: the outer link's missing target, with brackets or an image in its label; then the inner
        # image's missing target.
        self.assertEqual(len(self.findings("[a [b] c](absent.md)")), 1)
        result = self.findings("[![b](../asset%20(copy).png)](absent.md)")
        self.assertEqual([reason for _, reason in result], ["missing target: absent.md"])
        self.assertEqual(len(self.findings("[![b](absent.png)](guide.md)")), 1)

    def test_link_shaped_text_is_reported(self):
        # CommonMark shows these as text, so the intended link would be lost without a finding.
        for text in ("[x](absent.md 'unterminated)", "[x](a b.md)", "[Guide][undefined]", "[Guide][]"):
            with self.subTest(text=text):
                self.assertEqual(self.findings(text), [(1, check_doc_links.LINK_SHAPED_TEXT)])
        # Brackets alone are text, not a lost link.
        for text in ("](", "Bits [6:3] of the register.", "[a] [b] [c]"):
            with self.subTest(text=text):
                self.assertEqual(self.findings(text), [])

    def test_escaped_brackets_are_text(self):
        self.assertEqual(self.findings(r"\[x\](absent.md)"), [])

    def test_references_and_html(self):
        self.assertEqual(self.findings(
            "[Guide][ref]\n[ref][]\n[ref]\n\n[ref]: guide.md#guide\n\n"
            '<img src="../asset%20(copy).png">\n'
        ), [])
        # An unused definition is still checked: one missing-target finding.
        self.assertEqual(len(self.findings("[unused]: absent.md")), 1)
        self.assertEqual(self.findings("[Guide][two  Words]\n\n[two words]: guide.md"), [])
        # A link inside a shortcut label: the inner reference is the rendered link. Two findings: that link
        # (line 1) and its definition (line 3) both name the missing target.
        self.assertEqual([line for line, _ in self.findings("[outer [inner]]\n\n[inner]: absent.md\n")], [1, 3])

    def test_html_attribute_forms(self):
        # Each attribute form yields one finding: a missing target, or for the last a missing heading.
        for text in ('<a href="absent.md">x</a>', "<a href='absent.md'>x</a>", "<a href=absent.md>x</a>",
                     '<a href="guide.md#nope">x</a>'):
            with self.subTest(text=text):
                self.assertEqual(len(self.findings(text)), 1)

    def test_raw_html_src_and_html_block_attributes(self):
        # src is a link attribute, in an HTML block and inline; attributes inside an HTML block are read too.
        self.assertEqual(self.findings('<p align="center">\n<img src="absent.png">\n</p>\n'),
                         [(2, "missing target: absent.png")])
        self.assertEqual(self.findings('Text <img src="absent.png"> text.\n'), [(1, "missing target: absent.png")])
        self.assertEqual(self.findings('<div>\n<a href="absent.md">x</a>\n</div>\n'),
                         [(2, "missing target: absent.md")])
        # A self-closing tag's attributes are read as well.
        self.assertEqual(self.findings('Text <img src="absent.png"/> text.\n'), [(1, "missing target: absent.png")])

    def test_raw_html_name_and_id_anchors(self):
        with (self.root / "docs" / "guide.md").open("a") as guide:
            guide.write('\nText <a name="spot"></a> here.\n\n<div id="block-spot"></div>\n')
        self.assertEqual(self.findings("[x](guide.md#spot) [y](guide.md#block-spot)\n"), [])
        self.assertEqual(self.findings("[x](guide.md#nospot)\n"), [(1, "missing heading: guide.md#nospot")])

    def test_link_boundaries_keep_text_from_joining_into_a_link_shape(self):
        # Rendered as "[", a link, then "](y)": that text around a real link is not a lost link.
        self.assertEqual(self.findings("[[a](guide.md)](y)\n"), [])

    def test_raw_tag_over_two_lines_advances_the_line(self):
        self.assertEqual(self.findings('<span\nclass="x">a</span> [x](absent.md)\n'),
                         [(2, "missing target: absent.md")])

    def test_ignore_external_urls_code_and_comments(self):
        self.assertEqual(self.findings(
            "[Web](https://example.org/absent)\n"
            "`[Example](absent.md)`\n<!-- [Comment](absent.md) -->\n"
            "~~~text\n[Code](absent.md)\n~~~\n\n"
            "    [Indented](absent.md)\n"
        ), [])

    def test_fence_closes_only_on_a_bare_run_of_its_character(self):
        # "```sh" inside a fence is content, so the fence closes on the bare run after it.
        self.assertEqual(self.findings("```\ncode\n```sh\n```\n\n[x](absent.md)\n"), [(6, "missing target: absent.md")])
        # "~~~" does not close a backtick fence.
        self.assertEqual(self.findings("```\n~~~\n[x](absent.md)\n```\n\n[y](absent.md)\n"),
                         [(6, "missing target: absent.md")])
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
        # An escaped backtick opens no code span.
        self.assertEqual(len(self.findings("\\`not code [x](absent.md) `\n")), 1)
        # A heading ends the paragraph, so the backtick before it opens no span across the heading.
        self.assertEqual(len(self.findings("`a\n# H\n[x](absent.md) `\n")), 1)

    def test_unreadable_documents_are_findings(self):
        self.source.write_bytes(b"\xff\xfe\n")
        self.assertEqual(check(self.source, self.root), [(1, "not valid UTF-8")])
        (self.root / "docs" / "guide.md").write_bytes(b"# Guide\n\xff\n")
        self.assertEqual(self.findings("[x](guide.md#guide)\n"), [(1, "target is not valid UTF-8: guide.md#guide")])

    def test_anchors_and_explicit_ids(self):
        self.assertEqual(anchors('# One\n## One\n## One\n<a id="custom"></a>'),
                         {"one", "one-1", "one-2", "custom"})

    def test_slugs_keep_marks_and_connectors(self):
        # GitHub keeps "_" (connector punctuation) and a combining accent (a mark), here written decomposed.
        self.assertEqual(anchors("## snake_case\n## Cafe\u0301\n"), {"snake_case", "cafe\u0301"})

    def test_setext_thematic_and_trailing_space_headings(self):
        self.assertEqual(anchors("Title\n=====\n\nSub title\n---\n\n## Spaced  \n"),
                         {"title", "sub-title", "spaced"})
        self.assertEqual(anchors("- item\n---\n"), set())
        self.assertEqual(anchors("- item\ncontinued\n---\n"), set())
        # A thematic break ends the paragraph; it makes no heading.
        self.assertEqual(anchors("Title\n***\n"), set())

    def test_multiline_setext_heading_is_reported(self):
        # No anchor is guessed for a heading over several lines; the heading itself is a finding.
        result = self.findings("[x](#heading)\n\nLong\nheading\n-------\n")
        self.assertEqual([line for line, _ in result], [1, 3])
        self.assertIn("missing heading", result[0][1])
        self.assertIn("setext heading spans several lines", result[1][1])


class LinkCounterexamples(LinkFixture):
    """Local links a CommonMark renderer shows with a missing target or fragment; each must be reported."""

    def assertReported(self, text):
        """Each fixture is its own subtest, so every one is reported on its own."""
        with self.subTest(text=text):
            self.assertTrue(self.findings(text))

    def test_definitions_in_containers_and_wrapped(self):
        for text in ("> [r]: absent.md\n\n[r]\n", "- [r]: absent.md\n\n[r]\n", "[r]:\nabsent.md\n\n[r]\n"):
            self.assertReported(text)

    def test_backticks_inside_destinations_and_attributes(self):
        for text in ("[x](`absent.md`)\n", "[x]\n\n[x]: `absent.md`\n",
                     '<a title="`" href="absent.md">x</a>`\n'):
            self.assertReported(text)

    def test_short_html_comments_hide_nothing_after_them(self):
        for text in ("<!-->\n[x](absent.md)\n", "<!--->\n[x](absent.md)\n", "a <!--> [x](absent.md) -->\n"):
            self.assertReported(text)

    def test_indented_and_contained_fences_end_where_commonmark_ends_them(self):
        for text in ("    ```\n\n[x](absent.md)\n", "\t```\n\n[x](absent.md)\n",
                     "- item\n  ```\n  code\n\n[x](absent.md)\n"):
            self.assertReported(text)

    def test_code_spans_end_where_commonmark_ends_them(self):
        for text in ("`title\n---\n[x](absent.md) `\n", "a `\n***\n[x](absent.md) `\n",
                     "`a\n2. b` [x](absent.md) `c\n"):
            self.assertReported(text)

    def test_only_rendered_headings_and_html_attributes_are_anchors(self):
        for text in ("    Title\n---\n\n[x](#title)\n", "<div>Title</div>\n---\n\n[x](#title)\n",
                     '`<a id="custom"></a>`\n\n[x](#custom)\n', 'Set name="custom" in the file.\n\n[x](#custom)\n'):
            self.assertReported(text)

    def test_heading_slugs_use_rendered_text(self):
        self.assertReported("## See [guide][g]\n\n[g]: guide.md\n\n[x](#see-guideg)\n")
        self.assertEqual(self.findings("## See [guide][g]\n\n[g]: guide.md\n\n[x](#see-guide)\n"), [])
        self.assertReported("## A &amp; B\n\n[x](#a-amp-b)\n")
        self.assertEqual(self.findings("## A &amp; B\n\n[x](#a--b)\n"), [])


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

    def test_documents_scope(self):
        found = [path.relative_to(self.root).as_posix() for path in documents(self.root)]
        self.assertEqual(found, ["README.md", "docs/nested/guide.md"])

    def test_exit_status(self):
        for module in (check_doc_links, check_doc_style):
            with self.subTest(module=module.__name__):
                self.assertEqual(run_main(module, self.root)[0], 0)
        (self.root / "docs" / "bad.md").write_text("[x](absent.md)\n\n" + "word " * 31 + "\n")
        for module, finding in ((check_doc_links, "docs/bad.md:1: missing target"),
                                (check_doc_style, "docs/bad.md:3: 31 words")):
            with self.subTest(module=module.__name__):
                status, output = run_main(module, self.root)
                self.assertEqual(status, 1)
                self.assertIn(finding, output)

    def test_counterexamples_fail_both_gates(self):
        # One document per hiding form: each gate exits 1, with a finding in every document.
        cases = {"setext": "`title\n---\n[x](absent.md) `\n" + "word " * 31 + "\n",
                 "thematic": "a `\n***\n[x](absent.md) `\n\n" + "word " * 31 + "\n",
                 "split": "`a\n2. b` [x](absent.md) " + "word " * 31 + " `c\n",
                 "fence": "    ```\n\n[x](absent.md)\n\n" + "word " * 31 + "\n",
                 "list-fence": "- item\n  ```\n  code\n\n[x](absent.md)\n\n" + "word " * 31 + "\n"}
        for name, text in cases.items():
            (self.root / "docs" / f"{name}.md").write_text(text)
        for module in (check_doc_links, check_doc_style):
            with self.subTest(module=module.__name__):
                status, output = run_main(module, self.root)
                self.assertEqual(status, 1)
                for name in cases:
                    self.assertIn(f"docs/{name}.md:", output)

    def test_unreadable_document_fails_both_gates(self):
        (self.root / "docs" / "binary.md").write_bytes(b"\xff\xfe\n")
        for module in (check_doc_links, check_doc_style):
            with self.subTest(module=module.__name__):
                status, output = run_main(module, self.root)
                self.assertEqual(status, 1)
                self.assertIn("docs/binary.md:1: not valid UTF-8", output)


class PlaceholderChecks(unittest.TestCase):
    """Findings of tools/check_doc_placeholders.py for a table in docs/README.md and one guide."""

    TABLE = ("# Docs\n\n## Placeholders\n\n| Placeholder | Stands for |\n|---|---|\n| `TARGET` | a host |\n"
             "| `USER1@HOST1` | a key |\n\n## Next\n")
    USES = "\n```text\nTARGET USER1@HOST1\n```\n"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "README.md").write_text(self.TABLE)

    def run_guide(self, text, uses=USES):
        (self.root / "docs" / "guide.md").write_text(text + uses)
        return run_main(check_doc_placeholders, self.root)

    def assert_reports(self, text, word, line):
        status, output = self.run_guide(text)
        self.assertEqual(status, 1, output)
        self.assertIn(f"docs/guide.md:{line}: {word} is not in the placeholders table", output)
        self.assertEqual(output.count("is not in the placeholders table"), 1, output)

    def test_listed_placeholder_its_parts_and_literals_pass(self):
        status, output = self.run_guide("```sh\nssh root@TARGET 'X=1 ./build.sh MYIR'\n./build.sh PB2\n"
                                        "ssh-copy-id USER1@HOST1\n```\n")
        self.assertEqual(status, 0, output)

    def test_unlisted_word_is_reported_with_its_line(self):
        self.assert_reports("# G\n\n```sh\nssh TARGET\nmake sd LOADERS=MY_DIR\n```\n", "MY_DIR", 5)

    def test_not_bare_words_pass(self):
        status, output = self.run_guide("```bash\necho $HOME ${PATH} \"QUOTED\" {{FIELD}} TARGET  # COMMENT\n"
                                        "VAR=1 ./x\n```\n")
        self.assertEqual(status, 0, output)

    def test_hash_inside_quotes_starts_no_comment(self):
        self.assert_reports("```sh\necho \"see #5\" > MY_FILE\n```\n", "MY_FILE", 2)

    def test_hash_inside_a_word_starts_no_comment(self):
        self.assert_reports("```sh\nls a#b MY_FILE\n```\n", "MY_FILE", 2)

    def test_tab_indented_comment_passes(self):
        status, output = self.run_guide("```sh\nif true; then\n\t# A COMMENT\nfi\n```\n")
        self.assertEqual(status, 0, output)

    def test_quote_spanning_lines_passes_and_ends(self):
        self.assert_reports("```sh\nssh TARGET '\n  echo SOME TEXT\n' MY_FILE\n```\n", "MY_FILE", 4)

    def test_here_document_body_is_skipped_until_its_end(self):
        self.assert_reports("```sh\ncat <<'EOF' > x\nBODY TEXT\nEOF\nls MY_FILE\n```\n", "MY_FILE", 5)

    def test_urls_and_paths_pass(self):
        status, output = self.run_guide("```sh\ncurl https://example.org/SOME_PAGE -o /tmp/OUT_FILE\n```\n")
        self.assertEqual(status, 0, output)

    def test_only_shell_blocks_are_read(self):
        status, output = self.run_guide("```\nDIAGRAM BOX\n```\n\n```text\nLOG LINE\n```\n\n"
                                        "```console\n# OUTPUT LINE\n```\n\n`TARGET`\n")
        self.assertEqual(status, 0, output)

    def test_unused_placeholder_is_reported(self):
        status, output = self.run_guide("```sh\nls\n```\n", uses="")
        self.assertEqual(status, 1)
        self.assertIn("placeholder TARGET appears in no document's code", output)

    def test_placeholder_inside_a_longer_word_is_unused(self):
        status, output = self.run_guide("```sh\nls\n```\n", uses="\n```text\nMY_TARGET USER1@HOST1\n```\n")
        self.assertEqual(status, 1)
        self.assertIn("placeholder TARGET appears in no document's code", output)

    def test_missing_table_heading_is_a_finding(self):
        (self.root / "docs" / "README.md").write_text("# Docs\n\n## Renamed\n")
        status, output = run_main(check_doc_placeholders, self.root)
        self.assertEqual(status, 1)
        self.assertIn("docs/README.md:1: no '## Placeholders' heading", output)


class CodeReferenceChecks(unittest.TestCase):
    """tools/check_doc_links.py reports a docs/*.md path that a tracked script names and that does not exist."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "guide.md").write_text("# Guide\n")

    def references(self, files):
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)
        documented = set(documents(self.root))
        return list(check_doc_links.code_references(self.root, documented))

    def test_missing_page_is_reported_existing_page_passes(self):
        found = self.references({"build.sh": "# see docs/guide.md\n# see docs/gone.md\n"})
        self.assertEqual(found, [("build.sh", 2, "docs/gone.md")])

    def test_patches_and_tests_are_not_read(self):
        found = self.references({"p/0001-x.patch": "+see docs/other.md\n", "tools/test_x.py": "'docs/fixture.md'\n"})
        self.assertEqual(found, [])

    def test_untracked_tree_has_no_references(self):
        (self.root / "build.sh").write_text("# see docs/gone.md\n")
        self.assertEqual(list(check_doc_links.code_references(self.root, set())), [])


if __name__ == "__main__":
    unittest.main()
