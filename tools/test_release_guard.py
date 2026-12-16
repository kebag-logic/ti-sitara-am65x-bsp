#!/usr/bin/env python3
"""make release's guards (tools/release_guard.py), run for real against a stand-in Buildroot and stand-in scripts.

Each case starts make release in a new folder and reads what ran from a log: a refused release stops before
the step it guards (the kernel, the first package or the bundle).
"""
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import release_guard  # noqa: E402

# A stand-in Buildroot: the defconfig and the build write to the log; the build writes .config from
# T/config and makes the build folders named in T/built; printvars prints what a clean configuration
# prints, plus T/printvars.
BUILDROOT = '''T := $(abspath $(O)/..)
all:
\t@mkdir -p $(O)/build
\t@cp $(T)/config $(O)/.config
\t@for d in $$(cat $(T)/built 2>/dev/null); do mkdir -p $(O)/build/$$d; done
\t@echo build >> $(T)/log
%_defconfig:
\t@echo defconfig >> $(T)/log
printvars:
\t@echo CONFIG_DIR=$(O)
\t@echo PACKAGE_OVERRIDE_FILE=$(O)/local.mk
\t@echo FLEXPTP_GPTP_VERSION=b7f4082061da252f6244c850fd1542e65ee8f70a
\t@echo MILAN_BRIDGE_VERSION=
\t@cat $(T)/printvars 2>/dev/null || true
'''
# The kernel and bundle steps: log the step and the ccache switch; the bundle ends the run.
SCRIPT = '''#!/bin/sh
echo "$1 CCACHE_DISABLE=${CCACHE_DISABLE-unset}" >> "$KL_TEST_LOG"
[ "$1" != bundle ] || exit 3
'''
CLEAN = ['config CCACHE_DISABLE=1', 'dtb CCACHE_DISABLE=1', 'build CCACHE_DISABLE=1', 'defconfig', 'build',
         'bundle CCACHE_DISABLE=1']


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith(('BR2_', 'BR_', 'MAKE', 'KL_', 'OMP_')) or k.endswith('_OVERRIDE_SRCDIR')
                   or k == 'CCACHE_DISABLE')}
    env.update(extra)
    return env


class ReleaseTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = Path(self.tmp.name).resolve()
        self.bsp, self.br, self.out = t / 'bsp', t / 'br', t / 'out'
        (self.bsp / 'tools').mkdir(parents=True)
        for f in ('Makefile', 'VERSION', 'tools/version.py', 'tools/release_guard.py'):
            (self.bsp / f).symlink_to(ROOT / f)
        script = self.bsp / 'build-tdm8-uac2-pb2.sh'
        script.write_text(SCRIPT)
        script.chmod(0o755)
        self.br.mkdir()
        (self.br / 'Makefile').write_text(BUILDROOT)
        (t / 'config').write_text('# BR2_CCACHE is not set\n')
        self.log = t / 'log'

    def tearDown(self):
        if self.out.exists():
            self.out.chmod(0o700)
        self.tmp.cleanup()

    def release(self, *args, **env):
        run = subprocess.run(['make', '--no-print-directory', 'release', 'LOADERS=/L', f'BR_SRC={self.br}',
                              f'BR_OUT={self.out}', f'IMAGES={self.t}/img', *args], cwd=self.bsp, text=True,
                             capture_output=True, env=clean_env(KL_TEST_LOG=str(self.log), **env))
        steps = self.log.read_text().splitlines() if self.log.exists() else []
        return run, steps

    def refused(self, message, steps_before, *args, **env):
        run, steps = self.release(*args, **env)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(message, run.stderr)
        self.assertEqual(steps, CLEAN[:steps_before])

    def test_a_clean_release_reaches_the_bundle_without_ccache(self):
        self.assertFalse(self.out.exists())  # make release creates it
        run, steps = self.release()
        self.assertEqual(steps, CLEAN, run.stderr)
        self.assertTrue((self.out / release_guard.CLAIM).is_dir())
        self.assertIn('CONFIG_DIR=', (self.out / release_guard.VARS_FILE).read_text())

    # I1: ccache from the environment, the command line or the configuration
    def test_ccache_from_the_environment_or_the_command_line(self):
        self.refused('BR2_CCACHE set in the environment or on the command line', 0, BR2_CCACHE='y')
        self.refused('BR2_CCACHE set in the environment or on the command line', 0, 'BR2_CCACHE=y')
        self.refused('BR2_PACKAGE_OVERRIDE_FILE set', 0, BR2_PACKAGE_OVERRIDE_FILE='/x/local.mk')

    def test_ccache_buildroot_would_use_stops_before_the_first_package(self):
        (self.t / 'printvars').write_text('CCACHE=/out/host/bin/ccache\n')
        self.refused('Buildroot would build with ccache', 4)

    def test_ccache_the_build_used_stops_before_the_bundle(self):
        (self.t / 'built').write_text('host-ccache-4.12\n')
        self.refused('host-ccache was built', 5)

    def test_a_configuration_that_does_not_say_no_ccache_stops_before_the_bundle(self):
        (self.t / 'config').write_text('BR2_CCACHE=y\n')
        self.refused('does not say "# BR2_CCACHE is not set"', 5)
        self.tearDown(); self.setUp()
        (self.t / 'config').write_text('')
        self.refused('does not say "# BR2_CCACHE is not set"', 5)

    # I3: a package from a local source tree
    def test_source_override_from_the_environment_or_the_command_line(self):
        self.refused('FLEXPTP_GPTP_OVERRIDE_SRCDIR set', 0, FLEXPTP_GPTP_OVERRIDE_SRCDIR='/old/flexptp')
        self.refused('FLEXPTP_GPTP_OVERRIDE_SRCDIR set', 0, 'FLEXPTP_GPTP_OVERRIDE_SRCDIR=/old/flexptp')

    def test_source_override_buildroot_would_use_stops_before_the_first_package(self):
        (self.t / 'printvars').write_text('FLEXPTP_GPTP_VERSION=custom\nHOST_FOO_VERSION=custom\n')
        self.refused('local source override (<PKG>_OVERRIDE_SRCDIR): FLEXPTP_GPTP HOST_FOO', 4)

    def test_an_override_file_stops_before_the_first_package(self):
        (self.t / 'printvars').write_text(f'PACKAGE_OVERRIDE_FILE={self.t}/local.mk\n')
        (self.t / 'local.mk').write_text('FLEXPTP_GPTP_OVERRIDE_SRCDIR = /old\n')
        self.refused(f'the package override file {self.t}/local.mk exists', 4)

    def test_a_package_built_from_an_override_stops_before_the_bundle(self):
        (self.t / 'built').write_text('flexptp-gptp-custom\n')
        self.refused('built from a local source override: flexptp-gptp-custom', 5)

    def test_an_output_folder_inside_buildroot(self):
        self.out = self.br / 'output'
        self.refused('is inside BR_SRC', 0)
        self.assertFalse(self.out.exists())

    # I2: the output folder
    def test_an_output_folder_that_is_not_empty(self):
        (self.out / 'build/flexptp-gptp-old').mkdir(parents=True)
        self.refused(f'make release: {self.out} is not empty', 0)
        self.assertFalse((self.out / release_guard.CLAIM).exists())

    def test_an_output_folder_with_a_hidden_file(self):
        self.out.mkdir()
        (self.out / '.config').write_text('')
        self.refused(f'make release: {self.out} is not empty', 0)

    @unittest.skipIf(os.geteuid() == 0, 'root lists any folder')
    def test_an_output_folder_that_cannot_be_listed(self):
        (self.out / 'build/flexptp-gptp-old').mkdir(parents=True)
        self.out.chmod(0o300)
        self.refused(f'make release: {self.out} cannot be listed', 0)
        self.out.chmod(0o700)
        self.assertEqual(sorted(os.listdir(self.out)), ['build'])

    def test_an_output_folder_another_release_holds(self):
        # the first release's claim, as during its kernel step
        (self.out / release_guard.CLAIM).mkdir(parents=True)
        self.refused(f'make release: {self.out} is in use by another make release', 0)


class GuardTests(unittest.TestCase):

    def test_claim_is_one_release_at_a_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, src = Path(tmp).resolve() / 'out', Path(tmp).resolve() / 'br'
            src.mkdir()
            release_guard.claim(out, src)
            with self.assertRaisesRegex(release_guard.Refused, 'in use by another make release'):
                release_guard.claim(out, src)

    def test_vars(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve()
            ok = {'CONFIG_DIR': str(out), 'PACKAGE_OVERRIDE_FILE': f'{out}/local.mk', 'FOO_VERSION': '1.0',
                  'MILAN_BRIDGE_VERSION': ''}
            release_guard.check_vars(ok, out)
            for change, message in (({'CONFIG_DIR': '/br'}, 'configuration from /br'),
                                    ({'CONFIG_DIR': None}, r'configuration from \(not reported\)'),
                                    ({'BR2_CCACHE': 'y'}, 'ccache'), ({'CCACHE': '/h/ccache'}, 'ccache'),
                                    ({'FOO_VERSION': 'custom'}, 'override.*: FOO$')):
                found = {k: v for k, v in {**ok, **change}.items() if v is not None}
                with self.assertRaisesRegex(release_guard.Refused, message):
                    release_guard.check_vars(found, out)

    def test_parse_takes_only_variable_lines(self):
        self.assertEqual(release_guard.parse('make[1]: Entering\nA=1\nB_VERSION=\nC=x=y\n'),
                         {'A': '1', 'B_VERSION': '', 'C': 'x=y'})


if __name__ == '__main__':
    unittest.main()
