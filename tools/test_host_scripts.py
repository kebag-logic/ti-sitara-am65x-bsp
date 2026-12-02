#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for check_defconfigs.sh and run_host_tests.sh, each run on a copy in a disposable repository.

Run this suite alone with the standard library only: cd tools && python3 -m unittest test_host_scripts
(tools/run_host_tests.sh runs it with the other host suites). It exits 0 when every test passes and 1 otherwise.
Needs git (2.28 or later, for init -b), bash, sh, file, make and python3. No network and no Buildroot: a stub
Makefile stands in for Buildroot's Kconfig. Its defconfig target writes the resolved .config each case
prepares; its olddefconfig target sets BR2_LEGACY when the legacy option BR2_RENAMED_OLD is set.

Requirements WF-2 and WF-8 of pull request #34, the scope record of both scripts.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

STUB_MAKEFILE = """\
# Stands in for Buildroot's Kconfig. A defconfig target copies the .config the test prepared for it;
# olddefconfig selects BR2_LEGACY, as Buildroot's legacy options do, when BR2_RENAMED_OLD is set.
%_defconfig:
\t@mkdir -p $(O) && cp $(CURDIR)/canned/$@ $(O)/.config
olddefconfig:
\t@if grep -qx BR2_RENAMED_OLD=y $(O)/.config; then echo BR2_LEGACY=y >>$(O)/.config; fi
"""


def repository(tmp: str, script: str) -> Path:
    """A fresh git repository holding a copy of tools/<script>."""
    root = Path(tmp, "repo")
    (root / "tools").mkdir(parents=True)
    shutil.copy2(TOOLS / script, root / "tools" / script)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, env={**os.environ, **GIT_ENV}, check=True)
    return root


