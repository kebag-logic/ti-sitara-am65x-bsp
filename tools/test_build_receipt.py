#!/usr/bin/env python3
"""tools/build-receipt.py: what the receipt holds, on stand-in folders."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_receipt", ROOT / "tools" / "build-receipt.py")
receipt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(receipt)
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def files(root, *names):
    for name in names:
        path = Path(root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


def repository(folder):
    subprocess.run([*GIT, "init", "-q", folder], check=True)
    (Path(folder) / "tracked").write_text("x\n")
    subprocess.run([*GIT, "-C", folder, "add", "tracked"], check=True)
    subprocess.run([*GIT, "-C", folder, "commit", "-qm", "c"], check=True)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_images_are_this_versions_outputs(self):
        files(self.dir, "bosphorus-1.0.2.raucb", "bosphorus-1.0.1.raucb", "sd/sdcard-1.0.2.img",
              "receipt-1.0.2.json", "work-1.0.2/raucb/rootfs-1.0.2.tar.gz", "sd/build-receipt.json")
        self.assertEqual(receipt.images(self.dir, "1.0.2"),
                         {"bosphorus-1.0.2.raucb": EMPTY_SHA256, "sd/sdcard-1.0.2.img": EMPTY_SHA256})

    def test_release_records_its_output_folder_and_checkouts(self):
        out = self.dir / "release" / "buildroot-x"
        out.mkdir(parents=True)
        state = {"bsp": {"head": "h", "status": []}, "buildroot": {"head": "b", "status": ["!! dl/"]}}
        (out / "kl-release-checkouts.json").write_text(json.dumps(state))
        self.assertEqual(receipt.release(out), {"output_dir": str(out.resolve()), "checkouts": state})
        # a release output without the checkouts make release found stops the receipt
        (out / "kl-release-checkouts.json").unlink()
        with self.assertRaises(SystemExit):
            receipt.release(out)

    def test_raucb_payload_leaves_out_the_signature(self):
        bundle = self.dir / "b.raucb"
        bundle.write_bytes(b"payload" + b"SIG" + struct.pack(">Q", 3))
        self.assertEqual(receipt.raucb_payload_sha256(bundle), hashlib.sha256(b"payload").hexdigest())

    def test_loader_folders_with_one_base_name_keep_apart(self):
        files(self.dir, "pb2/loaders/tiboot3.bin", "sk/loaders/tiboot3.bin")
        pb2, sk = self.dir / "pb2" / "loaders", self.dir / "sk" / "loaders"
        self.assertEqual(sorted(receipt.loaders([pb2, sk, pb2])),
                         ["pb2/loaders/tiboot3.bin", "sk/loaders/tiboot3.bin"])
        self.assertEqual(list(receipt.loaders([pb2])), ["loaders/tiboot3.bin"])

    def test_checkout_is_none_inside_another_repository(self):
        subprocess.run(["git", "init", "-q", self.dir], check=True)
        (self.dir / "linux").mkdir()
        self.assertIsNone(receipt.checkout(self.dir / "linux"))
        self.assertIsNone(receipt.checkout(self.dir / "absent"))

    def test_a_failing_git_stops_the_receipt(self):
        subprocess.run(["git", "init", "-q", self.dir], check=True)
        with self.assertRaises(SystemExit):
            receipt.checkout(self.dir)  # no commit yet

    def test_a_tree_without_git_stops_the_receipt(self):
        files(self.dir, "images/x-1.img")
        with mock.patch.object(receipt, "ROOT", self.dir), \
                mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1"}), \
                self.assertRaises(SystemExit):
            receipt.receipt("1", self.dir / "images", self.dir, self.dir, [])

    def test_untracked_files_are_changes(self):
        repository(self.dir)
        files(self.dir, "overlay/etc/new", "images/x-1.img")
        (self.dir / ".gitignore").write_text("images/\n")
        with mock.patch.object(receipt, "ROOT", self.dir), \
                mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1"}):
            content = receipt.receipt("1", self.dir / "images", self.dir / "br", self.dir, [])
        self.assertEqual(content["bsp"]["changes"], ["?? .gitignore", "?? overlay/"])
        self.assertEqual(content["images"], {"x-1.img": EMPTY_SHA256})
        self.assertNotIn("release", content)
        # make release's: its output folder and the checkouts it found
        out = self.dir / "release-out"
        files(out, "kl-release-checkouts.json")
        (out / "kl-release-checkouts.json").write_text('{"bsp": {"head": "h"}}')
        with mock.patch.object(receipt, "ROOT", self.dir), \
                mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1"}):
            content = receipt.receipt("1", self.dir / "images", self.dir / "br", self.dir, [], out)
        self.assertEqual(content["release"], {"output_dir": str(out.resolve()), "checkouts": {"bsp": {"head": "h"}}})

    def test_tool_version_tells_missing_from_failing(self):
        self.assertEqual(receipt.tool_version(self.dir / "absent", []), "not found")
        self.assertEqual(receipt.tool_version("false", []), "exit 1")

    def test_empty_version_or_missing_images_is_refused(self):
        common = ["--br-src", "b", "--br-host", "h"]
        with mock.patch("sys.stderr"):
            for argv in (["--version", "", "--images", str(self.dir)],
                         ["--version", "1", "--images", str(self.dir / "absent")]):
                with self.assertRaises(SystemExit):
                    receipt.main(argv + common)

    def test_written_next_to_the_images_the_same_twice(self):
        images, loaders = self.dir / "images", self.dir / "pb2-loaders"
        files(images, "bosphorus-1.raucb")
        (images / "bosphorus-1.raucb").write_bytes(b"p" + struct.pack(">Q", 0))
        files(loaders, "tiboot3.bin", "tispl.bin", "u-boot.img")
        argv = ["--version", "1", "--images", str(images), "--br-src", str(self.dir / "br"),
                "--br-host", str(self.dir / "host"), "--loaders", str(loaders)]
        written = []
        with mock.patch.dict(os.environ, {"BUILD_CONTAINER": "localhost/bsp-build:x"}):
            for _ in range(2):
                with mock.patch("sys.stdout"):
                    receipt.main(argv)
                written.append((images / "receipt-1.json").read_bytes())
        self.assertEqual(written[0], written[1])
        content = json.loads(written[0])
        self.assertEqual(list(content["images"]), ["bosphorus-1.raucb"])
        self.assertEqual(content["raucb_payloads"], {"bosphorus-1.raucb": hashlib.sha256(b"p").hexdigest()})
        self.assertEqual(sorted(content["inputs"]["loaders"]),
                         ["pb2-loaders/tiboot3.bin", "pb2-loaders/tispl.bin", "pb2-loaders/u-boot.img"])
        self.assertIsNone(content["inputs"]["buildroot_tree"])
        self.assertEqual(content["host"]["container"], "localhost/bsp-build:x")
        self.assertEqual(sorted(content["host"]["programs"]), ["passwd", "rsh", "xauth"])
        self.assertRegex(content["host"]["utc_offset"], r"^[+-]\d{4}$")
        self.assertIsInstance(content["bsp"]["source_date_epoch"], int)
        self.assertEqual(set(content["tools"]["buildroot"].values()), {"not found"})
        self.assertEqual(content["tools"]["host"]["python3"].split()[0], "Python")


if __name__ == "__main__":
    unittest.main()
