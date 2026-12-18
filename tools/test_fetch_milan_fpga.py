#!/usr/bin/env python3
"""The fetched milan-fpga tree holds exactly the current pins and patches, or is fetched again."""
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MILAN = ROOT / 'milan-linux'
CTRL = 'sw/firmware/ctrl'
COMMIT_TIME = 1_700_000_000     # the archives' files are as old as their commit
ARCHIVES = {
    'MILAN_FPGA': {f'{CTRL}/mbx/mbx.c': 'mbx\n', f'{CTRL}/aecp/aecp.h': 'aecp\n'},
    'TSN_C_STACK': {'include/adp.h': 'adp\n', 'include/maap.h': 'maap\n',
                    'src/adp.c': 'draw\n', 'src/maap.c': 'probe\n'},
    'LWSRP': {'mrp.c': 'mrp\n'},
}


class FetchMilanFpgaTests(unittest.TestCase):
    """The real script on small archives, which its curl reads from file:// URLs."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.tree = self.tmp / 'tree'
        self.script = self.tmp / 'milan-linux/tools/fetch-milan-fpga.sh'
        self.patches = self.tmp / 'milan-linux/patches/milan-fpga'
        self.patches.mkdir(parents=True)
        self.script.parent.mkdir()
        shutil.copy2(MILAN / 'tools/fetch-milan-fpga.sh', self.script)
        pin = [line for name, files in ARCHIVES.items() for line in self.archive(name, files)]
        (self.tmp / 'milan-linux/milan-fpga.pin').write_text('\n'.join(pin) + '\n')
        self.patch('0001-draw.patch', 'src/adp.c', 'draw', 'draw 4 s')
        self.patch('0002-burst.patch', 'src/maap.c', 'probe', 'probe burst')
        self.fetch()

    def archive(self, name, files):
        """One pinned archive; returns its lines of the pin file."""
        rev = hashlib.sha1(name.encode()).hexdigest()
        path = self.tmp / name / 'archive' / f'{rev}.tar.gz'
        path.parent.mkdir(parents=True)
        with tarfile.open(path, 'w:gz') as tar:
            for file, text in files.items():
                info = tarfile.TarInfo(f'{name}-{rev}/{file}')
                info.size, info.mtime = len(text), COMMIT_TIME
                tar.addfile(info, io.BytesIO(text.encode()))
        return [f'{name}_REPO=file://{self.tmp / name}', f'{name}_REV={rev}',
                f'{name}_SHA256={hashlib.sha256(path.read_bytes()).hexdigest()}']

    def patch(self, name, file, old, new):
        path = f'third_party/tsn-c-stack/{file}'
        (self.patches / name).write_text(f'--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-{old}\n+{new}\n')

    def fetch(self, ok=True):
        run = subprocess.run(['sh', str(self.script), str(self.tree)], text=True, capture_output=True)
        self.assertEqual(run.returncode == 0, ok, run.stdout + run.stderr)
        return run.stdout

    def assert_tree(self, adp, maap):
        src = self.tree / 'third_party/tsn-c-stack/src'
        self.assertEqual(((src / 'adp.c').read_text(), (src / 'maap.c').read_text()), (adp + '\n', maap + '\n'))

    def test_unchanged_tree_is_kept(self):
        (self.tree / 'kept').touch()
        self.assertIn('already in', self.fetch())
        self.assertTrue((self.tree / 'kept').exists())
        self.assert_tree('draw 4 s', 'probe burst')

    def test_dropped_patch_leaves_the_tree(self):
        (self.patches / '0002-burst.patch').unlink()
        self.fetch()
        self.assert_tree('draw 4 s', 'probe')

    def test_edited_patch_replaces_the_old_one(self):
        self.patch('0001-draw.patch', 'src/adp.c', 'draw', 'draw 2 s')
        self.fetch()
        self.assert_tree('draw 2 s', 'probe burst')

    def test_added_patch_is_applied(self):
        self.patch('0003-once.patch', 'src/maap.c', 'probe burst', 'probe once')
        self.fetch()
        self.assert_tree('draw 4 s', 'probe once')

    def test_tree_whose_patch_failed_is_not_kept(self):
        self.patch('0003-bad.patch', 'src/adp.c', 'no such line', 'x')
        self.fetch(ok=False)
        self.assertNotIn('already in', self.fetch(ok=False))
        (self.patches / '0003-bad.patch').unlink()
        self.fetch()
        self.assert_tree('draw 4 s', 'probe burst')

    def test_objects_are_rebuilt_from_a_refreshed_tree(self):
        obj = self.tmp / 'build/fw/maap.o'
        obj.parent.mkdir(parents=True)
        obj.touch()
        up_to_date = ['make', '-q', '-C', str(MILAN), f'MILAN_FPGA={self.tree}', f'O={self.tmp / "build"}', str(obj)]
        self.assertEqual(subprocess.run(up_to_date, capture_output=True).returncode, 0)
        (self.patches / '0002-burst.patch').unlink()
        self.fetch()
        self.assertEqual(subprocess.run(up_to_date, capture_output=True).returncode, 1)


if __name__ == '__main__':
    unittest.main()
