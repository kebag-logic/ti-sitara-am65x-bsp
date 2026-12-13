#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('release_version', Path(__file__).with_name('version.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Version fixture')
        self.git('config', 'user.email', 'test@localhost')
        (self.root / 'VERSION').write_text('1.2.3\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Initial version')
        self.base = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], text=True).strip()

    def test_epoch_is_the_commit_date(self):
        self.assertEqual(module.epoch(self.root), self.git('log', '-1', '--format=%ct'))
        with tempfile.TemporaryDirectory() as plain:
            self.assertIsNone(module.epoch(Path(plain)))

    def test_semver(self):
        for value in ['1.2', '01.2.3', '1.2.3-rc', '1.2.3-rc01', '1.2.3-beta1', '1.2.3\nextra', '-1.2.3']:
            (self.root / 'VERSION').write_text(value)
            with self.assertRaises(ValueError):
                module.version(self.root)

    def test_release_candidate(self):
        (self.root / 'VERSION').write_text('4.0.2-rc0\n')
        self.assertEqual(module.version(self.root), '4.0.2-rc0')
        self.assertTrue(module.key('4.0.1') < module.key('4.0.2-rc0') < module.key('4.0.2-rc1') < module.key('4.0.2'))

    def test_bcd_device_range(self):
        for value in ['4.10.0', '4.0.100', '10.0.0', '4.00.00']:
            (self.root / 'VERSION').write_text(value + '\n')
            with self.assertRaises(ValueError):
                module.version(self.root)
        for value in ['3.96.42', '3.99.99', '4.0.0', '4.9.99', '9.0.1']:
            (self.root / 'VERSION').write_text(value + '\n')
            self.assertEqual(module.version(self.root), value)

    def test_bump_required_except_docs(self):
        (self.root / 'docs').mkdir()
        (self.root / 'docs/test.md').write_text('Documentation.\n')
        self.git('add', '.')
        module.check(self.base, self.root)
        (self.root / 'code.c').write_text('int x;\n')
        self.git('add', '.')
        with self.assertRaises(ValueError):
            module.check(self.base, self.root)
        (self.root / 'VERSION').write_text('1.2.4\n')
        module.check(self.base, self.root)

    def test_consumers(self):
        target = self.root / 'target'
        module.stamp(target, self.root)
        module.check(self.base, self.root, target)
        (target / 'etc/bsp-version').write_text('1.2.2\n')
        with self.assertRaises(ValueError):
            module.check(self.base, self.root, target)

        module.stamp(target, self.root)
        p = target / 'etc/os-release'
        p.write_text(p.read_text().replace('VERSION_ID="1.2.3"', 'VERSION_ID="1.2.2"'))
        with self.assertRaises(ValueError):
            module.check(self.base, self.root, target)

    def test_bundle_and_filename(self):
        manifest = self.root / 'manifest.raucm'
        manifest.write_text('[update]\nversion=' + module.build_id(self.root) + '\n')
        module.check(self.base, self.root, manifest=manifest, artifact=Path('bosphorus-1.2.3.raucb'))
        with self.assertRaises(ValueError):
            module.check(self.base, self.root, artifact=Path('bosphorus-1.2.2.raucb'))
        manifest.write_text('[update]\nversion=1.2.2\n')
        with self.assertRaises(ValueError):
            module.check(self.base, self.root, manifest=manifest)

    def test_consumer_bypass(self):
        (self.root / 'build-tdm8-uac2-pb2.sh').write_text('version=1.2.3\n')
        with self.assertRaises(ValueError):
            module.check(self.base, self.root)

    def test_entity_firmware_version_bypass(self):
        bridge = self.root / 'milan-linux/scripts/milan-bridge.sh'
        bridge.parent.mkdir(parents=True)
        bridge.write_text('VERSION_FILE=${AVB_VERSION_FILE:-/etc/bsp-version}\n')
        module.check(self.base, self.root)
        bridge.write_text('firmware=1.2.3\n')
        with self.assertRaises(ValueError):
            module.check(self.base, self.root)


if __name__ == '__main__':
    unittest.main()
