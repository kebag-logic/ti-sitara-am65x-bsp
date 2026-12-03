#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for check_public_text.py: each refused shape, each shape that passes, and the git range handling.

Run this suite alone with the standard library only: cd tools && python3 -m unittest test_public_text
(tools/run_host_tests.sh runs it with the other host suites). It exits 0 when every test passes and 1 otherwise.
Needs git 2.28 or later (for init -b), sh and python3.
The private shapes below are assembled from pieces, so this file's own lines pass the check it tests.

Requirements WF-9 and WF-10 of pull request #34, the scope record of the check.
"""

import contextlib
import io
import ipaddress
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_public_text as cpt  # noqa: E402

HOME = "/ho" + "me/"


def address(*octets):
    return ".".join(str(o) for o in octets)


USB_LINK = ipaddress.IPv4Network(address(192, 168, 7, 0) + "/24")


def mac(*octets):
    return ":".join(f"{o:02x}" for o in octets)


class Lines(unittest.TestCase):
    def found(self, line):
        return cpt.line_findings(line, [USB_LINK])

    def test_home_paths(self):
        self.assertTrue(self.found(f"cd {HOME}alice/src"))
        self.assertTrue(self.found("open /Us" + "ers/bob/notes.txt"))
        for line in (f"HOME={HOME}alice", f"cd {HOME}alice", f"ls '{HOME}alice'"):  # no trailing slash
            self.assertEqual(self.found(line), [f"home directory path {HOME}alice"], line)
        # The home root of image-based distributions.
        self.assertEqual(self.found(f"cd /var{HOME}alice/src"), [f"home directory path /var{HOME}alice"])
        for line in (f"{HOME}<user>/bsp", f"{HOME}user/bsp", f"{HOME}runner/work", f"/srv{HOME}x",
                     f"/srv{HOME}alice/x", f"https://example.org{HOME}alice/page", "~/bsp"):
            self.assertEqual(self.found(line), [], line)

    def test_private_addresses(self):
        for octets in ((10, 1, 2, 3), (172, 16, 0, 9), (172, 31, 255, 1), (192, 168, 1, 20), (169, 254, 3, 4)):
            self.assertTrue(self.found(f"address {address(*octets)}"), octets)
        self.assertTrue(self.found(f"ip addr add {address(10, 0, 0, 2)}/24 dev eth0"))
        # A leading zero hides nothing: ipaddress alone would refuse to parse these.
        for octets in ((192, 168, "001", "020"), ("010", 0, 0, 1)):
            self.assertTrue(self.found(f"address {address(*octets)}"), octets)

    def test_addresses_that_pass(self):
        for text in (address(127, 0, 0, 1), address(255, 255, 255, 0), address(0, 0, 0, 0), address(8, 8, 8, 8),
                     address(192, 0, 2, 7), address(172, 32, 0, 1), address(192, 168, 7, 12) + "/24",
                     "version 10.2.3.4.5", "v10.1.2.3x", "999.168.1.1"):
            self.assertEqual(self.found(f"value {text}"), [], text)

    def test_allow_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            allow = Path(tmp, "allow.txt")
            allow.write_text(f"# comment\n\n{USB_LINK}  # usb0 default\n", encoding="utf-8")
            self.assertEqual(cpt.allowed_networks(allow), [USB_LINK])
            self.assertEqual(cpt.allowed_networks(Path(tmp, "missing.txt")), [])

    def test_shipped_allow_file_parses(self):
        for network in cpt.allowed_networks():
            self.assertTrue(any(network.subnet_of(p) for p in cpt.PRIVATE_NETWORKS), network)

    def test_macs(self):
        self.assertTrue(self.found(f"hwaddress {mac(0x00, 0x1b, 0x21, 0x3a, 0x4b, 0x5c)}"))
        self.assertTrue(self.found("dev " + mac(0xa8, 0x5e, 0x45, 0x01, 0x02, 0x03).replace(":", "-").upper()))
        for octets in ((0x6a, 0x65, 0x62, 0x6f, 0x6f, 0x00),  # locally administered
                       (0x91, 0xe0, 0xf0, 0x01, 0x00, 0x00),  # multicast
                       (0x00, 0x00, 0x5e, 0x00, 0x53, 0x01),  # documentation
                       (0, 0, 0, 0, 0, 0)):
            self.assertEqual(self.found(f"mac {mac(*octets)}"), [], octets)
        self.assertEqual(self.found("time 12:34:56"), [])
        self.assertEqual(self.found("five pairs " + mac(0x00, 0x1b, 0x21, 0x3a, 0x4b, 0x5c)[3:]), [])

    def test_mac_wherever_it_stands(self):
        """What surrounds six pairs never hides them: every reviewed prefix, suffix and longer run."""
        real = mac(0x00, 0x1b, 0x21, 0x3a, 0x4b, 0x5c)
        hyphens = real.replace(":", "-")
        for text, shape in (
                (f"board MAC {real}: written at the factory", real), (f"{hyphens}-eeprom.bin", hyphens),
                (f"pxelinux.cfg/01-{hyphens}", hyphens), (f"port A-{hyphens}", hyphens),
                (f"MAC--{real}", real), (f"--{real}", real), (f"MAC:{real}", real), (f"eth0-{hyphens}", hyphens),
                (f":{real}", real), (f"--mac -{real}", real), (f"{real}:", real), (f"{hyphens}-", hyphens),
                (f"1-{hyphens}", hyphens), (f"a{real}", real), (f"fe80:{real}", real), (f"fe80::{real}", real),
                (f"2001:db8:{real}", real), (f"{real}:ff", real)):
            with self.subTest(text=text):
                self.assertIn(f"universally administered MAC address {shape}", self.found(text))
        # A key fingerprint in pairs holds many six-pair windows; each universally administered one is refused.
        # 16 and 27 have the locally administered bit set, ac does not.
        fingerprint = ":".join(f"{n:02x}" for n in (0x16, 0x27, 0xac, 0xa5, 0x76, 0x28, 0x2d, 0x36))
        window = mac(0xac, 0xa5, 0x76, 0x28, 0x2d, 0x36)
        self.assertEqual(self.found(fingerprint), [f"universally administered MAC address {window}"])
        # One finding per address in a line, however often it appears there.
        self.assertEqual(self.found(f"{real} {real}"), [f"universally administered MAC address {real}"])

    def test_serial_paths(self):
        self.assertTrue(self.found("/dev/serial/by-id/" + "usb-FTDI_FT232R_A1B2C3-if00-port0"))
        self.assertTrue(self.found("root=/dev/disk/by-id/" + "mmc-SD32G_0x1a2b3c4d-part2"))
        self.assertEqual(self.found("/dev/serial/by-id/ADAPTER*-if00"), [])
        self.assertEqual(self.found("/dev/disk/by-id/<disk>"), [])

    def test_allow_file_that_is_not_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            allow = Path(tmp, "allow.txt")
            allow.write_bytes(b"# r\xe9seau\n")
            with self.assertRaisesRegex(cpt.InputError, r"^allow\.txt cannot be read as UTF-8 text: .*0xe9"):
                cpt.allowed_networks(allow)

    def test_allow_file_that_cannot_be_read(self):
        """An allow list that is a directory, so open() fails: one InputError line, not a traceback."""
        with tempfile.TemporaryDirectory() as tmp:
            allow = Path(tmp, "allow.txt")
            allow.mkdir()
            with self.assertRaisesRegex(cpt.InputError, r"^allow\.txt cannot be read as UTF-8 text: .*Is a directory"):
                cpt.allowed_networks(allow)

    def test_malformed_allow_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            allow = Path(tmp, "allow.txt")
            allow.write_text(f"# comment\n{address(192, 168, 7, 1)}/24  # host bits set\n", encoding="utf-8")
            with self.assertRaisesRegex(cpt.InputError, r"^allow\.txt:2: .* is not an IPv4 network"):
                cpt.allowed_networks(allow)


class Range(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "main")
        self.commit("README", "base\n", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.cwd = os.getcwd()
        os.chdir(self.repo)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, name, text, message):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", message)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cpt.main(list(argv))
        return code, out.getvalue()

    def test_clean_change(self):
        self.commit("a.txt", f"gateway {address(192, 0, 2, 1)}\n", "Add a")
        self.assertEqual(self.run_main(self.base), (0, f"public text: OK ({self.base[:12]}..HEAD, 0 findings)\n"))

    def test_added_line_and_file(self):
        self.commit("net/interfaces", "keep\n" + f"address {address(10, 9, 8, 7)}\n", "Add an address")
        self.commit("tools/__pycache__/x.cpython-312.pyc", "\0", "Add bytecode")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1)
        self.assertIn("net/interfaces: private-network address", out)
        self.assertIn("tools/__pycache__/x.cpython-312.pyc: generated bytecode", out)

    def test_removed_line_passes(self):
        self.commit("old", f"address {address(10, 9, 8, 7)}\n", "Add old")
        base = self.git("rev-parse", "HEAD")
        self.commit("old", "", "Drop the address")
        self.assertEqual(self.run_main(base)[0], 0)

    def test_commit_messages(self):
        self.commit("a", "a\n", "Subject\n\nBody paragraph")
        self.commit("b", "b\n", "Subject\n\nTrailer-Name: value")
        self.commit("c", "c\n", "Subject\nsecond line")
        self.git("commit", "-q", "--allow-empty", "--allow-empty-message", "-m", "")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1)
        self.assertEqual(out.count("the message has 3 lines; one line, no trailers"), 2, out)
        self.assertEqual(out.count("the message has 2 lines; one line, no trailers"), 1, out)
        self.assertEqual(out.count("the message is empty; one line, no trailers"), 1, out)

    def test_every_line_break_ends_a_line(self):
        """A CR, VT, FF, NEL or LS before a trailer starts a second line, as a newline does."""
        for number, separator in enumerate(("\r", "\v", "\f", "\x85", "\u2028")):
            self.commit(f"f{number}", "x\n", f"Add a file{separator}Trailer-Name: value")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertEqual(out.count("the message has 2 lines; one line, no trailers"), 5, out)

    def test_run_from_a_subdirectory(self):
        """git names files from the top of the clone: a run from any directory in it reads the same lines."""
        self.commit("tools/notes.txt", f"cd {HOME}alice/src\n", "Add notes")
        self.commit("top.txt", f"cd {HOME}alice/src\n", "Add top")
        (self.repo / "docs").mkdir()
        for where in (self.repo, self.repo / "tools", self.repo / "docs"):
            with self.subTest(where=where.name):
                os.chdir(where)
                code, out = self.run_main(self.base)
                self.assertEqual(code, 1, out)
                self.assertEqual(out.splitlines()[:2], [f"tools/notes.txt: home directory path {HOME}alice",
                                                        f"top.txt: home directory path {HOME}alice"])

    def test_merge_commit_is_skipped(self):
        self.git("checkout", "-q", "-b", "topic")
        self.commit("t", "t\n", "Topic change")
        self.git("checkout", "-q", "main")
        self.commit("m", "m\n", "Main change")
        self.git("merge", "-q", "--no-ff", "topic", "-m", "Merge topic\n\nwith a body")
        self.assertEqual(self.run_main(self.base)[0], 0)

    def test_no_base(self):
        for argv in ([], [""], ["0" * 40], ["a", "b", "c"]):
            self.assertEqual(self.run_main(*argv)[0], 2, argv)

    def test_a_locale_that_is_not_utf8(self):
        """In an ASCII locale, git's message about a base named with U+20AC prints with an escape: exit 2, the
        input-error status, with one line and no traceback."""
        result = subprocess.run([sys.executable, "-I", "-X", "utf8=0", str(Path(cpt.__file__)), "\u20ac"],
                                cwd=self.repo, env={**self.env, "LC_ALL": "C"}, capture_output=True)
        self.assertEqual(result.returncode, 2, result)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        self.assertIn(b"\\u20ac", result.stdout)

    def test_unknown_base(self):
        # git explains an unknown revision over three lines; the check prints the first.
        code, out = self.run_main("f" * 40)
        self.assertEqual(code, 2)
        self.assertTrue(out.startswith("public text: git failed: fatal: "), out)
        self.assertEqual(out.count("\n"), 1, out)

    def test_git_that_cannot_run_or_fails(self):
        bin_dir = self.repo / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "git"
        cases = (  # the file named git, its mode, and the one line expected
            ("#!/bin/sh\necho 'fatal: first' >&2\necho 'hint: second' >&2\nexit 128\n", 0o755,
             "public text: git failed: fatal: first\n"),
            ("#!/bin/sh\nexit 1\n", 0o755, "public text: git failed: exit status 1\n"),
            ("#!/bin/sh\n", 0o644, "public text: git cannot run: Permission denied\n"),
            ("\x7fELF, but no program", 0o755, "public text: git cannot run: Exec format error\n"),
        )
        for text, mode, expected in cases:
            with self.subTest(expected=expected):
                fake.write_text(text)
                fake.chmod(mode)
                with mock.patch.dict(os.environ, {"PATH": str(bin_dir)}):
                    self.assertEqual(self.run_main(self.base), (2, expected))

    def test_tool_errors_exit_2(self):
        allow = self.repo / "allow.txt"
        allow.write_text("not-a-network  # a typo\n", encoding="utf-8")
        with mock.patch.object(cpt, "ALLOW_FILE", allow):
            code, out = self.run_main(self.base)
        self.assertEqual(code, 2, out)
        self.assertTrue(out.startswith("public text: allow.txt:1: not-a-network is not an IPv4 network: "), out)
        self.assertEqual(out.count("\n"), 1, out)
        with mock.patch.dict(os.environ, {"PATH": str(self.repo)}):
            self.assertEqual(self.run_main(self.base), (2, "public text: git is not installed\n"))

    def test_added_line_that_looks_like_a_header(self):
        # With --unified=0, an added line whose text starts with "++ " reads "+++ " in the diff.
        # A form feed inside a line must not split it: the text after it is still part of an added line.
        self.commit("notes.txt", f"++ ip {address(10, 1, 1, 1)}\n+++ b/elsewhere\n{HOME}alice\n"
                                 f"page\fgateway {address(10, 5, 5, 5)}\n", "Add notes")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"notes.txt: private-network address {address(10, 1, 1, 1)}", out)
        self.assertIn(f"notes.txt: home directory path {HOME}alice", out)
        self.assertIn(f"notes.txt: private-network address {address(10, 5, 5, 5)}", out)

    def test_file_git_calls_binary_is_read(self):
        # A stray NUL byte, or a -diff attribute, makes git print "Binary files differ" without --text.
        self.commit(".gitattributes", "*.dat -diff\n", "Mark data files")
        base = self.git("rev-parse", "HEAD")
        (self.repo / "console.log").write_bytes(f"boot\0\n{HOME}alice/x\nip {address(10, 8, 8, 8)}\n".encode())
        (self.repo / "table.dat").write_text(f"gateway {address(10, 9, 9, 9)}\n")
        self.git("add", "console.log", "table.dat")
        self.git("commit", "-q", "-m", "Add a console log and a data table")
        code, out = self.run_main(base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"console.log: home directory path {HOME}alice", out)
        self.assertIn(f"console.log: private-network address {address(10, 8, 8, 8)}", out)
        self.assertIn(f"table.dat: private-network address {address(10, 9, 9, 9)}", out)

    def test_name_with_a_space(self):
        # In patch text git ends such a name with a tab; the name list has none.
        self.commit("has space.txt", f"address {address(10, 2, 3, 4)}\n", "Add a spaced name")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"has space.txt: private-network address {address(10, 2, 3, 4)}", out.splitlines())

    def test_quoted_and_unusual_file_names(self):
        for name in ("a\tb.pyc", "c\nd.pyc", "\u00e9t\u00e9.pyc", "e.pyo", "pkg/__pycache__/f.txt"):
            self.commit(name, "x\n", "Add a generated file")
        self.commit("tab\tname.txt", f"address {address(10, 2, 2, 2)}\n", "Add a tabbed name")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        for shown in ("'a\\tb.pyc'", "'c\\nd.pyc'", "\u00e9t\u00e9.pyc", "e.pyo", "pkg/__pycache__/f.txt"):
            self.assertIn(f"{shown}: generated bytecode", out)
        self.assertIn(f"'tab\\tname.txt': private-network address {address(10, 2, 2, 2)}", out)

    def test_bytecode_by_content(self):
        magic = (3627).to_bytes(2, "little") + b"\r\n"  # Python 3.14's magic number
        for name, data in (("lib/cache.bin", magic + bytes(12)), ("notes.txt", b"ab\r\nthe second line\n")):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_bytes(data)
            self.git("add", name)
        self.git("commit", "-q", "-m", "Add bytecode under another name, and a text file")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn("lib/cache.bin: generated bytecode", out)
        self.assertNotIn("notes.txt", out)

    def test_glob_characters_in_names(self):
        # As a glob pathspec, "[a].txt" also matches "a.txt": the line a.txt adds would be reported twice, once
        # under the wrong name.
        self.commit("a.txt", f"address {address(10, 6, 6, 6)}\n", "Add a")
        self.commit("[a].txt", "clean\n", "Add a bracketed name")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"a.txt: private-network address {address(10, 6, 6, 6)}", out)
        self.assertEqual(out.count("private-network address"), 1, out)

    def test_submodule_is_not_read(self):
        # A submodule's entry is a commit of another repository: there is no content here to sniff.
        self.git("update-index", "--add", "--cacheinfo", f"160000,{self.base},vendor/lib")
        self.git("commit", "-q", "-m", "Add a submodule")
        self.assertEqual(self.run_main(self.base)[0], 0)

    def test_submodule_whose_commit_is_absent(self):
        """A submodule's commit lives elsewhere, so this repository need not hold it: added, then updated."""
        absent, other = "1" * 40, "2" * 40
        self.git("update-index", "--add", "--cacheinfo", f"160000,{absent},linux")
        self.git("commit", "-q", "-m", "Add the kernel")
        self.assertEqual(self.run_main(self.base), (0, f"public text: OK ({self.base[:12]}..HEAD, 0 findings)\n"))
        added = self.git("rev-parse", "HEAD")
        self.git("update-index", "--cacheinfo", f"160000,{other},linux")
        self.git("commit", "-q", "-m", "Update the kernel")
        self.assertEqual(self.run_main(added)[0], 0)
        # Its name is still checked.
        named = "fw-" + mac(0x00, 0x1b, 0x21, 0x3a, 0x4b, 0x5c).replace(":", "-")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{absent},{named}")
        self.git("commit", "-q", "-m", "Add a submodule named after a device")
        code, out = self.run_main(added)
        self.assertEqual(code, 1, out)
        self.assertIn(f"file name {named}: universally administered MAC address", out)

    def test_wide_text_is_refused(self):
        """UTF-16 and UTF-32 text hides every shape from a UTF-8 reader, so it is refused, clean or not."""
        text = f"ip {address(10, 1, 1, 1)}\n"
        for name, data in (("utf16le.log", "\ufeff".encode("utf-16-le") + text.encode("utf-16-le")),
                           ("utf16be.log", "\ufeff".encode("utf-16-be") + text.encode("utf-16-be")),
                           ("utf32.log", "\ufeff".encode("utf-32-le") + text.encode("utf-32-le")),
                           ("utf32be.log", "\ufeff".encode("utf-32-be") + text.encode("utf-32-be")),
                           ("clean16.log", "\ufeffclean\n".encode("utf-16-le"))):
            (self.repo / name).write_bytes(data)
            self.git("add", name)
        self.git("commit", "-q", "-m", "Add logs a Windows shell wrote")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        for name, encoding in (("utf16le.log", "UTF-16"), ("utf16be.log", "UTF-16"), ("utf32.log", "UTF-32"),
                               ("utf32be.log", "UTF-32"), ("clean16.log", "UTF-16")):
            self.assertIn(f"{name}: {encoding} text (a byte-order mark), which this check cannot read: "
                          "convert it to UTF-8", out.splitlines())

    def test_name_that_is_not_utf8(self):
        """A name git stores in another encoding goes back to git intact: a finding, not a git error."""
        name = os.fsdecode(b"caf\xe9.txt")
        (self.repo / name).write_text(f"address {address(10, 3, 3, 3)}\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "Add a Latin-1 name")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"'caf\\udce9.txt': private-network address {address(10, 3, 3, 3)}", out)

    def test_deleted_file_passes(self):
        self.commit("old.txt", "clean\n", "Add old")
        base = self.git("rev-parse", "HEAD")
        self.git("rm", "-q", "old.txt")
        self.git("commit", "-q", "-m", "Remove old")
        self.assertEqual(self.run_main(base), (0, f"public text: OK ({base[:12]}..HEAD, 0 findings)\n"))

    def test_local_text_conversion_is_not_used(self):
        """A text conversion filter in this clone's configuration would rewrite the added lines before they are read."""
        self.git("config", "diff.hide.textconv", "true")  # prints nothing: every added line would vanish
        (self.repo / ".git" / "info" / "attributes").write_text("*.txt diff=hide\n")
        self.commit("a.txt", f"address {address(10, 4, 4, 4)}\n", "Add a")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"a.txt: private-network address {address(10, 4, 4, 4)}", out)

    def test_local_signature_display_is_not_used(self):
        """log.showSignature in this clone's configuration adds a verifier's output to what git log prints."""
        verifier = Path(self.tmp.name, "verifier")
        verifier.write_text("#!/bin/sh\necho 'gpg: Good signature from a verifier' >&2\n")
        verifier.chmod(0o755)
        self.git("config", "log.showSignature", "true")
        self.git("config", "gpg.program", str(verifier))
        tree = self.git("rev-parse", "HEAD^{tree}")
        signed = (f"tree {tree}\nparent {self.base}\nauthor t <t@example.invalid> 1700000000 +0000\n"
                  "committer t <t@example.invalid> 1700000000 +0000\n"
                  "gpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n -----END PGP SIGNATURE-----\n\n"
                  f"A signed commit\nfrom {HOME}alice\n")
        commit = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=self.repo, env=self.env,
                                input=signed, text=True, capture_output=True, check=True).stdout.strip()
        # The control: this clone's git log prints the verifier's line ahead of the commit's own fields.
        self.assertIn("gpg: Good signature from a verifier", self.git("log", "--format=%H", f"{self.base}..{commit}"))
        shown = commit[:12]
        self.assertEqual(self.run_main(self.base, commit), (1, f"commit {shown}: home directory path {HOME}alice\n"
                                                                f"commit {shown}: the message has 2 lines; one line, "
                                                                "no trailers\n"
                                                                f"public text: FAIL ({self.base[:12]}..{shown}, "
                                                                "2 findings)\n"))

    def test_renamed_file_counts_as_added(self):
        self.commit("old.txt", f"address {address(10, 7, 7, 7)}\n", "Add old")
        base = self.git("rev-parse", "HEAD")
        self.git("mv", "old.txt", "new.txt")
        self.git("commit", "-q", "-m", "Rename old")
        code, out = self.run_main(base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"new.txt: private-network address {address(10, 7, 7, 7)}", out)

    def test_rename_to_a_refused_name(self):
        self.commit("cache.txt", "x\n", "Add a cache")
        self.commit("hosts.txt", "y\n", "Add a host list")
        base = self.git("rev-parse", "HEAD")
        self.git("mv", "cache.txt", "cache.pyc")
        self.git("mv", "hosts.txt", f"{address(10, 3, 4, 5)}.txt")
        self.git("commit", "-q", "-m", "Rename both")
        code, out = self.run_main(base)
        self.assertEqual(code, 1, out)
        self.assertIn("cache.pyc: generated bytecode", out)
        self.assertIn(f"file name {address(10, 3, 4, 5)}.txt: private-network address", out)

    def test_file_names_and_commit_messages_are_scanned(self):
        self.commit(f"hosts/{address(10, 3, 3, 3)}.txt", "x\n", f"Add the notes of {HOME}alice")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"file name hosts/{address(10, 3, 3, 3)}.txt: private-network address", out)
        # Once, as a name: the diff header that repeats it is not an added line.
        self.assertEqual(out.count("private-network address"), 1, out)
        self.assertRegex(out, f"commit [0-9a-f]{{12}}: home directory path {HOME}alice")

    def test_merge_message_is_scanned(self):
        self.git("checkout", "-q", "-b", "topic")
        self.commit("t", "t\n", "Topic change")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "topic", "-m", f"Merge {HOME}alice/topic")
        code, out = self.run_main(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn("home directory path", out)

    def test_base_that_moved_after_the_fork(self):
        # The fork point already holds a private line, which the base then removes; the change edits the same
        # file elsewhere. Only BASE...HEAD (from the fork point) leaves the line out; BASE..HEAD would show it
        # as added by this change.
        self.commit("old", f"address {address(10, 4, 4, 4)}\nkeep\n", "Add old")
        self.git("checkout", "-q", "-b", "topic")
        self.commit("old", f"address {address(10, 4, 4, 4)}\nkeep\ntopic line\n", "Topic change")
        self.git("checkout", "-q", "main")
        self.commit("old", "keep\n", "Drop the address")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "topic")
        self.assertEqual(self.run_main(base)[0], 0)


if __name__ == "__main__":
    unittest.main()
