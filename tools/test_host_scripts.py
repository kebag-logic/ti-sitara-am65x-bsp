#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for check_defconfigs.sh, run_host_tests.sh and check_syntax.py, run on copies in disposable repositories.

Run this suite alone with the standard library only: cd tools && python3 -m unittest test_host_scripts
(tools/run_host_tests.sh runs it with the other host suites). It exits 0 when every test passes and 1 otherwise.
Needs git (2.28 or later, for init -b), bash, sh, make and python3. No network and no Buildroot: a stub
Makefile stands in for Buildroot's Kconfig. Its defconfig target writes the resolved .config each case
prepares; its olddefconfig target sets BR2_LEGACY when the legacy option BR2_RENAMED_OLD is set, and fails
when BR2_PROBE_FAILS is set. The clone tests clone a local repository, never the network.

Requirements WF-2 and WF-8 of pull request #34, the scope record of the three scripts.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import check_syntax  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

STUB_MAKEFILE = """\
# Stands in for Buildroot's Kconfig. A defconfig target copies the .config the test prepared for it;
# olddefconfig selects BR2_LEGACY, as Buildroot's legacy options do, when BR2_RENAMED_OLD is set.
%_defconfig:
\t@mkdir -p $(O) && cp $(CURDIR)/canned/$@ $(O)/.config
olddefconfig:
\t@if grep -qx BR2_PROBE_FAILS=y $(O)/.config; then echo "olddefconfig: cannot resolve" >&2; exit 3; fi
\t@if grep -qx BR2_RENAMED_OLD=y $(O)/.config; then echo BR2_LEGACY=y >>$(O)/.config; fi
"""
FETCH_SH = """BUILDROOT_REPO={url}
git clone -b 2026.05 $BUILDROOT_REPO $BUILDROOT_PATH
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
        self.assertIn("test_defconfig: FAIL (2 lines; findings: 1)", out)
        self.assertIn("dropped: BR2_UNKNOWN=y (not in the resolved .config)", out)

    def test_last_line_without_newline(self):
        code, out = self.check("BR2_KNOWN_ON=y\nBR2_UNKNOWN=y", "BR2_KNOWN_ON=y\n")
        self.assertEqual(code, 1, out)
        self.assertIn("test_defconfig: FAIL (2 lines; findings: 1)", out)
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

    def test_probe_failure(self):
        """make olddefconfig failing on a probe, after the defconfig resolved: a finding, not a pass."""
        defconfig = "# BR2_PROBE_FAILS is not set\n"
        code, out = self.check(defconfig, defconfig)
        self.assertEqual(code, 1, out)
        self.assertIn("probe: make olddefconfig failed with BR2_PROBE_FAILS=y", out)

    def test_failed_inspection(self):
        """A grep that cannot read a resolved .config (status 2) is not "no match": at each grep, the run fails
        with one line naming the file and grep's first line (or its status, when it printed nothing); it never
        reads as no match."""
        work = Path(self.tmp.name, "work")
        resolved, probed = work / "out" / "test_defconfig.config", work / "out" / "test_defconfig" / ".config"
        fake = Path(self.tmp.name, "fault-bin")
        fake.mkdir()
        # FAIL_SAYS: what the failing grep prints, one line (the usual), two lines, or nothing.
        (fake / "grep").write_text('#!/bin/bash\ncase "$*" in *"$FAIL_PATTERN"*)\n'
                                   '    [ "${@: -1}" != "$FAIL_FILE" ] || { printf "$FAIL_SAYS" >&2; exit 2; } ;;\n'
                                   f'esac\nexec {shutil.which("grep")} "$@"\n')
        (fake / "grep").chmod(0o755)
        legacy = "BR2_RENAMED_OLD=y\nBR2_LEGACY=y\n"
        unset = "# BR2_RENAMED_OLD is not set\n"
        for what, defconfig, canned, pattern, file in (
                ("a set line", "BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y", resolved),
                ("an unset line", "# BR2_KNOWN_OFF is not set\n", "# BR2_KNOWN_OFF is not set\n", "is not set",
                 resolved),
                ("an unset line's value", "# BR2_SELECTED is not set\n", "BR2_SELECTED=y\n", "^BR2_SELECTED=",
                 resolved),
                ("BR2_LEGACY", "BR2_RENAMED_OLD=y\n", legacy, "BR2_LEGACY=y", resolved),
                ("BR2_LEGACY after a probe", unset, unset, "BR2_LEGACY=y", probed)):
            for says, shown in (("grep: injected\\n", "grep: injected"),
                                ("grep: injected\\nsecond line\\n", "grep: injected"),
                                ("", "grep exit status 2")):
                with self.subTest(what, says=says):
                    code, out = self.check(defconfig, canned, PATH=f"{fake}:{os.environ['PATH']}",
                                           FAIL_PATTERN=pattern, FAIL_FILE=str(file), FAIL_SAYS=says)
                    self.assertEqual(code, 1, out)
                    self.assertEqual(out.splitlines()[-1], f"defconfigs: FAIL (cannot inspect {file}: {shown})")
                    self.assertNotIn("second line", out)
                    self.assertNotIn("test_defconfig:", out)

    def test_a_defconfig_that_cannot_be_read(self):
        """A defconfig that is a directory, or a file that cannot be read, is that defconfig's failure, with one
        line naming it: Kconfig would resolve it as a default configuration, and read alone sees an empty file."""
        configs = self.repo / "br2-external" / "configs"
        (configs / "a_defconfig").write_text("BR2_KNOWN_ON=y\n")
        (self.buildroot / "canned" / "a_defconfig").write_text("BR2_KNOWN_ON=y\n")
        (configs / "b_defconfig").mkdir()
        (configs / "b_defconfig" / "notes").write_text("BR2_UNKNOWN=y\n")
        (self.buildroot / "canned" / "b_defconfig").write_text("BR2_KNOWN_ON=y\n")
        code, out = run(["bash", "tools/check_defconfigs.sh", str(Path(self.tmp.name, "work"))], self.repo,
                        BUILDROOT=str(self.buildroot))
        self.assertEqual(code, 1, out)
        self.assertIn("a_defconfig: OK (1 lines resolved)", out.splitlines())
        self.assertIn("b_defconfig: FAIL (cannot read it: not a regular file)", out.splitlines())
        self.assertEqual(out.splitlines()[-1], "defconfigs: FAIL (2 defconfigs, 1 failed)")
        if os.geteuid() != 0:  # root reads a file whatever its mode
            (configs / "b_defconfig" / "notes").unlink()
            (configs / "b_defconfig").rmdir()
            (configs / "b_defconfig").write_text("BR2_KNOWN_ON=y\n")
            (configs / "b_defconfig").chmod(0)
            code, out = run(["bash", "tools/check_defconfigs.sh", str(Path(self.tmp.name, "work"))], self.repo,
                            BUILDROOT=str(self.buildroot))
            self.assertEqual(code, 1, out)
            self.assertIn("b_defconfig: FAIL (cannot read it: not readable)", out.splitlines())

    @unittest.skipIf(os.geteuid() == 0, "root writes a directory whatever its mode")
    def test_a_copy_that_fails_exits_2(self):
        """WORK_DIR's output directory that cannot be written: the copy of the defconfig fails, which is the
        environment's failure, exit 2 with one line, not the defconfig's."""
        out_dir = Path(self.tmp.name, "work", "out")
        out_dir.mkdir(parents=True)
        out_dir.chmod(0o555)
        try:
            code, out = self.check("BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n")
        finally:
            out_dir.chmod(0o755)
        self.assertEqual(code, 2, out)
        self.assertEqual(out.splitlines()[-1].split(": cp: ")[0],
                         f"defconfigs: cannot copy {self.repo}/br2-external/configs/test_defconfig to "
                         f"{out_dir}/test_defconfig.lines")
        self.assertNotIn("test_defconfig: ", out)

    def test_work_dir_that_cannot_be_made(self):
        """A WORK_DIR below a regular file: exit 2, the environment's status, with one defconfigs line."""
        blocker = Path(self.tmp.name, "a-file")
        blocker.write_text("")
        code, out = self.check("BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n", str(blocker / "work"))
        self.assertEqual(code, 2, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertTrue(out.startswith(f"defconfigs: cannot use WORK_DIR {blocker / 'work'}: mkdir: "), out)

    def test_malformed_symbol(self):
        """A "# X is not set" line whose X is not a Kconfig symbol is that line's finding, never grep's pattern: the
        next defconfig is still checked."""
        configs = self.repo / "br2-external" / "configs"
        for line in ("# BR2_[ is not set", "# BR2.KNOWN_ON is not set", "# BR2_* is not set"):
            with self.subTest(line=line):
                (configs / "a_defconfig").write_text(line + "\n")
                (self.buildroot / "canned" / "a_defconfig").write_text("BR2_KNOWN_ON=y\n")
                code, out = self.check("BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n")
                self.assertEqual(code, 1, out)
                symbol = line.split()[1]
                self.assertIn(f"  malformed: {line} ({symbol} is not a Kconfig symbol)", out.splitlines())
                self.assertIn("test_defconfig: OK (1 lines resolved)", out.splitlines())
                self.assertNotIn("cannot inspect", out)

    def test_failed_pin_read(self):
        """A sed that fails reading fetch.sh, whatever it printed first, stops the run with exit 2 and one line,
        before any clone. With BUILDROOT given, fetch.sh is not read, and the report says so."""
        source = self.clone_source("2026.05")
        (self.repo / "fetch.sh").write_text(FETCH_SH.format(url=source.as_uri()))
        (self.repo / "br2-external" / "configs" / "test_defconfig").write_text("BR2_KNOWN_ON=y\n")
        fake = Path(self.tmp.name, "fault-bin")
        fake.mkdir()
        for printed in ("all", "none"):
            with self.subTest(printed=printed):
                body = f'{shutil.which("sed")} "$@"\n' if printed == "all" else ""
                (fake / "sed").write_text(f"#!/bin/bash\n{body}echo 'sed: injected' >&2\nexit 2\n")
                (fake / "sed").chmod(0o755)
                code, out = run(["bash", "tools/check_defconfigs.sh", str(Path(self.tmp.name, "work"))], self.repo,
                                PATH=f"{fake}:{os.environ['PATH']}")
                self.assertEqual((code, out), (2, "defconfigs: cannot read fetch.sh: sed: injected\n"))
        (self.repo / "fetch.sh").unlink()
        code, out = self.check("BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n")
        self.assertEqual(code, 0, out)
        self.assertIn("; fetch.sh not read: BUILDROOT is given", out)

    def test_an_undecided_failure_exits_2(self):
        """A command whose failure nothing decides (here, a write to a full standard output) stops the run with
        exit 2 and one defconfigs line on stderr, never a verdict."""
        (self.repo / "br2-external" / "configs" / "test_defconfig").write_text("BR2_KNOWN_ON=y\n")
        (self.buildroot / "canned" / "test_defconfig").write_text("BR2_KNOWN_ON=y\n")
        with open("/dev/full", "w") as full:
            result = subprocess.run(["bash", "tools/check_defconfigs.sh", str(Path(self.tmp.name, "work"))],
                                    cwd=self.repo, env={**os.environ, **GIT_ENV, "BUILDROOT": str(self.buildroot)},
                                    stdout=full, stderr=subprocess.PIPE, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertRegex(result.stderr.splitlines()[-1],
                         r'^defconfigs: cannot continue: "echo .*" failed \(exit status 1, line \d+\)$')

    def clone_source(self, tag: str) -> Path:
        """A local git repository holding the stub Buildroot, tagged as this release."""
        source = Path(self.tmp.name, "source")
        shutil.copytree(self.buildroot, source)
        for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "stub"],
                     ["tag", tag]):
            subprocess.run(["git", *args], cwd=source, env={**os.environ, **GIT_ENV}, check=True)
        return source

    def test_clone(self):
        """No BUILDROOT: the release fetch.sh pins is cloned into WORK_DIR, and a clone there is reused."""
        defconfig = "BR2_KNOWN_ON=y\n"
        (self.buildroot / "canned" / "test_defconfig").write_text(defconfig)
        source = self.clone_source("2026.05")
        (self.repo / "fetch.sh").write_text(FETCH_SH.format(url=source.as_uri()))
        (self.repo / "br2-external" / "configs" / "test_defconfig").write_text(defconfig)
        work = Path(self.tmp.name, "work")
        for attempt in ("clone", "reuse"):
            with self.subTest(attempt):
                code, out = run(["bash", "tools/check_defconfigs.sh", str(work)], self.repo)
                self.assertEqual(code, 0, out)
                self.assertIn("defconfigs: Buildroot 2026.05; fetch.sh pins 2026.05", out)
        self.assertNotIn("cloning", out)

    def test_clone_failure(self):
        (self.repo / "fetch.sh").write_text(FETCH_SH.format(url=Path(self.tmp.name, "absent").as_uri()))
        (self.repo / "br2-external" / "configs" / "test_defconfig").write_text("BR2_KNOWN_ON=y\n")
        code, out = run(["bash", "tools/check_defconfigs.sh", str(Path(self.tmp.name, "work"))], self.repo)
        self.assertEqual(code, 2, out)
        self.assertEqual(out.splitlines()[0], "defconfigs: cloning Buildroot 2026.05")
        self.assertTrue(out.splitlines()[1].startswith("defconfigs: cannot clone Buildroot 2026.05 from file:"), out)
        self.assertEqual(len(out.splitlines()), 2, out)

    def test_reused_clone_at_another_release(self):
        source = self.clone_source("2025.02")
        (self.repo / "fetch.sh").write_text(FETCH_SH.format(url=source.as_uri()))
        (self.repo / "br2-external" / "configs" / "test_defconfig").write_text("BR2_KNOWN_ON=y\n")
        work = Path(self.tmp.name, "work")
        work.mkdir()
        shutil.copytree(source, work / "buildroot-2026.05")  # as an earlier run, or another release, left it
        code, out = run(["bash", "tools/check_defconfigs.sh", str(work)], self.repo)
        self.assertEqual(code, 2, out)
        self.assertEqual(out, f"defconfigs: {work}/buildroot-2026.05 is at 2025.02, but fetch.sh pins 2026.05: "
                              "remove it to clone again\n")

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
        self.assertEqual(run(["bash", "tools/check_defconfigs.sh", ""], self.repo),
                         (2, "usage: tools/check_defconfigs.sh WORK_DIR\n"))
        code, out = self.check("BR2_KNOWN_ON=y\n", "BR2_KNOWN_ON=y\n", BUILDROOT=self.tmp.name)
        self.assertEqual(code, 2, out)
        self.assertIn("is not a Buildroot tree", out)


