#!/usr/bin/env python3
"""tools/check_privacy.py: the shapes, the hashed words, and what a finding prints."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("check_privacy", ROOT / "tools" / "check_privacy.py")
privacy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(privacy)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def fixture(text):
    """The text without its | marks: they keep this file's own lines clear of the shapes."""
    return text.replace("|", "")


class ShapeTests(unittest.TestCase):
    def assertShape(self, line, name):
        self.assertEqual(privacy.shape(fixture(line)), name, line)

    def test_private_shapes(self):
        self.assertShape("see /ho|me/someone/src", "home path")
        self.assertShape("cd /Us|ers/someone", "home path")
        self.assertShape("out in /da|ta/lab/tmp/x", "scratch path")
        self.assertShape("out in /da|ta-2/x/", "scratch path")
        self.assertShape("ssh 192.|168.1.20", "private IPv4 address")
        self.assertShape("gw 172.|20.0.1.", "private IPv4 address")
        self.assertShape("ether 00:1b:|21:3a:4b:5c", "MAC address")
        self.assertShape("ether 00-1B-|21-3A-4B-5C", "MAC address")
        self.assertShape("see /ho|me/Alice/src", "home path")
        self.assertShape("mac 001b.|213a.4b5c", "MAC address, dotted")
        self.assertShape("ssh fe80::21b:|21ff:fe3a:4b5c%eth0", "IPv6 address from a MAC")
        self.assertShape("addr 2001:db8::21b:|21ff:fe3a:4b5c", "IPv6 address from a MAC")
        self.assertShape("ask the Copyright holder, someone@|mail.org", "e-mail address")
        self.assertShape("own_identity=001b21|fffe3a4b5c", "clock identity from a MAC")
        self.assertShape("/dev/serial/by-|id/usb-FTDI_X", "USB serial path")
        self.assertShape("mail someone@|mail.org", "e-mail address")

    def test_public_shapes(self):
        for line in ("/ho|me/root/.profile", "/data/etc/avb/local.env", "/data/log/failed-boot",
                     "/data/pocketbeagle2-am62x-boot.raucb", "IEEE 802.1AS-2011 10.2.4.1; 10.6.2.2.3",
                     "192.|168.1", "MAAP 91:e0:f0:00:fe:00", "local 02:00:00:00:00:01",
                     "entity 90:e0:f0:ff:fe:01:00:01", "00:1b:21:3a:4b:5c:6d:7e",
                     "a@example.org", "b@kebag-logic.com", "t@example.invalid",
                     "# Copyright 2026 Someone <someone@|mail.org>",
                     " * SPDX-FileCopyrightText: 2026 Someone <someone@|mail.org>",
                     "Co-authored-by: x <1+x@users.noreply.github.com>", "GitHub <noreply@github.com>",
                     "release 1.2.3.4", "stream 90e0.f000.0001", "ping fe80::1"):
            self.assertIsNone(privacy.shape(fixture(line)), line)

    def test_patches_keep_their_authors_addresses(self):
        line = fixture("Signed-off-by: Someone <someone@|mail.org>")
        empty = {kind: set() for kind in privacy.KINDS}
        self.assertEqual(list(privacy.findings([("a.patch:3", line), ("a.md:3", line)], empty)),
                         [("a.md:3", "e-mail address")])


