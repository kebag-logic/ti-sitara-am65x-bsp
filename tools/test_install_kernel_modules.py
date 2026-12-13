#!/usr/bin/env python3
"""Check which staged kernel modules post-build installs, and when it stops."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'br2-external/board/common/install-kernel-modules.sh'
RELEASE = '7.1.0-test'
IMAGE_TIME = 1_700_000_000


class InstallKernelModulesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.target = self.tmp / 'target'
        self.target.mkdir()
        self.moddir = self.tmp / 'stage/lib/modules'
        self.kernel = self.tmp / 'linux'
        image = self.kernel / 'arch/arm64/boot/Image.gz'
        image.parent.mkdir(parents=True)
        image.write_bytes(b'image')
        os.utime(image, (IMAGE_TIME, IMAGE_TIME))
        self.set_tree_release(RELEASE)

    def set_tree_release(self, release):
        path = self.kernel / 'include/config/kernel.release'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(release + '\n')

    def stage(self, staged_after_image=True, depmod=True, release=RELEASE):
        rel = self.moddir / release
        (rel / 'kernel').mkdir(parents=True)
        (rel / 'kernel/snd-test.ko').write_bytes(b'ko')
        (rel / 'build').symlink_to(self.kernel)
        (rel / 'modules.order').write_text('kernel/snd-test.ko\n')
        if depmod:
            (rel / 'modules.dep').write_text('kernel/snd-test.ko:\n')
        when = IMAGE_TIME + (60 if staged_after_image else -60)
        os.utime(rel / 'modules.order', (when, when))

    def run_helper(self, moddir=None, helper=HELPER, **env):
        """Run the helper; an env value of None leaves that variable unset."""
        base = {k: v for k, v in os.environ.items()
                if k not in ('KL_MODDIR', 'KL_MODDIR_OPTIONAL', 'KSRC')}
        base['KL_KERNEL_TREE'] = str(self.kernel)
        base.update(env)
        base = {k: v for k, v in base.items() if v is not None}
        return subprocess.run(['sh', str(helper), str(self.target), str(moddir or self.moddir)],
                              env=base, capture_output=True, text=True)

    def assert_installed(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        dst = self.target / 'lib/modules' / RELEASE
        self.assertEqual((dst / 'kernel/snd-test.ko').read_bytes(), b'ko')
        self.assertFalse(os.path.lexists(dst / 'build'))

    def assert_nothing_installed(self):
        self.assertFalse((self.target / 'lib/modules').exists())

    def releases(self):
        modules = self.target / 'lib/modules'
        return sorted(p.name for p in modules.iterdir()) if modules.exists() else []

    def leave_modules_from_previous_run(self):
        """Install 7.0.0-old, then take it out of the stage."""
        self.stage(release='7.0.0-old')
        self.assertEqual(self.run_helper().returncode, 0)
        shutil.rmtree(self.moddir / '7.0.0-old')

    def install_package_modules(self):
        """A release under lib/modules that a Buildroot package owns."""
        ko = self.target / 'lib/modules/7.1.0-pkg/extra/pkg.ko'
        ko.parent.mkdir(parents=True)
        ko.write_bytes(b'pkg')

    def test_none_installs_nothing(self):
        self.stage()
        result = self.run_helper(KL_MODDIR='none')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_nothing_installed()

    def test_missing_stops(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn('NO staged kernel modules', result.stderr)
        self.assert_nothing_installed()

    def test_missing_optional_warns(self):
        result = self.run_helper(KL_MODDIR_OPTIONAL='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('warning: NO staged kernel modules', result.stderr)
        self.assert_nothing_installed()

    def test_without_depmod_installs(self):
        self.stage(depmod=False)
        self.assert_installed(self.run_helper())

    def test_stale_stops(self):
        self.stage(staged_after_image=False)
        result = self.run_helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn('STALE kernel modules', result.stderr)
        self.assertIn('KL_MODDIR_OPTIONAL=1', result.stderr)
        self.assert_nothing_installed()

    def test_stale_optional_installs(self):
        self.stage(staged_after_image=False)
        result = self.run_helper(KL_MODDIR_OPTIONAL='1')
        self.assertIn('warning: STALE kernel modules', result.stderr)
        self.assert_installed(result)

    def test_fresh_installs(self):
        self.stage()
        result = self.run_helper()
        self.assertEqual(result.stderr, '')
        self.assert_installed(result)

    def test_tree_configured_for_another_release_installs(self):
        self.stage(staged_after_image=False)
        self.set_tree_release('7.1.0-other')
        self.assert_installed(self.run_helper())

    def test_rerun_drops_modules_no_longer_staged(self):
        self.leave_modules_from_previous_run()
        self.stage()
        self.assert_installed(self.run_helper())
        self.assertEqual(self.releases(), [RELEASE])

    def test_rerun_without_stage_optional_leaves_no_modules(self):
        self.leave_modules_from_previous_run()
        self.run_helper(KL_MODDIR_OPTIONAL='1')
        self.assertEqual(self.releases(), [])

    def test_rerun_with_none_leaves_no_modules(self):
        self.leave_modules_from_previous_run()
        self.stage()
        self.assertEqual(self.run_helper(KL_MODDIR='none').returncode, 0)
        self.assertEqual(self.releases(), [])

    def test_rerun_keeps_modules_of_packages(self):
        self.install_package_modules()
        self.leave_modules_from_previous_run()
        self.stage()
        self.assert_installed(self.run_helper())
        self.assertEqual(self.releases(), ['7.1.0-pkg', RELEASE])
        self.assertEqual(self.run_helper(KL_MODDIR='none').returncode, 0)
        self.assertEqual(self.releases(), ['7.1.0-pkg'])

    def test_missing_target_directory_stops(self):
        self.stage()
        self.target.rmdir()
        result = self.run_helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn('no target directory', result.stderr)

    def test_ksrc_is_the_tree_without_kl_kernel_tree(self):
        self.stage(staged_after_image=False)
        result = self.run_helper(KL_KERNEL_TREE=None, KSRC=str(self.kernel))
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'older than {self.kernel}/', result.stderr)

    def test_bsp_linux_is_the_last_default_tree(self):
        helper = self.tmp / 'br2-external/board/common' / HELPER.name
        helper.parent.mkdir(parents=True)
        shutil.copy(HELPER, helper)
        self.stage(staged_after_image=False)
        result = self.run_helper(helper=helper, KL_KERNEL_TREE=None)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'older than {self.kernel}/', result.stderr)

    def test_kl_moddir_overrides_the_default(self):
        self.stage()
        self.assert_installed(self.run_helper(moddir=self.tmp / 'absent',
                                              KL_MODDIR=str(self.moddir)))


if __name__ == '__main__':
    unittest.main()
