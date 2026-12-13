#!/usr/bin/env python3
"""Check runtime packaging removes development files and preserves programs."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
POST = ROOT / 'br2-external/board/bb-pocketbeagle2/post-build.sh'

class CleanupTests(unittest.TestCase):
    def test_post_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'target'
            keep = ['usr/sbin/bridge-provision.sh', 'etc/init.d/S00hostname', 'etc/init.d/S02provision',
                    'usr/lib/libexample.so', 'usr/bin/example']
            remove = ['usr/lib/libexample.so-gdb.py', 'usr/lib/libexample.a',
                      'usr/include/example.h', 'usr/share/doc/example/README',
                      'usr/share/man/man1/example.1', 'usr/lib/pkgconfig/example.pc']
            for name in keep + remove + ['etc/fstab', 'etc/hosts', 'etc/ssh/sshd_config']:
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('fixture\n')
            stage = Path(tmp) / 'stage'
            release = stage / '7.1.0-test'
            (release / 'kernel').mkdir(parents=True)
            (release / 'modules.order').write_text('kernel/a.ko\nkernel/b.ko\n')
            (release / 'kernel' / 'a.ko').write_text('a')
            (release / 'kernel' / 'b.ko').write_text('b')
            kernel_tree = Path(tmp) / 'linux'
            kernel_tree.mkdir()
            env = dict(os.environ, KL_MODDIR=str(stage), KL_KERNEL_TREE=str(kernel_tree))
            subprocess.run(['sh', str(POST), str(target)], check=True,
                           env=env, capture_output=True)
            for name in keep:
                self.assertEqual((target / name).read_text(), 'fixture\n')
            for name in remove:
                self.assertFalse((target / name).exists(), name)
            modules = target / 'lib' / 'modules' / '7.1.0-test'
            self.assertTrue((modules / 'kernel' / 'a.ko').exists())
            self.assertTrue((modules / 'kernel' / 'b.ko').exists())
            sshd_config = (target / 'etc' / 'ssh' / 'sshd_config').read_bytes()
            (release / 'kernel' / 'b.ko').unlink()
            # A rerun leaves sshd_config alone and drops a module no longer staged.
            subprocess.run(['sh', str(POST), str(target)], check=True,
                           env=env, capture_output=True)
            self.assertEqual((target / 'etc' / 'ssh' / 'sshd_config').read_bytes(), sshd_config)
            self.assertTrue((modules / 'kernel' / 'a.ko').exists())
            self.assertFalse((modules / 'kernel' / 'b.ko').exists())

if __name__ == '__main__':
    unittest.main()