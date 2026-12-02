#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for check_defconfigs.sh and run_host_tests.sh, each run on a copy in a disposable repository.

Run from the repository root: python3 -m unittest discover -s tools -p 'test_*.py'
Needs git (2.28 or later, for init -b), bash, sh, make and python3. No network and no Buildroot: a stub
Makefile stands in for Buildroot's defconfig target and writes the resolved .config each case prepares.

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
# Stands in for Buildroot's defconfig target: copies the .config the test prepared for this defconfig.
%_defconfig:
\t@mkdir -p $(O) && cp $(CURDIR)/canned/$@ $(O)/.config
"""
STUB_CONFIG_IN = """\
config BR2_KNOWN_ON
\tbool "known, enabled"

config BR2_KNOWN_OFF
\tbool "known, disabled"

menuconfig BR2_HIDDEN
\tbool "known, hidden by an unmet dependency"
\tdepends on BR2_KNOWN_OFF

config BR2_SELECTED
\tbool "known, selected by another option"
"""
STUB_LEGACY = """\
config BR2_SKIP_LEGACY
\tbool "Disable the legacy config options"

menu "Legacy config options"

config BR2_RENAMED_OLD
\tbool "an option renamed to BR2_KNOWN_ON"
\tselect BR2_LEGACY

endmenu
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
        (self.repo / "br2-external" / "Config.in").write_text('config BR2_EXTERNAL_OPTION\n\tbool "external"\n')
        self.buildroot = Path(self.tmp.name, "buildroot")
        (self.buildroot / "canned").mkdir(parents=True)
        (self.buildroot / "Makefile").write_text(STUB_MAKEFILE)
        (self.buildroot / "Config.in").write_text(STUB_CONFIG_IN)
        (self.buildroot / "Config.in.legacy").write_text(STUB_LEGACY)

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
        defconfig = ("BR2_KNOWN_ON=y\n# BR2_KNOWN_OFF is not set\n# BR2_HIDDEN is not set\n"
                     "# BR2_SKIP_LEGACY is not set\n# BR2_EXTERNAL_OPTION is not set\n")
        code, out = self.check(defconfig, "BR2_KNOWN_ON=y\n# BR2_KNOWN_OFF is not set\n")
        self.assertEqual(code, 0, out)
        self.assertIn("test_defconfig: OK (5 lines resolved)", out)

    def test_dropped_value(self):
        code, out = self.check("BR2_KNOWN_ON=y\nBR2_UNKNOWN=y\n", "BR2_KNOWN_ON=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("dropped: BR2_UNKNOWN=y (not in the resolved .config)", out)

    def test_unset_overridden(self):
        code, out = self.check("# BR2_SELECTED is not set\n", "BR2_SELECTED=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("dropped: # BR2_SELECTED is not set (BR2_SELECTED is set: a select or a default overrides it)",
                      out)

    def test_unset_unknown(self):
        code, out = self.check("# BR2_NO_SUCH_OPTION is not set\n", "")
        self.assertEqual(code, 1, out)
        self.assertIn("dropped: # BR2_NO_SUCH_OPTION is not set (BR2_NO_SUCH_OPTION is not a current Kconfig option)",
                      out)

    def test_unset_legacy(self):
        code, out = self.check("# BR2_RENAMED_OLD is not set\n", "")
        self.assertEqual(code, 1, out)
        self.assertIn("(BR2_RENAMED_OLD is not a current Kconfig option)", out)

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
BASH_SHEBANGS = ("#!/bin/bash", "#!/usr/bin/bash", "#!/usr/bin/env bash", "#!/usr/bin/env -S bash -e")
SH_SHEBANGS = ("#!/bin/sh", "#!/usr/bin/sh", "#!/bin/sh -e", "#! /bin/sh", "#!/bin/busybox sh", "#!/usr/bin/dash",
               "#!/bin/ash")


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
            parser = "bash -n" if shebang in BASH_SHEBANGS else "sh -n"
            with self.subTest(shebang=shebang):
                self.assertIn(f"shell syntax: {path} ({parser})", out)

    def test_unparsed_shell_fails(self):
        (self.repo / "run.zsh").write_text("#!/usr/bin/zsh\ntrue\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("shell syntax: run.zsh (no parser here for zsh)", out)

    def test_python_syntax(self):
        (self.repo / "tool").write_text("#!/usr/bin/env -S python3 -I\ndef broken(:\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("python syntax: tool:2:", out)

    def test_other_programs_are_not_shell(self):
        (self.repo / "report.pl").write_text("#!/usr/bin/perl\nif then\n")
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
