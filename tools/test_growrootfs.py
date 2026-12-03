#!/usr/bin/env python3
"""Exercise persistent partition growth with disposable loop devices (root required)."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S05growrootfs"


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs).stdout


@unittest.skipUnless(os.geteuid() == 0, "loop-device fixtures require root")
class GrowthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="growth-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.image = self.root / "card.img"
        with self.image.open("wb") as stream:
            stream.truncate(160 * 1024 * 1024)
        self.mount = self.root / "persistent"
        self.mount.mkdir()

    def fixture(self, last=True):
        table = "label: dos\nstart=2048,size=16384,type=83\nstart=18432,size=65536,type=83\n"
        if not last:
            table += "start=83968,size=16384,type=83\n"
        run("sfdisk", self.image, input=table)
        self.loop = run("losetup", "--find", "--show", "--partscan", self.image).strip()
        self.addCleanup(run, "losetup", "-d", self.loop)
        run("udevadm", "settle")
        self.part = self.loop + "p2"
        run("mkfs.ext4", "-q", "-F", "-L", "data", self.part)
        run("mount", self.part, self.mount)
        self.addCleanup(run, "umount", self.mount)
        (self.mount / "keep.txt").write_text("persistent contents\n")
        self.before = self.table()
        self.capacity = os.statvfs(self.mount).f_blocks
        self.sentinel = b"root-slot-sentinel" * 1024
        with open(self.loop + "p1", "r+b") as stream:
            stream.write(self.sentinel)

    def table(self):
        return json.loads(run("sfdisk", "--json", self.loop))["partitiontable"]

    def boot(self):
        return run("sh", SCRIPT, "start", env=dict(os.environ, GROWROOTFS_MNT=str(self.mount)))

    def preserved(self):
        self.assertEqual(self.table()["partitions"][0], self.before["partitions"][0])
        with open(self.loop + "p1", "rb") as stream:
            self.assertEqual(stream.read(len(self.sentinel)), self.sentinel)
        self.assertEqual((self.mount / "keep.txt").read_text(), "persistent contents\n")

    def test_growth_and_idempotence(self):
        self.fixture()
        self.boot()
        after = self.table()
        self.assertGreater(after["partitions"][1]["size"], self.before["partitions"][1]["size"])
        self.assertEqual(after["partitions"][1]["start"], self.before["partitions"][1]["start"])
        end = sum(after["partitions"][1][k] for k in ("start", "size"))
        self.assertEqual(end * 512, self.image.stat().st_size)
        self.assertGreater(os.statvfs(self.mount).f_blocks, self.capacity)
        self.assertTrue((self.mount / ".growrootfs.done").exists())
        self.boot()
        self.assertEqual(self.table(), after)
        self.preserved()

    def test_refuse_nonlast(self):
        self.fixture(last=False)
        self.assertIn("not the last partition", self.boot())
        self.assertEqual(self.table(), self.before)
        self.assertEqual(os.statvfs(self.mount).f_blocks, self.capacity)
        self.assertFalse((self.mount / ".growrootfs.done").exists())
        self.preserved()

    def test_resume_after_partition_update(self):
        self.fixture()
        run("sfdisk", "--no-reread", "--no-tell-kernel", "-q", "-N", "2", self.loop, input=", +\n")
        run("partx", "-u", "-n", "2", self.loop)
        self.boot()
        self.assertGreater(os.statvfs(self.mount).f_blocks, self.capacity)
        self.assertTrue((self.mount / ".growrootfs.done").exists())
        self.preserved()


if __name__ == "__main__":
    unittest.main()
