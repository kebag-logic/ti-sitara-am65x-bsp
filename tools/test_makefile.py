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
    return subprocess.run(['make', '--no-print-directory', '-f', str(ROOT / 'Makefile'), *args],
                          cwd=cwd, env=env, text=True, capture_output=True, check=True).stdout


def kernel_lines(script):
    return [f'BOARD=${{BOARD:-offline.invalid}} ./{script} config',
            f'./{script} dtb', f'./{script} build']


# nproc reads the OMP_ ones too
ROOTFS_ENV = ('BR_JOBS', 'BR2_JLEVEL', 'BR_PER_PACKAGE', 'KL_DEVELOPER', 'OMP_NUM_THREADS', 'OMP_THREAD_LIMIT')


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
        # the rootfs step's settings come from the command line here, never from the caller's environment
        env = {k: v for k, v in os.environ.items() if k not in ROOTFS_ENV}
        out = make('-n', f'BR_SRC={self.br}', f'BR_OUT={self.out}', f'IMAGES={self.img}', *args, env=env)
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
        defconfig = f'{base} BR2_EXTERNAL={ROOT}/br2-external bb_pocketbeagle2_avb_defconfig'
        config = f'{self.br}/utils/config --file {self.out}/.config'
        # per-package directories: CPUS packages at once, and BR_JOBS x BR2_JLEVEL = CPUS
        self.assertEqual(self.lines('rootfs', 'CPUS=6'), [defconfig, f'{base} -j6 BR2_JLEVEL=1'])
        self.assertEqual(self.lines('rootfs', 'CPUS=6', 'BR_JOBS=3', 'BR2_JLEVEL=2'),
                         [defconfig, f'{base} -j3 BR2_JLEVEL=2'])
        # as before them: one package at a time, CPUS jobs each
        self.assertEqual(self.lines('rootfs', 'CPUS=6', 'BR_PER_PACKAGE=0'), [
            defconfig, f'{config} --disable PER_PACKAGE_DIRECTORIES', f'{base} olddefconfig',
            f'{base} BR2_JLEVEL=6'])
        self.assertEqual(self.lines('rootfs', 'CPUS=6', 'KL_DEVELOPER=1'), [
            defconfig, f'{config} --enable CCACHE', f'{base} olddefconfig', f'{base} -j6 BR2_JLEVEL=1'])
        # an empty BR_JOBS takes the default: a bare -j would start every job at once
        self.assertEqual(self.lines('rootfs', 'CPUS=6', 'BR_JOBS=')[-1], f'{base} -j6 BR2_JLEVEL=1')
        # at most 32 packages at once
        self.assertEqual(self.lines('rootfs', 'CPUS=96')[-1], f'{base} -j32 BR2_JLEVEL=1')

    def test_rootfs_cpus_are_the_affinity(self):
        cpus = min(len(os.sched_getaffinity(0)), 32)
        last = f'make -C {self.br} O={self.out} -j{cpus} BR2_JLEVEL=1'
        self.assertEqual(self.lines('rootfs')[-1], last)
        # not OpenMP's thread settings, which nproc obeys too
        env = {k: v for k, v in os.environ.items() if k not in ROOTFS_ENV}
        out = make('-n', f'BR_SRC={self.br}', f'BR_OUT={self.out}', 'rootfs',
                   env={**env, 'OMP_NUM_THREADS': '1', 'OMP_THREAD_LIMIT': '1'})
        self.assertIn(last, out.splitlines())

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
            f'./build-tdm8-uac2-sk.sh sdcard {raucb} /L {self.img}/sk'])
        for target in ('sd', 'sd-sk'):
            run = subprocess.run(['make', '-s', target], cwd=ROOT, capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(f'usage: make {target} LOADERS=DIR', run.stderr)

    def test_receipt(self):
        base = (f'python3 tools/build-receipt.py --version "{VERSION}" --images {self.img} '
                f'--br-src {self.br} --br-host {self.out}/host --loaders')
        self.assertEqual(self.lines('receipt'), [base])
        self.assertEqual(self.lines('receipt', 'LOADERS=/L /M'), [f'{base} /L /M'])
        # make release's names its output folder
        self.assertEqual(self.lines('receipt', 'LOADERS=/L', 'KL_RELEASE_OUT=/o'), [f'{base} /L --release-output /o'])

    def release(self, *args, **env):
        # make -n release with only the given environment (and HOME): its two lines, or make's refusal
        return subprocess.run(['make', '--no-print-directory', '-n', 'release', *args], cwd=ROOT,
                              capture_output=True, text=True, env={'PATH': os.environ['PATH'], 'HOME': '/h', **env})

    def test_release_is_its_script_under_env_i(self):
        # tools/release.sh is the recipe (tools/test_release_guard.py runs it on stand-ins); it starts with
        # nothing of the caller's but HOME and the release's inputs
        run = self.release('LOADERS=/L', "SK_LOADERS=/M 'x", 'BR_SRC=/b', 'KL_RELEASE_ROOT=/r',
                           'RAUC_KEY=/k', 'BR2_DL_DIR=/d', 'TZ=UTC', 'BR_JOBS=4', BUILD_CONTAINER='c')
        self.assertEqual(run.stdout.splitlines()[1],
                         "exec /usr/bin/env -i BR_SRC='/b' KL_RELEASE_ROOT='/r' LOADERS='/L' "
                         "SK_LOADERS='/M '\\''x' RAUC_KEY='/k' BR2_DL_DIR='/d' TZ='UTC' HOME='/h' "
                         "BUILD_CONTAINER='c' BR_JOBS='4' /bin/bash tools/release.sh")
        # the defaults: the Buildroot checkout and the release root beside this one; no BR_JOBS of its own
        self.assertEqual(self.release('LOADERS=/L').stdout.splitlines()[1],
                         f"exec /usr/bin/env -i BR_SRC='{ROOT.parent}/buildroot' "
                         f"KL_RELEASE_ROOT='{ROOT.parent}/release' LOADERS='/L' HOME='/h' /bin/bash tools/release.sh")
        # the inputs from the environment too, but nothing else of it
        line = self.release(LOADERS='/L', BR_JOBS='4', HOSTCC='ccache gcc', BR2_CCACHE='y').stdout.splitlines()[1]
        self.assertIn("LOADERS='/L' HOME='/h' BR_JOBS='4' /bin/bash", line)
        self.assertNotIn('CC', line)
        run = subprocess.run(['make', '-s', 'release'], cwd=ROOT, capture_output=True, text=True)
        self.assertIn('usage: make release LOADERS=DIR', run.stderr)

    def test_release_refuses_other_command_line_variables(self):
        # from the command line or MAKEFLAGS, when make reads the Makefile: a Makefile without the check
        # prints the release's lines here
        for args, env in ((['KL_DEVELOPER=1'], {}), (['BR_OUT=/o', 'KSRC=/k'], {}), (['IMAGES=/i'], {}),
                          (['FLEXPTP_GPTP_OVERRIDE_SRCDIR=/f'], {}), (['MAKE=true'], {}),
                          ([], {'MAKEFLAGS': 'KL_MODDIR=none'})):
            run = self.release('LOADERS=/L', *args, **env)
            self.assertNotEqual(run.returncode, 0, args or env)
            self.assertEqual(run.stdout, '')
            self.assertIn('make release: ', run.stderr)
            self.assertIn(' on the command line: a release takes only LOADERS SK_LOADERS RAUC_KEY BR_SRC '
                          'BR2_DL_DIR BR_JOBS KL_RELEASE_ROOT TZ', run.stderr)
        run = self.release('LOADERS=/L', 'BR_OUT=/o', 'KSRC=/k')
        self.assertIn('make release: BR_OUT KSRC on the command line', run.stderr)
        # and with other targets, whose settings it would share
        run = subprocess.run(['make', '-n', 'kernel', 'release', 'LOADERS=/L'], cwd=ROOT, capture_output=True,
                             text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('make release runs alone, not with kernel', run.stderr)

    def test_check(self):
        self.assertEqual(self.lines('check', 'PATCHED_KERNEL=/K', 'FLEXPTP_TREE=/F'),
                         ['PATCHED_KERNEL=/K FLEXPTP_TREE=/F tools/local-ci.sh'])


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