def run(args: list[str], cwd: Path, **env: str) -> tuple[int, str]:
    result = subprocess.run(args, cwd=cwd, env={**os.environ, **GIT_ENV, **env}, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    return result.returncode, result.stdout


class Defconfigs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = repository(self.tmp.name, "check_defconfigs.sh")
        (self.repo / "br2-external" / "configs").mkdir(parents=True)
        self.buildroot = Path(self.tmp.name, "buildroot")
        (self.buildroot / "canned").mkdir(parents=True)
        (self.buildroot / "Makefile").write_text(STUB_MAKEFILE)
        (self.buildroot / "Config.in").write_text("# The script reads no Kconfig file; it checks this one exists.\n")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, defconfig: str, resolved: str | None, *args: str, **env: str) -> tuple[int, str]:
        """Run the script on one defconfig whose resolved .config is `resolved` (None: make fails)."""
        (self.repo / "br2-external" / "configs" / "test_defconfig").write_text(defconfig)
        if resolved is not None:
            (self.buildroot / "canned" / "test_defconfig").write_text(resolved)
        argv = list(args) if args else [str(Path(self.tmp.name, "work"))]
        return run(["bash", "tools/check_defconfigs.sh", *argv], self.repo,
                   **{"BUILDROOT": str(self.buildroot), **env})

    def test_every_line_resolved(self):
        defconfig = "BR2_KNOWN_ON=y\n# BR2_KNOWN_OFF is not set\n# BR2_OTHER_OFF is not set\n"
        code, out = self.check(defconfig, defconfig + "BR2_DEFAULT_ON=y\n")
        self.assertEqual(code, 0, out)
        self.assertIn("test_defconfig: OK (3 lines resolved)", out)
        # The probes set each unset option in turn; the resolved .config is put back afterwards.
        resolved = Path(self.tmp.name, "work", "out", "test_defconfig")
        self.assertEqual((resolved / ".config").read_text(), defconfig + "BR2_DEFAULT_ON=y\n")

    def test_dropped_value(self):
        code, out = self.check("BR2_KNOWN_ON=y\nBR2_UNKNOWN=y\n", "BR2_KNOWN_ON=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("test_defconfig: FAIL (1 findings in 2 lines)", out)
        self.assertIn("dropped: BR2_UNKNOWN=y (not in the resolved .config)", out)

    def test_last_line_without_newline(self):
        code, out = self.check("BR2_KNOWN_ON=y\nBR2_UNKNOWN=y", "BR2_KNOWN_ON=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("test_defconfig: FAIL (1 findings in 2 lines)", out)
        self.assertIn("dropped: BR2_UNKNOWN=y (not in the resolved .config)", out)

    def test_comments_and_blank_lines_are_not_settings(self):
        code, out = self.check("# Board options\n\nBR2_KNOWN_ON=y\n#\n\n", "BR2_KNOWN_ON=y\n")
        self.assertEqual(code, 0, out)
        self.assertIn("test_defconfig: OK (1 lines resolved)", out)

    def test_unset_overridden_by_a_value(self):
        for value in ('BR2_TEXT="x"', "BR2_NUMBER=5"):
            symbol = value.split("=")[0]
            with self.subTest(value=value):
                code, out = self.check(f"# {symbol} is not set\n", value + "\n")
                self.assertEqual(code, 1, out)
                self.assertIn(f"dropped: # {symbol} is not set ({symbol} is set: a select or a default overrides it)",
                              out)

    def test_unset_overridden(self):
        code, out = self.check("# BR2_SELECTED is not set\n", "BR2_SELECTED=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("dropped: # BR2_SELECTED is not set (BR2_SELECTED is set: a select or a default overrides it)",
                      out)

    def test_unset_unknown_or_hidden(self):
        # Kconfig writes no line for either: an unknown option, or a known one an unmet dependency hides.
        for symbol in ("BR2_NO_SUCH_OPTION", "BR2_HIDDEN"):
            with self.subTest(symbol=symbol):
                code, out = self.check(f"# {symbol} is not set\n", "BR2_KNOWN_ON=y\n")
                self.assertEqual(code, 1, out)
                self.assertIn(f"dropped: # {symbol} is not set (no line for {symbol}: unknown, hidden by a "
                              "dependency, or no prompt)", out)

    def test_unset_legacy(self):
        code, out = self.check("# BR2_RENAMED_OLD is not set\n", "# BR2_RENAMED_OLD is not set\n")
        self.assertEqual(code, 1, out)
        self.assertIn("legacy: # BR2_RENAMED_OLD is not set (BR2_RENAMED_OLD is a removed or renamed option: it "
                      "selects BR2_LEGACY)", out)

    def test_legacy_enabled(self):
        code, out = self.check("BR2_RENAMED_OLD=y\n", "BR2_RENAMED_OLD=y\nBR2_LEGACY=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("legacy: the resolved .config sets BR2_LEGACY: a line enables a removed or renamed option", out)

    def test_make_failure(self):
        code, out = self.check("BR2_KNOWN_ON=y\n", None)
        self.assertEqual(code, 1, out)
        self.assertIn("test_defconfig: make failed", out)

    def test_no_defconfigs(self):
        code, out = run(["bash", "tools/check_defconfigs.sh", str(Path(self.tmp.name, "work"))], self.repo,
                        BUILDROOT="/nonexistent")
        self.assertEqual((code, out), (1, "defconfigs: FAIL (no br2-external/configs/*_defconfig)\n"))

    def test_usage_errors(self):
        self.assertEqual(run(["bash", "tools/check_defconfigs.sh"], self.repo)[0], 2)
        code, out = self.check("BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n", BUILDROOT=self.tmp.name)
        self.assertEqual(code, 2, out)
        self.assertIn("is not a Buildroot tree", out)


GOOD, BAD = "true\n", "if then\n"
# env with options, option arguments and settings, a setting holding a path, and a CRLF line end.
BASH_SHEBANGS = ("#!/bin/bash", "#!/usr/bin/bash", "#!/usr/bin/env bash", "#!/usr/bin/env -S bash -e",
                 "#!/usr/bin/env -S MARK=/tmp bash", "#!/usr/bin/env -S -u MARK bash", "#!/usr/bin/env -S -C /tmp bash",
                 "#!/usr/bin/env -S --chdir=/tmp bash", "#!/usr/bin/env -u PAGER bash", "#!/bin/bash\r")
SH_SHEBANGS = ("#!/bin/sh", "#!/usr/bin/sh", "#!/bin/sh -e", "#! /bin/sh", "#!/bin/busybox sh", "#!/usr/bin/dash",
               "#!/bin/ash", "#!/usr/bin/env -C / sh", "#!/usr/bin/env -S PATH=/usr/bin:/bin sh", "#!/bin/sh\r")
OTHER_SHELLS = ("ksh", "mksh", "zsh", "csh", "tcsh", "fish", "rbash", "posh")


class HostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = repository(self.tmp.name, "run_host_tests.sh")
        (self.repo / "tools" / "test_ok.py").write_text("import unittest\n\n\nclass Ok(unittest.TestCase):\n"
                                                        "    def test_ok(self):\n        pass\n")

    def tearDown(self):
        self.tmp.cleanup()

    def scripts(self, body: str) -> dict[str, str]:
        """One tracked script per shebang, each holding `body`; returns path -> shebang."""
        paths = {}
        for number, shebang in enumerate(BASH_SHEBANGS + SH_SHEBANGS):
            path = f"scripts/s{number}"
            (self.repo / "scripts").mkdir(exist_ok=True)
            (self.repo / path).write_text(f"{shebang}\n{body}")
            paths[path] = shebang
        return paths

    def host_tests(self) -> tuple[int, str]:
        run(["git", "add", "-A"], self.repo)
        return run(["bash", "tools/run_host_tests.sh"], self.repo)

    def test_every_shebang_form_is_parsed(self):
        self.scripts(GOOD)
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)
        self.assertIn(f"shell syntax: {len(BASH_SHEBANGS) + 1} bash and {len(SH_SHEBANGS)} sh scripts", out)
        self.assertIn("host tests: OK (0 failed)", out)

    def test_every_shebang_form_fails_on_bad_syntax(self):
        paths = self.scripts(BAD)
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for path, shebang in paths.items():
            parsers = ("bash -n",) if shebang in BASH_SHEBANGS else ("sh -n", "bash --posix -n")
            for parser in parsers:
                with self.subTest(shebang=shebang, parser=parser):
                    self.assertIn(f"shell syntax: {path} ({parser})", out)

    def test_sh_name_without_shebang(self):
        (self.repo / "good.sh").write_text("echo > /dev/null\n")
        (self.repo / "bad.sh").write_text(BAD)
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("shell syntax: 1 bash and 2 sh scripts", out)
        self.assertIn("shell syntax: bad.sh (sh -n)", out)
        self.assertIn("shell syntax: bad.sh (bash --posix -n)", out)
        self.assertNotIn("good.sh", out)

    def test_sh_name_with_another_program(self):
        (self.repo / "report.sh").write_text("#!/usr/bin/perl\nprint 1;\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("shell syntax: report.sh (named .sh, but its shebang names no shell parsed here)", out)

    def test_unparsed_shells_fail(self):
        for shell in OTHER_SHELLS:
            (self.repo / f"run-{shell}").write_text(f"#!/bin/{shell}\ntrue\n")
        (self.repo / "run-env").write_text("#!/usr/bin/env -S LANG=C zsh -f\ntrue\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for shell in OTHER_SHELLS:
            with self.subTest(shell=shell):
                self.assertIn(f"shell syntax: run-{shell} (no parser here for {shell})", out)
        self.assertIn("shell syntax: run-env (no parser here for zsh)", out)

    def test_file_calls_it_a_shell_script(self):
        # libmagic lists Neil Brown's ae among shell interpreters; no word of its shebang ends in sh.
        (self.repo / "edit").write_text("#!/usr/local/bin/ae\ntrue\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("shell syntax: edit (file(1) calls it a shell script, but its first line names no shell parsed "
                      "here)", out)

    def test_python_syntax(self):
        for name, shebang in (("tool", "#!/usr/bin/env -S python3 -I"), ("tool312", "#!/usr/bin/python3.12"),
                              ("tool-any", "#!/usr/bin/python")):
            (self.repo / name).write_text(f"{shebang}\ndef broken(:\n")
        (self.repo / "lib.py").write_text("def broken(:\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for line in ("python syntax: tool:2:", "python syntax: tool312:2:", "python syntax: tool-any:2:",
                     "python syntax: lib.py:1:"):
            self.assertIn(line, out)

    def test_other_programs_are_not_shell(self):
        (self.repo / "report.pl").write_text("#!/usr/bin/perl\nif then\n")
        (self.repo / "notes.txt").write_text("if then\n")
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)

    def test_no_unit_tests(self):
        (self.repo / "tools" / "test_ok.py").unlink()
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)
        self.assertIn("unit tests: none (no tools/test_*.py besides the documentation checkers')", out)
        self.assertNotIn("Traceback", out)

    def test_documentation_tests_are_left_to_docs(self):
        (self.repo / "tools" / "test_doc_checks.py").write_text("raise SystemExit('needs markdown-it-py')\n")
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)
        self.assertIn("Ran 1 test", out)

    def test_missing_file_tool(self):
        # A PATH with every program the script calls but file(1).
        bin_dir = Path(self.tmp.name, "bin")
        bin_dir.mkdir()
        for program in ("git", "bash", "sh", "head", "tr", "readlink", "dirname", "basename", "python3"):
            (bin_dir / program).symlink_to(shutil.which(program))
        run(["git", "add", "-A"], self.repo)
        code, out = run(["bash", "tools/run_host_tests.sh"], self.repo, PATH=str(bin_dir))
        self.assertEqual((code, out), (1, "host tests: FAIL (file(1) is missing: install the file package)\n"))


if __name__ == "__main__":
    unittest.main()
