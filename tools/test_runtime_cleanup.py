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
            env = dict(os.environ, KL_MODDIR='none')
            subprocess.run(['sh', str(POST), str(target)], check=True, env=env, capture_output=True)
            for name in keep:
                self.assertEqual((target / name).read_text(), 'fixture\n')
            for name in remove:
                self.assertFalse((target / name).exists(), name)
            sshd_config = (target / 'etc/ssh/sshd_config').read_bytes()
            # A rerun on the same target tree leaves sshd_config alone.
            subprocess.run(['sh', str(POST), str(target)], check=True, env=env, capture_output=True)
            self.assertEqual((target / 'etc/ssh/sshd_config').read_bytes(), sshd_config)

if __name__ == '__main__':
    unittest.main()
