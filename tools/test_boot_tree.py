#!/usr/bin/env python3
"""Check that the committed boot menu resolves to the generic release kernel."""
import gzip
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def pb2(name):
    """A value of boards/pb2.conf."""
    return subprocess.check_output(['sh', str(ROOT / 'tools/board-conf.sh'), 'pb2', name],
                                   text=True).strip()


BOOT = ROOT / pb2('BOOT_DIR')


class BootTreeTests(unittest.TestCase):
    def test_boot_entries_resolve(self):
        menu = (BOOT / 'extlinux/extlinux.conf').read_text()
        entries = re.findall(r'^\s+(kernel|fdt)\s+(/\S+)\s*$', menu, re.M)
        self.assertEqual(len(entries), 8)
        kernels = set()
        for kind, name in entries:
            path = BOOT / name.lstrip('/')
            self.assertTrue(path.is_file(), name)
            if kind == 'kernel':
                kernels.add(path)
        for path in kernels:
            decoded = gzip.decompress(path.read_bytes())
            banner = re.search(rb'Linux version ([^ ]+) \(([^)]+)\)', decoded)
            self.assertIsNotNone(banner)
            release = banner.group(1).decode()
            self.assertEqual(path.name, f'Image-{release}.gz')
            self.assertTrue(release.endswith('-rt'))
            self.assertEqual(banner.group(2), b'builder@kebag-logic')

    def test_module_staging_is_untracked(self):
        tracked = subprocess.check_output(
            ['git', '-C', str(ROOT), 'ls-files', '--', pb2('STAGE_DIR')])
        self.assertEqual(tracked, b'')


if __name__ == '__main__':
    unittest.main()