GOOD, BAD = "true\n", "if then\n"
TABLE = {"#!/bin/sh": "sh", "#!/usr/bin/env sh": "sh", "#!/bin/bash": "bash", "#!/usr/bin/env bash": "bash"}
# Shebangs outside the table: options, settings, paths, other shells, a CR line end. Each fails by name. With
# the first four, a pattern over the line would pick a parser the kernel does not run.
UNLISTED = ("#!/usr/bin/env -S MARK=bash sh", "#!/usr/bin/env -S -u bash sh", "#!/usr/bin/env -S -C /tmp/bash sh",
            "#!/usr/bin/env -S MARK=sh python3", "#!/usr/bin/bash", "#!/usr/bin/env -S bash -e",
            "#!/usr/bin/env -u PAGER bash", "#!/bin/bash\r", "#!/bin/sh\r", "#!/usr/bin/sh", "#!/bin/sh -e",
            "#! /bin/sh", "#!/bin/busybox sh", "#!/usr/bin/dash", "#!/bin/ash", "#!/bin/ksh", "#!/bin/zsh",
            "#!/bin/rbash", "#!/bin/bash5", "#!/usr/bin/shx", "#!/usr/local/bin/ae", "#!/usr/bin/python3.12",
            "#!/usr/bin/python", "#!/usr/bin/env -S python3 -I", "#!/usr/bin/perl")


class HostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = repository(self.tmp.name, "run_host_tests.sh")
        shutil.copy2(TOOLS / "check_syntax.py", self.repo / "tools")
        (self.repo / "tools" / "test_ok.py").write_text("import unittest\n\n\nclass Ok(unittest.TestCase):\n"
                                                        "    def test_ok(self):\n        pass\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path: str, data: str | bytes) -> None:
        (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).write_bytes(data.encode() if isinstance(data, str) else data)

    def scripts(self, body: str) -> dict[str, str]:
        """One tracked script per table shebang, each holding `body`; returns path -> shebang."""
        paths = {}
        for number, shebang in enumerate(TABLE):
            self.write(f"scripts/s{number}", f"{shebang}\n{body}")
            paths[f"scripts/s{number}"] = shebang
        return paths

    def host_tests(self, **env: str) -> tuple[int, str]:
        run(["git", "add", "-A"], self.repo)
        return run(["bash", "tools/run_host_tests.sh"], self.repo, **env)

    def test_table_shebangs_are_parsed(self):
        self.scripts(GOOD)
        self.write("tool", "#!/usr/bin/env python3\nprint(1)\n")
        self.write("tool3", "#!/usr/bin/python3\nprint(1)\n")
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)
        # Besides these, the copies of run_host_tests.sh (bash), check_syntax.py and test_ok.py (Python).
        self.assertIn("syntax: 3 bash, 2 sh and 4 Python sources", out)
        self.assertIn("host tests: OK (0 failed)", out)

    def test_table_shebangs_fail_on_bad_syntax(self):
        paths = self.scripts(BAD)
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for path, shebang in paths.items():
            parsers = ("bash -n",) if TABLE[shebang] == "bash" else ("sh -n", "bash --posix -n")
            for parser in parsers:
                with self.subTest(shebang=shebang, parser=parser):
                    self.assertIn(f"syntax: {path}: {parser}: ", out)
        self.assertIn("host tests: FAIL (1 failed)", out)

    def test_unlisted_shebangs_fail_by_name(self):
        """No option, setting or path in a shebang chooses a parser: a line not in the table fails, naming it."""
        for number, shebang in enumerate(UNLISTED):
            self.write(f"scripts/u{number}", f"{shebang}\na=(one two)\necho hello\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for number, shebang in enumerate(UNLISTED):
            with self.subTest(shebang=shebang):
                self.assertIn(f"syntax: scripts/u{number}: its shebang {shebang.encode()!r} is not in the table of "
                              "tools/check_syntax.py", out.splitlines())
        self.assertIn("syntax: 1 bash, 0 sh and 2 Python sources", out)

    def test_shebang_after_other_bytes(self):
        for name, first in (("bom", b"\xef\xbb\xbf#!/bin/sh"), ("nul", b"\0#!/bin/sh"), ("space", b" #!/bin/sh")):
            self.write(name, first + b"\ntrue\n")
        self.write("notes.txt", "Run it with #!/bin/sh in mind\n")  # #! after words: not a shebang's place
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for name in ("bom", "nul", "space"):
            self.assertIn(f"syntax: {name}: its first line holds #! after other bytes, which the kernel does not read "
                          "as a shebang", out)
        self.assertNotIn("notes.txt", out)

    def test_sh_name_without_shebang(self):
        self.write("good.sh", "echo > /dev/null\n")
        self.write("-dash.sh", "echo > /dev/null\n")  # a name that starts with - is still a name to the parser
        self.write("bad.sh", BAD)
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("syntax: 1 bash, 3 sh and 2 Python sources", out)
        self.assertIn("syntax: bad.sh: sh -n: ", out)
        self.assertIn("syntax: bad.sh: bash --posix -n: ", out)
        self.assertNotIn("good.sh", out)
        self.assertNotIn("-dash.sh", out)

    def test_names_and_shebangs_must_agree(self):
        self.write("report.sh", "#!/usr/bin/env python3\nprint(1)\n")
        self.write("lib.py", "#!/bin/sh\ntrue\n")
        self.write("bash.sh", "#!/bin/bash\ntrue\n")  # a shell either way: parsed with bash
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertIn("syntax: report.sh: named .sh, but its shebang names python", out.splitlines())
        self.assertIn("syntax: lib.py: named .py, but its shebang names sh", out.splitlines())
        self.assertIn("syntax: 2 bash, 0 sh and 2 Python sources", out)

    def test_python_syntax(self):
        self.write("tool", "#!/usr/bin/env python3\ndef broken(:\n")
        self.write("tool3", "#!/usr/bin/python3\ndef broken(:\n")
        self.write("lib.py", "def broken(:\n")
        self.write("nul.py", "x = 1\0\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        for line in ("syntax: tool:2: python: ", "syntax: tool3:2: python: ", "syntax: lib.py:1: python: ",
                     "syntax: nul.py:"):
            self.assertIn(line, out)

    def test_source_too_deep_to_parse(self):
        """A source nested deeper than Python's parser goes is that file's failure, not a traceback: unary minus
        signs, and a chain of calls, which raises RecursionError."""
        self.write("deep.py", "x = " + "-" * 200000 + "1\n")
        self.write("calls.py", "x = f" + "()" * 200000 + "\n")
        code, out = self.host_tests()
        self.assertEqual(code, 1, out)
        self.assertNotIn("Traceback", out)
        self.assertTrue(any(line.startswith("syntax: deep.py") and "python" in line for line in out.splitlines()),
                        out)
        self.assertIn("syntax: calls.py: python: cannot parse: RecursionError: ", out)
        for line in out.splitlines():
            self.assertFalse(line.endswith(": "), line)  # an exception without a message adds no empty one

    def test_a_parser_error_without_a_message(self):
        """A MemoryError without a message (Python 3.11's, for a deep source) adds no empty ": " to the line."""
        self.write("deep.py", "x = 1\n")
        run(["git", "add", "-A"], self.repo)
        with mock.patch.object(check_syntax.ast, "parse", side_effect=MemoryError()):
            failures, _ = check_syntax.check(self.repo)
        self.assertIn("deep.py: python: cannot parse: MemoryError", failures)

    def test_a_python_warning_is_not_printed(self):
        """A SyntaxWarning (an invalid escape) in a file whose name holds a newline: no line but the check's own,
        and the source still passes."""
        self.write("warn\nname.py", 'x = "\\d"\n')
        run(["git", "add", "-A"], self.repo)
        result = subprocess.run([sys.executable, "-I", "tools/check_syntax.py"], cwd=self.repo,
                                env={**os.environ, **GIT_ENV}, capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        self.assertIn("OK (0 failed)", result.stdout)

    def test_a_locale_that_is_not_utf8(self):
        """In an ASCII locale, a parser message holding U+20AC prints with an escape: one line, no traceback."""
        self.write("euro.py", "x = 1 \u20ac\n")
        run(["git", "add", "-A"], self.repo)
        result = subprocess.run([sys.executable, "-I", "-X", "utf8=0", "tools/check_syntax.py"], cwd=self.repo,
                                env={**os.environ, **GIT_ENV, "LC_ALL": "C"}, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertIn(b"syntax: euro.py:1: python: ", result.stdout)
        self.assertIn(b"\\u20ac", result.stdout)

    def test_the_shell_path_prints_on_one_line(self):
        """The summary names the shell's path through shown(): a newline in it stays one printable line."""
        bindir = Path(self.tmp.name, "shell\npath")
        bindir.mkdir()
        (bindir / "sh").write_text(f"#!/bin/sh\nexec {shutil.which('sh')} \"$@\"\n")
        (bindir / "sh").chmod(0o755)
        run(["git", "add", "-A"], self.repo)
        code, out = run([sys.executable, "-I", "tools/check_syntax.py"], self.repo,
                        PATH=f"{bindir}:{os.environ['PATH']}")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn(f"(sh is {str(bindir / 'sh')!r}, python ", out)

    def test_names_print_on_one_line(self):
        """A name holding a newline, a CR or a byte that is not UTF-8 prints as a Python literal: each failure
        stays one line, whatever the reason, and the file is still read and parsed by its bytes."""
        names = [os.fsdecode(name) for name in (b"new\nline-zq", b"carriage\rreturn-zq", b"latin\xe9-zq")]
        expected = []
        for name in names:
            self.write(f"{name}.sh", BAD)
            expected += [f"syntax: {name + '.sh'!r}: sh -n: ", f"syntax: {name + '.sh'!r}: bash --posix -n: "]
            self.write(f"{name}.py", "def broken(:\n")
            expected.append(f"syntax: {name + '.py'!r}:1: python: ")
            self.write(f"{name}-ksh", "#!/bin/ksh\ntrue\n")
            expected.append(f"syntax: {name + '-ksh'!r}: its shebang b'#!/bin/ksh' is not in the table")
            self.write(f"{name}-gone", "#!/bin/sh\ntrue\n")
        run(["git", "add", "-A"], self.repo)
        for name in names:
            (self.repo / f"{name}-gone").unlink()
            expected.append(f"syntax: {name + '-gone'!r}: tracked, but cannot be read: No such file or directory")
        code, out = run(["bash", "tools/run_host_tests.sh"], self.repo)
        self.assertEqual(code, 1, out)
        lines = [line for line in out.splitlines() if line.startswith("syntax: ")]
        for start in expected:
            with self.subTest(start=start):
                self.assertEqual(sum(line.startswith(start) for line in lines), 1, out)
        # The failures above, plus the summary: no line was split. The parsers read the source on stdin, so
        # their messages never repeat a name: each line names its file once.
        self.assertEqual(len(lines), len(expected) + 1, out)
        for line in lines[:-1]:
            self.assertEqual(line.count("zq"), 1, line)
        self.assertNotIn("Traceback", out)

    def test_repository_under_a_name_that_is_not_utf8(self):
        """The repository's own directory name is kept by its bytes too: the check runs, and parses."""
        self.write("bad.sh", BAD)
        run(["git", "add", "-A"], self.repo)
        moved = Path(os.fsdecode(bytes(Path(self.tmp.name)) + b"/r\xe9po"))
        self.repo.rename(moved)
        code, out = run(["bash", "tools/run_host_tests.sh"], moved)
        self.assertEqual(code, 1, out)
        self.assertIn("syntax: bad.sh: sh -n: ", out)
        self.assertNotIn("Traceback", out)

    def test_a_top_directory_that_is_not_there(self):
        """git naming a top directory that is not there: one line each, the right cause, no traceback."""
        bin_dir = Path(self.tmp.name, "bin")
        bin_dir.mkdir()
        (bin_dir / "git").write_text(f'#!/bin/sh\ncase "$*" in *--show-toplevel*) echo /nonexistent/top; exit 0 ;; '
                                     f'esac\nexec {shutil.which("git")} "$@"\n')
        (bin_dir / "git").chmod(0o755)
        shutil.copy2(TOOLS / "check_public_text.py", self.repo / "tools")
        path = {"PATH": f"{bin_dir}:{os.environ['PATH']}"}
        self.assertEqual(run([sys.executable, "-I", "tools/check_syntax.py"], self.repo, **path),
                         (1, "syntax: FAIL (git's top directory /nonexistent/top is not a directory here)\n"))
        self.assertEqual(run([sys.executable, "-I", "tools/check_public_text.py", "HEAD"], self.repo, **path),
                         (2, "public text: cannot enter git's top directory /nonexistent/top: No such file or "
                             "directory\n"))

    def test_a_parser_message_stays_one_printable_line(self):
        """Of a parser's error output, its first line is kept, with each control character as its escape."""
        failed = subprocess.CompletedProcess([], 2, b"", b"bad \x1b[31mname\rmore: oops\nsecond line\n")
        self.assertEqual(check_syntax.first_message(failed), "bad \\x1b[31mname")
        self.assertEqual(check_syntax.first_message(subprocess.CompletedProcess([], 3, b"", b"")), "exit status 3")

    def test_other_files_are_not_sources(self):
        self.write("notes.txt", "if then\n")
        self.write("data.bin", bytes(range(256)))
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)

    def test_submodule_and_link_are_skipped_by_mode(self):
        """A gitlink's directory and a link's target need not exist: git's index says what they are."""
        run(["git", "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},linux"], self.repo)
        (self.repo / "dangling.sh").symlink_to("nowhere.sh")
        code, out = self.host_tests()
        self.assertEqual(code, 0, out)
        self.assertIn("syntax: 1 bash, 0 sh and 2 Python sources", out)

    def test_tracked_file_missing_from_the_work_tree(self):
        self.write("gone.sh", "true\n")
        run(["git", "add", "-A"], self.repo)
        (self.repo / "gone.sh").unlink()
        code, out = run(["bash", "tools/run_host_tests.sh"], self.repo)
        self.assertEqual(code, 1, out)
        self.assertIn("syntax: gone.sh: tracked, but cannot be read: No such file or directory", out)

    def test_git_that_fails(self):
        """A failed listing is a failure, with one line, even after partial output: never an empty, passing list."""
        self.write("bad.sh", BAD)
        run(["git", "add", "-A"], self.repo)
        index = self.repo / ".git" / "index"
        saved = index.read_bytes()
        index.write_bytes(b"corrupt")  # git rev-parse still finds the repository; git ls-files fails
        code, out = run(["bash", "tools/run_host_tests.sh"], self.repo)
        self.assertEqual(code, 1, out)
        self.assertIn("syntax: FAIL (git ls-files failed: ", out)
        self.assertIn("host tests: FAIL (1 failed)", out)
        index.write_bytes(saved)
        # A git that prints part of a listing, then fails.
        bin_dir = Path(self.tmp.name, "bin")
        bin_dir.mkdir()
        (bin_dir / "git").write_text(f"#!/bin/sh\ncase \"$*\" in *ls-files*) printf 'bad.sh\\0'; "
                                     "echo 'fatal: cut short' >&2; exit 97 ;; esac\n"
                                     f"exec {shutil.which('git')} \"$@\"\n")
        (bin_dir / "git").chmod(0o755)
        code, out = run(["bash", "tools/run_host_tests.sh"], self.repo, PATH=f"{bin_dir}:{os.environ['PATH']}")
        self.assertEqual(code, 1, out)
        self.assertIn("syntax: FAIL (git ls-files failed: fatal: cut short)", out.splitlines())

    def test_no_repository(self):
        outside = Path(self.tmp.name, "outside")
        outside.mkdir()
        shutil.copy2(TOOLS / "run_host_tests.sh", outside)
        code, out = run(["bash", str(outside / "run_host_tests.sh")], outside, GIT_CEILING_DIRECTORIES=self.tmp.name)
        self.assertEqual(code, 1, out)
        self.assertTrue(out.endswith("host tests: FAIL (git cannot find the repository)\n"), out)

    def test_parser_that_cannot_run(self):
        """A PATH without sh: the syntax check says so in one line instead of skipping sh scripts."""
        self.write("a.sh", GOOD)
        run(["git", "add", "-A"], self.repo)
        bin_dir = Path(self.tmp.name, "bin")
        bin_dir.mkdir()
        for program in ("git", "python3"):
            (bin_dir / program).symlink_to(shutil.which(program))
        code, out = run([shutil.which("python3"), "-I", "tools/check_syntax.py"], self.repo, PATH=str(bin_dir))
        self.assertEqual((code, out), (1, "syntax: FAIL (sh cannot run: No such file or directory)\n"))

    def test_no_helper_program_names_the_suites(self):
        """The shell names the unit test modules itself: a failing helper program, basename say, changes nothing."""
        bin_dir = Path(self.tmp.name, "bin")
        bin_dir.mkdir()
        (bin_dir / "basename").write_text("#!/bin/sh\necho test_ok\necho 'basename: injected' >&2\nexit 97\n")
        (bin_dir / "basename").chmod(0o755)
        code, out = self.host_tests(PATH=f"{bin_dir}:{os.environ['PATH']}")
        self.assertEqual(code, 0, out)
        self.assertIn("Ran 1 test", out)
        self.assertNotIn("injected", out)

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


if __name__ == "__main__":
    unittest.main()


class TopDirectory(unittest.TestCase):
    """A clone whose directory name ends with one or more newlines, alone or beside a clean clone at the name
    without them: every entry point inspects its own tree, and finds what is wrong there."""

    def clone(self, path: Path, broken: bool) -> str:
        """A repository at PATH with the four checks and a defconfig; BROKEN adds a bad source and a home path.
        Returns the commit before them, the base public-text reads from."""
        (path / "tools").mkdir(parents=True)
        for script in ("check_syntax.py", "check_public_text.py", "run_host_tests.sh", "check_defconfigs.sh"):
            shutil.copy2(TOOLS / script, path / "tools" / script)
        (path / "br2-external" / "configs").mkdir(parents=True)
        (path / "br2-external" / "configs" / "top_defconfig").write_text("BR2_KNOWN_ON=y\n")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        env = {**os.environ, **GIT_ENV}
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, env=env, check=True)
        subprocess.run([*git, "add", "-A"], cwd=path, env=env, check=True)
        subprocess.run([*git, "commit", "-q", "-m", "Add checks"], cwd=path, env=env, check=True)
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, env=env, check=True, capture_output=True,
                              text=True).stdout.strip()
        if broken:
            (path / "broken.py").write_text("def broken(:\n")
            (path / "notes.txt").write_text("cd /ho" + "me/alice/src\n")
            subprocess.run([*git, "add", "-A"], cwd=path, env=env, check=True)
            subprocess.run([*git, "commit", "-q", "-m", "Add a defect"], cwd=path, env=env, check=True)
        return base

    def test_each_check_inspects_its_own_tree(self):
        for newlines in ("\n", "\n\n"):
            for sibling in (False, True):
                with self.subTest(newlines=newlines, sibling=sibling), tempfile.TemporaryDirectory() as tmp:
                    repo = Path(tmp, "repo" + newlines)
                    base = self.clone(repo, broken=True)
                    if sibling:
                        self.clone(Path(tmp, "repo"), broken=False)
                    code, out = run([sys.executable, "-I", "tools/check_syntax.py"], repo)
                    self.assertEqual(code, 1, out)
                    self.assertIn("syntax: broken.py:1: python: ", out)
                    code, out = run([sys.executable, "-I", "tools/check_public_text.py", base], repo)
                    self.assertEqual(code, 1, out)
                    self.assertIn("notes.txt: home directory path /ho" + "me/alice", out)
                    code, out = run(["bash", "tools/run_host_tests.sh"], repo)
                    self.assertEqual(code, 1, out)
                    self.assertIn("syntax: broken.py:1: python: ", out)
                    buildroot = Path(tmp, "buildroot")
                    (buildroot / "canned").mkdir(parents=True, exist_ok=True)
                    (buildroot / "Makefile").write_text(STUB_MAKEFILE)
                    (buildroot / "Config.in").write_text("#\n")
                    (buildroot / "canned" / "top_defconfig").write_text("BR2_KNOWN_ON=y\n")
                    code, out = run(["bash", "tools/check_defconfigs.sh", str(Path(tmp, "work"))], repo,
                                    BUILDROOT=str(buildroot))
                    self.assertEqual(code, 0, out)
                    self.assertIn("top_defconfig: OK (1 lines resolved)", out)
