#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the kernel source check through the board build commands."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BUILDERS = ('build-am62-kernel.sh', 'build-tdm8-uac2.sh', 'build-tdm8-uac2-pb2.sh')


class KernelFetchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bsp = Path(tmp.name)
        self.kernel = self.bsp / 'linux'
        self.kernel.mkdir()
        (self.bsp / 'res/tdm8').mkdir(parents=True)
        for path in (*BUILDERS, 'boards', 'scripts', 'tools',
                     'res/kernel-build-stamps.sh', 'res/build-date.sh'):
            (self.bsp / path).symlink_to(ROOT / path)
        self.marker = self.bsp / 'patch-attempt'
        shim = self.bsp / 'res/tdm8/apply-tdm8-kernel.sh'
        shim.write_text('#!/bin/sh\ntouch "$MARKER"\nexit 23\n')
        shim.chmod(0o755)
        self.makefile = self.kernel / 'Makefile'

    def version(self, minor):
        self.makefile.write_text(f'VERSION = 7\nPATCHLEVEL = {minor}\nSUBLEVEL = 0\nEXTRAVERSION =\n')

    def check_builders(self, action, error=None):
        for builder in BUILDERS:
            with self.subTest(builder=builder, action=action):
                result = subprocess.run([self.bsp / builder, action], cwd=self.bsp,
                                        env=dict(os.environ, KVER='v7.3', KSRC=str(self.kernel),
                                                 MARKER=str(self.marker), SOURCE_DATE_EPOCH='1'),
                                        capture_output=True, text=True)
                if error is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    for word in (error, 'v7.3', 'fresh'):
                        self.assertIn(word, result.stderr)
                self.assertFalse(self.marker.exists(), 'patch staging started')

    def test_source_tree(self):
        self.version(3)
        self.check_builders('fetch')
        self.version(1)
        original = self.makefile.read_bytes()
        self.check_builders('fetch', error='v7.1')
        self.check_builders('build', error='v7.1')
        self.assertEqual(self.makefile.read_bytes(), original)

    def test_checkout(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', self.kernel, *args], text=True).strip()

        self.version(3)
        git('init', '-q')
        git('add', 'Makefile')
        commit = ('-c', 'user.name=Tester', '-c', 'user.email=test@example.org', 'commit', '-qm')
        git(*commit, 'release')
        # Submodule initialization can check out the gitlink without fetching tags.
        subprocess.run(['git', 'init', '-q', self.bsp], check=True)
        subprocess.run(['git', '-C', self.bsp, 'update-index', '--add', '--cacheinfo',
                        '160000', git('rev-parse', 'HEAD'), 'linux'], check=True)
        subprocess.run(['git', '-C', self.bsp, *commit, 'pin kernel'], check=True)
        self.check_builders('fetch')
        git('tag', 'v7.3')
        with self.makefile.open('a') as f:
            f.write('# local changes\n')
        self.check_builders('fetch')
        git(*commit, 'later commit', '--allow-empty')
        self.check_builders('fetch', error=git('rev-parse', '--short', 'HEAD'))
        self.assertIn('# local changes', self.makefile.read_text())


if __name__ == '__main__':
    unittest.main()