class WordTests(unittest.TestCase):
    def listed(self, *entries):
        listed = {kind: set() for kind in privacy.KINDS}
        for kind, word in entries:
            listed[kind].add(privacy.digest(word if kind == "exact" else word.casefold()))
        return listed

    def test_each_kind(self):
        listed = self.listed(("word", "Bench7"), ("exact", "XQ"), ("prefix", "labhost"),
                             ("phrase", "secret test plan"))
        for line in ("ssh bench7 now", "host bench7.lan", "run on BENCH7-a", "the XQ lab",
                     "labhost12 answers", "per the Secret Test Plan, 3"):
            self.assertTrue(privacy.listed_word(line, listed), line)
        for line in ("BENCH7_HOST=1", "my_bench7", "bench7Host", "theLabhost2 up"):
            self.assertTrue(privacy.listed_word(line, listed), line)
        for line in ("bench70", "the xq lab", "labhos", "secret plan test", "bench70Host"):
            self.assertFalse(privacy.listed_word(line, listed), line)

    def test_hash_refuses_what_could_never_match(self):
        for word, kind in (("two words", "word"), ("a  b", "phrase"), ("one", "phrase"),
                           ("a b c d", "phrase"), ("ab", "prefix"), ("x/y", "exact")):
            with self.assertRaises(SystemExit, msg=(word, kind)):
                privacy.matchable(word, kind)
        self.assertEqual(privacy.matchable("Secret Test", "phrase"), "secret test")
        self.assertEqual(privacy.matchable("XQ", "exact"), "XQ")

    def test_a_bad_list_line_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "words"
            path.write_text(f"word {'0' * 64}\nwrod {'0' * 64}\n")
            with self.assertRaisesRegex(SystemExit, r"words:2: expected KIND SHA256"):
                privacy.load_words(path)

    def test_the_file_holds_hashes_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "words"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                privacy.main(["--hash", "Bench7", "--kind", "prefix"])
            self.assertNotIn("bench7", out.getvalue().casefold())
            path.write_text("# a comment\n" + out.getvalue())
            self.assertEqual(privacy.load_words(path)["prefix"], {privacy.digest("bench7")})


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        subprocess.run([*GIT, "init", "-q", self.dir], check=True)
        subprocess.run([*GIT, "-C", self.dir, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        (self.dir / "words").write_text(f"word {privacy.digest('bench7')}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, author=()):
        subprocess.run([*GIT, "-C", self.dir, *args, *author], check=True, capture_output=True)

    def commit(self, name, text, message, author=()):
        (self.dir / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-q", "-m", message, author=author)

    def scan(self, *argv):
        out = io.StringIO()
        with contextlib.chdir(self.dir), contextlib.redirect_stdout(out):
            status = privacy.main([*argv, "--words", str(self.dir / "words")])
        return status, out.getvalue()

    def test_each_commit_and_message_and_never_the_text(self):
        self.commit("a.txt", "fine\n++ b/x on bench7\n", "add a")
        self.commit("a.txt", "fine\n", fixture("drop it; ask 192.|168.3.4"))
        status, out = self.scan("--commits", "HEAD~2..HEAD")
        self.assertEqual(status, 1)
        self.assertRegex(out, r"\w{12} a\.txt:2: listed word")
        self.assertRegex(out, r"\w{12} message:1: private IPv4 address")
        self.assertNotIn("bench7", out)
        self.assertNotIn(fixture("192.|168"), out)
        self.assertEqual(self.scan("--commits", "HEAD~1..HEAD~1")[0], 0)
        with self.assertRaisesRegex(SystemExit, r"^git log nowhere\.\.HEAD: fatal: "):
            self.scan("--commits", "nowhere..HEAD")

    def test_message_lines_that_look_like_log_structure(self):
        self.commit("a.txt", "fine\n", "subject\n\ncommit bench7\ndiff --git a/bench7 b/x\ncommit")
        status, out = self.scan("--commits", "HEAD~1..HEAD")
        self.assertEqual(out.splitlines()[:2], [f"{out[:12]} message:3: listed word",
                                                f"{out[:12]} message:4: listed word"])

    def test_author_and_committer(self):
        self.commit("a.txt", "fine\n", "add a", author=(fixture("--author=x <x@|mail.org>"),))
        status, out = self.scan("--commits", "HEAD~1..HEAD")
        self.assertEqual((status, out.splitlines()[0][13:]), (1, "author: e-mail address"))

    def test_what_a_merge_adds(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("b.txt", "side\n", "side")
        self.git("checkout", "-q", "-")
        self.commit("a.txt", "main\n", "main")
        self.git("merge", "-q", "--no-commit", "side")
        self.commit("a.txt", "main\nbench7 in the merge\n", "merge side")
        status, out = self.scan("--commits", "HEAD~2..HEAD")
        self.assertEqual(out.splitlines()[0][13:], "a.txt:2: listed word")
        self.assertEqual(status, 1)

    def test_pull_request_title_body_and_branch(self):
        event = self.dir / "event.json"
        event.write_text(json.dumps({"pull_request": {"title": "Fix", "body": "ok\nseen on Bench7",
                                                      "head": {"ref": "fix-bench7"}}}))
        status, out = self.scan("--event", str(event))
        self.assertEqual(out.splitlines()[:2], ["pull request body:2: listed word",
                                                "pull request branch: listed word"])


if __name__ == "__main__":
    unittest.main()
