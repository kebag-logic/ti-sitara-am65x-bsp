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
        self.pin('0' * 40)

    def pin(self, revision):
        (self.bsp / 'linux.pin').write_text(f'KERNEL_TAG=v7.3\nKERNEL_REV={revision}\n')

    def version(self, minor):
        self.makefile.write_text(f'VERSION = 7\nPATCHLEVEL = {minor}\nSUBLEVEL = 0\nEXTRAVERSION =\n')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.kernel, '-c', 'user.name=Tester', '-c',
                                        'user.email=test@example.org', *args], text=True).strip()

    def check_builders(self, action, error=None, kver='v7.3'):
        for builder in BUILDERS:
            with self.subTest(builder=builder, action=action):
                result = subprocess.run([self.bsp / builder, action], cwd=self.bsp,
                                        env=dict(os.environ, KVER=kver, KSRC=str(self.kernel),
                                                 MARKER=str(self.marker), SOURCE_DATE_EPOCH='1'),
                                        capture_output=True, text=True)
                if error is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    for word in (error, kver, 'fresh'):
                        self.assertIn(word, result.stderr)
                self.assertFalse(self.marker.exists(), 'patch staging started')

    def test_a_tree_without_git(self):
        self.version(3)
        self.check_builders('fetch')
        self.version(1)
        original = self.makefile.read_bytes()
        self.check_builders('fetch', error='v7.1')
        self.check_builders('build', error='v7.1')
        self.assertEqual(self.makefile.read_bytes(), original)

    def test_a_checkout_at_the_pin(self):
        self.version(3)
        self.git('init', '-q')
        self.git('add', 'Makefile')
        self.git('commit', '-qm', 'release')
        self.pin(self.git('rev-parse', 'HEAD'))
        # a submodule checkout has the commit without its tag
        self.check_builders('fetch')
        with self.makefile.open('a') as f:
            f.write('# local changes\n')
        self.check_builders('fetch')
        # a local tag does not stand in for the pin, and neither does the commit for another release's files
        self.git('commit', '-q', '--allow-empty', '-m', 'later commit')
        self.git('tag', 'v7.3')
        self.check_builders('fetch', error=self.git('rev-parse', 'HEAD'))
        self.git('checkout', '-q', 'HEAD~1')
        self.assertIn('# local changes', self.makefile.read_text())
        self.version(1)
        self.check_builders('fetch', error='v7.1')

    def test_another_release_by_its_tag(self):
        self.version(2)
        self.git('init', '-q')
        self.git('add', 'Makefile')
        self.git('commit', '-qm', 'release')
        self.check_builders('fetch', error='no such tag', kver='v7.2')
        self.git('tag', 'v7.2')
        self.check_builders('fetch', kver='v7.2')
        self.check_builders('fetch', error='v7.2')
        self.git('commit', '-q', '--allow-empty', '-m', 'later commit')
        self.check_builders('fetch', error=self.git('rev-parse', 'HEAD'), kver='v7.2')


if __name__ == '__main__':
    unittest.main()
