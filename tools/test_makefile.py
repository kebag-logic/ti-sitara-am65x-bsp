#!/usr/bin/env python3
"""Hold each Makefile target to the command lines it runs, and to what reaches them."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / 'VERSION').read_text().strip()


def make(*args, cwd=ROOT, env=None):
    # local-ci receives the caller's patched kernel. These fixtures choose
    # their own kernel and exercise explicit overrides on the command line.
    env = dict(os.environ if env is None else env)
    env.pop('PATCHED_KERNEL', None)
    env.pop('KSRC', None)
    return subprocess.run(['make', '--no-print-directory', '-f', str(ROOT / 'Makefile'), *args],
                          cwd=cwd, env=env, text=True, capture_output=True, check=True).stdout


def kernel_lines(script):
    return [f'BOARD=${{BOARD:-offline.invalid}} ./{script} config',
            f'./{script} dtb', f'./{script} build']


class DryRunTests(unittest.TestCase):
    """make -n of each target: the exact lines, so the file and the docs cannot drift."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.br, self.out, self.img = t / 'br', t / 'out', t / 'img'
        self.br.mkdir()
        # a stand-in Buildroot: make -n runs the lines that call $(MAKE)
        (self.br / 'Makefile').write_text('all:\n.DEFAULT: ;\n')

    def tearDown(self):
        self.tmp.cleanup()

    def lines(self, *args):
        out = make('-n', f'BR_SRC={self.br}', f'BR_OUT={self.out}', f'IMAGES={self.img}', *args)
        # the stand-in Buildroot's own "make[1]: ... is up to date" lines aside
        return [line.rstrip() for line in out.replace('\\\n\t', '').splitlines()
                if not line.startswith('make[')]

    def test_kernels(self):
        self.assertEqual(self.lines('kernel'), kernel_lines('build-tdm8-uac2-pb2.sh'))
        self.assertEqual(self.lines('kernel-myir'), kernel_lines('build-tdm8-uac2.sh'))

    def test_loaders(self):
        for board in ('PB2', 'SK', 'MYIR'):
            self.assertEqual(self.lines(f'loaders-{board.lower()}'), [f'./build.sh {board}'])
        self.assertEqual(self.lines('build-pb2'),
                         ['./build.sh PB2'] + kernel_lines('build-tdm8-uac2-pb2.sh'))
        self.assertEqual(self.lines('build-sk'),
                         ['./build.sh SK'] + kernel_lines('build-tdm8-uac2-pb2.sh'))
        self.assertEqual(self.lines('build-myir'),
                         ['./build.sh MYIR'] + kernel_lines('build-tdm8-uac2.sh'))

    def test_rootfs(self):
        base = f'make -C {self.br} O={self.out}'
        self.assertEqual(self.lines('rootfs', 'BR2_JLEVEL=8'), [
            f'{base} BR2_EXTERNAL={ROOT}/br2-external bb_pocketbeagle2_avb_defconfig',
            f'{base} BR2_JLEVEL=8',
            f'{base} host-rauc host-squashfs host-genimage host-dosfstools host-mtools'])
        self.assertEqual(self.lines('rootfs')[1], base)

    def test_bundle(self):
        self.assertEqual(self.lines('bundle'), [
            f'BR_HOST={self.out}/host ROOTTAR={self.out}/images/rootfs.tar.gz '
            f'./build-tdm8-uac2-pb2.sh bundle {self.img}/bosphorus-{VERSION}.raucb'])

    def test_cards(self):
        raucb, work = f'{self.img}/bosphorus-{VERSION}.raucb', f'{self.img}/work-{VERSION}'
        host = f'{self.out}/host'
        self.assertEqual(self.lines('sd', 'LOADERS=/L')[1:], [
            f'rm -rf {work}',
            f'mkdir -p {work}',
            f'{host}/bin/unsquashfs -d {work}/raucb {raucb}',
            f'BR_HOST={host} ./build-tdm8-uac2-pb2.sh bootdir /L {work}/boot',
            f'fakeroot python3 res/sdcard/build-sdcard.py --genimage {host}/bin/genimage '
            f'--rootfs-tar {work}/raucb/rootfs.tar.gz --boot-dir {work}/boot '
            f'--work-dir {work}/card --output-dir {self.img}/sd',
            f'xz -T8 -2 -k {self.img}/sd/sdcard-{VERSION}.img'])
        self.assertEqual(self.lines('sd-sk', 'LOADERS=/L')[1:], [
            f'BR_HOST={host} ./build-tdm8-uac2-sk.sh sdcard {raucb} /L {self.img}/sk'])
        for target in ('sd', 'sd-sk'):
            run = subprocess.run(['make', '-s', target], cwd=ROOT, capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(f'usage: make {target} LOADERS=DIR', run.stderr)

    def test_receipt(self):
        base = (f'python3 tools/build-receipt.py --version "{VERSION}" --images {self.img} '
                f'--kernel {ROOT}/linux --br-src {self.br} --br-host {self.out}/host --loaders')
        self.assertEqual(self.lines('receipt'), [base])
        self.assertEqual(self.lines('receipt', 'LOADERS=/L /M'), [f'{base} /L /M'])

    def test_release_is_the_steps_then_the_receipt(self):
        steps = self.lines('kernel', 'rootfs', 'bundle', 'sd', 'LOADERS=/L')
        sk_card = self.lines('sd-sk', 'LOADERS=/M')
        self.assertEqual(self.lines('release', 'LOADERS=/L', 'SK_LOADERS=/M')[1:], [
            'make kernel rootfs bundle sd LOADERS=/L', *steps,
            'make sd-sk LOADERS=/M', *sk_card,
            'make receipt LOADERS="/L /M"', *self.lines('receipt', 'LOADERS=/L /M')])
        self.assertEqual(self.lines('release', 'LOADERS=/L')[1:], [
            'make kernel rootfs bundle sd LOADERS=/L', *steps,
            'make receipt LOADERS="/L"', *self.lines('receipt', 'LOADERS=/L')])
        run = subprocess.run(['make', '-s', 'release'], cwd=ROOT, capture_output=True, text=True)
        self.assertIn('usage: make release LOADERS=DIR', run.stderr)

    def test_check(self):
        self.assertEqual(self.lines('check', 'PATCHED_KERNEL=/K', 'FLEXPTP_TREE=/F'),
                         ['PATCHED_KERNEL=/K FLEXPTP_TREE=/F tools/local-ci.sh'])

    def test_bridge_kernel_selection(self):
        for kernel, extra in [(ROOT / 'linux-embedded-bridge', []), ('/K', ['PATCHED_KERNEL=/K'])]:
            self.assertIn(f'PATCHED_KERNEL={kernel} ', make('-n', 'check', 'EMBEDDED_BRIDGE=1', *extra))
            self.assertIn(f'--kernel {kernel} ', make('-n', 'receipt', 'EMBEDDED_BRIDGE=1', *extra))

    def test_bridge_packaging_refused(self):
        for target in ('bundle', 'sd', 'sd-sk', 'release'):
            with self.subTest(target=target):
                result = subprocess.run(['make', '-n', target, 'EMBEDDED_BRIDGE=1', f'BR_SRC={self.br}'],
                                        cwd=ROOT, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('release images require EMBEDDED_BRIDGE=0', result.stderr)


class EnvironmentTests(unittest.TestCase):
    """A stand-in script reports BOARD and MAKEFLAGS as the kernel steps see them."""

    def run_kernel(self, *args):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / 'tools').mkdir()
            (t / 'tools/version.py').symlink_to(ROOT / 'tools/version.py')
            (t / 'VERSION').symlink_to(ROOT / 'VERSION')
            script = t / 'build-tdm8-uac2-pb2.sh'
            script.write_text('#!/bin/sh\necho "$1 BOARD=${BOARD-unset} MAKEFLAGS=$MAKEFLAGS"\n')
            script.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k not in ('BOARD', 'MAKEFLAGS')}
            return make('-s', 'kernel', *args, cwd=t, env=env).splitlines()

    def test_release_board_by_default(self):
        lines = [line.split(' MAKEFLAGS=')[0] for line in self.run_kernel()]
        self.assertEqual(lines, ['config BOARD=offline.invalid', 'dtb BOARD=unset',
                                 'build BOARD=unset'])

    def test_command_line_reaches_scripts_not_their_makes(self):
        for line in self.run_kernel('BOARD=b', 'VERSION=9'):
            self.assertIn(' BOARD=b ', line)
            self.assertNotIn('VERSION', line)


if __name__ == '__main__':
    unittest.main()
