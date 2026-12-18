#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the SK consumers with bridge products alone and beside a release."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class VariantPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.bsp = self.work / 'bsp'
        self.variant = self.bsp / '.embedded-bridge'
        for folder in ('boards', 'scripts/lib'):
            shutil.copytree(ROOT / folder, self.bsp / folder)
        (self.bsp / 'tools').mkdir()
        (self.bsp / 'res/tdm8-pb2').mkdir(parents=True)
        # The compiled-DTB suite owns wiring; here DTB contents identify their build.
        (self.bsp / 'res/tdm8-pb2/check-ethcap-dtb.sh').write_text('exit 0\n')
        for name in ('VERSION', 'Makefile', 'build-tdm8-uac2-pb2.sh', 'build-tdm8-uac2-sk.sh',
                     'res/build-date.sh', 'res/kernel-build-stamps.sh', 'tools/board-conf.sh', 'tools/version.py'):
            shutil.copy2(ROOT / name, self.bsp / name)
        self.bin = self.work / 'bin'
        self.bin.mkdir()
        for command in ('git', 'ssh', 'sudo', 'make'):
            executable = self.bin / command
            executable.write_text('#!/bin/sh\necho "$0 $*" >> "$TRACE"\nexit 42\n')
            executable.chmod(0o755)
        self.trace = self.work / 'trace'
        self.env = dict(PATH=f'{self.bin}:{os.environ["PATH"]}', SOURCE_DATE_EPOCH='1',
                        EMBEDDED_BRIDGE='1', JOBS='1', TRACE=str(self.trace))
        self.br = self.work / 'buildroot'
        self.br.mkdir()
        (self.br / 'Makefile').touch()

    def phase(self, board, command):
        self.trace.write_text('')
        return subprocess.run([self.bsp / f'build-tdm8-uac2-{board}.sh', command],
                              env=self.env, cwd=self.bsp, text=True, capture_output=True)

    def board_value(self, board, key):
        return subprocess.check_output(['sh', self.bsp / 'tools/board-conf.sh', board, key], text=True).strip()

    def test_consumers(self):
        make = self.bin / 'make'
        make.write_text('#!/bin/sh\necho "$*" >> "$TRACE"\n'
                        'case "$*" in *kernelrelease) echo fixture ;; *) exit 42 ;; esac\n')
        dtbs = self.board_value('sk', 'KERNEL_DTBS').split()
        boot = self.board_value('sk', 'BOOT_DIR')
        for products, label, kernel in [(self.variant, 'bridge', 'linux-embedded-bridge'),
                                        (self.bsp, 'release', 'linux')]:
            (products / self.board_value('pb2', 'STAGE_DIR') / 'lib/modules').mkdir(parents=True)
            out = products / self.board_value('sk', 'DTB_DIR')
            out.mkdir(parents=True)
            for name in dtbs:
                (out / f'{name}.dtb').write_text(label)
            image = self.bsp / kernel / 'arch/arm64/boot/Image.gz'
            image.parent.mkdir(parents=True)
            image.write_text(label)
            with self.subTest(products=products):
                result = self.phase('sk', 'stage')
                self.assertEqual(result.returncode, 0, result.stderr)
                staged = self.variant / boot
                self.assertEqual((staged / 'Image-fixture.gz').read_text(), 'bridge')
                for name in dtbs:
                    self.assertEqual((staged / 'ti' / f'{name}.dtb').read_text(), 'bridge')
                self.assertFalse((self.bsp / boot).exists())
                result = self.phase('sk', 'rootfs')
                self.assertEqual(result.returncode, 42, result.stderr)
                self.assertIn(f'O={self.variant}/buildroot ', self.trace.read_text())

    def test_delegated_kernel(self):
        self.env['KSRC'] = str(self.work / 'kernel')
        self.phase('sk', 'fetch')
        self.assertIn(f' {self.work}/kernel-embedded-bridge\n', self.trace.read_text())

    def test_packaging_stops_before_work(self):
        for board, commands in [('pb2', ('bundle', 'bootbundle', 'abcard', 'sdimage')),
                                ('sk', ('bundle', 'card', 'sdcard'))]:
            for command in commands:
                with self.subTest(board=board, command=command):
                    result = self.phase(board, command)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('release images require EMBEDDED_BRIDGE=0', result.stderr)
                    self.assertEqual(self.trace.read_text(), '')


if __name__ == '__main__':
    unittest.main()
