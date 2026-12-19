#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise developer dispatch without an SSH connection or a kernel build."""
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DeveloperTargets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.env = dict(os.environ, PATH=f"{self.out}:{os.environ['PATH']}", BR_OUT=tmp.name)
        # Inspect the transmitted program and archive. Never execute remote commands.
        ssh = self.out / "ssh"
        ssh.write_text("""#!/usr/bin/env python3
import shlex, subprocess, sys
assert sys.argv[1:3] == ["-T", "fixture"]
sh, flags, script, name, board, piece, *args = shlex.split(sys.argv[3])
assert (sh, flags, name) == ("sh", "-ec", "dev")
subprocess.run(["sh", "-n", "-c", script], check=True)
print(board, piece, *args, flush=True)
if piece != "slot":
    subprocess.run(["tar", "-tvf", "-"], check=True)
""")
        ssh.chmod(0o755)

    def invoke(self, *args, ok=True):
        result = subprocess.run(["make", "--no-print-directory", *args], cwd=ROOT, env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def test_help(self):
        help_text = self.invoke("help")
        self.assertIn("dev-config", help_text)
        self.assertRegex(help_text, r"PB2 and SK only: .*dev-milan.*dev-flexptpd.*rollback-slot")

    def test_require_explicit_inputs(self):
        for arg in ("BOARD=unknown", "BOARD=pb2 FILE=../other", "BOARD=sk FILE=/etc/passwd"):
            self.invoke("dev-overlay", *arg.split(), ok=False)
        self.invoke("dev-milan", "BOARD=myir", ok=False)
        self.invoke("deploy-milan", "BOARD=pb2", "HOST=", ok=False)
        self.invoke("deploy-overlay", "BOARD=sk", "FILE=usr/sbin/sk-jack-mixer.sh", "HOST=-V", ok=False)
        self.invoke("dev-dtb", "BOARD=myir", "BASE_DTB=", ok=False)

    def test_overlays(self):
        for board, script in (("sk", "sk-jack-mixer"), ("sk", "avb-gptp"), ("pb2", "avb-gptp"),
                              ("myir", "setup-uac2-gadget"), ("myir", "tdm8-uac2")):
            path = f"usr/sbin/{script}.sh"
            args = [f"BOARD={board}", f"FILE={path}"]
            self.assertIn(path, self.invoke("dev-overlay", *args))
            self.assertIn(path, self.invoke("deploy-overlay", "HOST=fixture", *args))

    def select_profile(self, board):
        config = subprocess.check_output(["tools/board-conf.sh", board, "DEV_ROOT"], cwd=ROOT, text=True).strip()
        (self.out / ".config").write_text(f'BR2_DEFCONFIG="{ROOT}/br2-external/configs/{config}"\n')

    def test_package_ownership(self):
        self.select_profile("pb2")
        file = "usr/sbin/ethtool"
        binary = self.out / "target" / file
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        manifest = self.out / "build/ethtool-version/.files-list.txt"
        manifest.parent.mkdir(parents=True)
        args = ["deploy-pkg", "HOST=fixture", "PKG=ethtool", f"FILE={file}"]
        manifest.write_text("")
        self.invoke(*args, "BOARD=pb2", ok=False)
        manifest.write_text(f"ethtool,./{file}\n")
        self.assertIn(file, self.invoke(*args, "BOARD=sk"))
        self.invoke(*args, "BOARD=myir", ok=False)

    def test_sk_uses_board_binaries(self):
        self.select_profile("sk")
        ident = subprocess.check_output(["tools/board-conf.sh", "sk", "DEV_ID"], cwd=ROOT, text=True).strip()
        directory = self.out / "target/usr/share/board" / ident / "usr/sbin"
        directory.mkdir(parents=True)
        for binary in ("milan-ctrld", "milan-mediad", "milan-dp"):
            (directory / binary).write_text("fixture")
        self.assertIn(ident + " milan", self.invoke("deploy-milan", "BOARD=sk", "HOST=fixture"))
        self.invoke("deploy-milan", "BOARD=pb2", "HOST=fixture", ok=False)
        self.assertIn(ident + " slot", self.invoke("rollback-slot", "BOARD=sk", "HOST=fixture"))


class SpareSlot(unittest.TestCase):
    """Run the actual receiver with fake devices, no privileges or real mounts."""

    def fixture(self, active="A", board="pb2"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        script = (ROOT / "tools/dev-remote.sh").read_text()
        for path in ("/proc/", "/sys/", "/run/", "/etc/rauc/"):
            script = script.replace(" " + path, " ." + path)
        self.script = """
mount() {
    [ "$3" = "/dev/mmcblk1p$expected" ] || exit 91
    mnt=$PWD/p$expected
}
umount() { :; }
sync() { :; }
rmdir() { [ "$1" = "$mnt" ] || command rmdir "$@"; }
mv() {
    case "$1" in
        */.bsp-upload.*/"$stop"|*/.bsp-previous/boot/"$stop"|*/.bsp-previous/lib/modules/"$stop")
            echo "injected failure" >&2
            exit 92 ;;
    esac
    command mv "$@"
}
""" + script
        for path in ("run", "proc/self"):
            (self.root / path).mkdir(parents=True)
        for part in (2, 3):
            block = self.root / f"sys/class/block/mmcblk1p{part}"
            block.mkdir(parents=True)
            (block / "dev").write_text(f"179:{part}")

        def setting(key):
            return subprocess.check_output(["tools/board-conf.sh", board, key], cwd=ROOT, text=True).strip()

        self.board = setting("DEV_ID")
        self.dt = setting("DEV_DTB") + ".dtb"
        self.spare = 3 if active == "A" else 2
        self.slot = self.root / f"p{self.spare}"
        (self.root / "run/board").write_text(self.board)
        (self.root / "proc/cmdline").write_text("ro rauc.slot=" + active)
        self.info = self.root / "proc/self/mountinfo"
        self.info.write_text(f"1 0 179:{5 - self.spare} / / rw\n")
        self.files = ["boot/" + self.dt, "boot/Image.gz", "lib/modules/release/modules.order",
                      "lib/modules/release/kernel/sample.ko"]
        for name in self.files + ["etc/rauc/system.conf"]:
            path = self.slot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original " + name)
        self.before = self.snapshot()

    def snapshot(self):
        return {p.relative_to(self.slot): p.read_bytes() if p.is_file() else None
                for p in self.slot.rglob("*")}

    def archive(self, piece="kernel", order="kernel/sample.ko\n"):
        upload = self.root / "upload"
        paths = [self.dt] if piece == "dtb" else [
            self.dt, "Image.gz", "release/modules.order", "release/kernel/sample.ko", "kernel.release"
        ]
        contents = {"release/modules.order": order, "kernel.release": "release\n"}
        for name in paths:
            path = upload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents.get(name, "replacement " + name + " " * 2048))
        return subprocess.check_output(["tar", "-cf", "-", *paths], cwd=upload)

    def receive(self, piece, error=None, stop="", data=None):
        args = {"slot": [], "dtb": [self.dt], "kernel": [self.dt, "release"]}[piece]
        if data is None:
            data = self.archive(piece) if args else b""
        result = subprocess.run(["sh", "-ec", self.script, "dev", self.board, piece, *args],
                                cwd=self.root, env=dict(os.environ, expected=str(self.spare), stop=stop),
                                input=data, capture_output=True)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr.decode())

    def test_round_trip(self):
        for active, board in (("A", "pb2"), ("B", "sk")):
            self.fixture(active, board)
            for piece in ("dtb", "kernel"):
                with self.subTest(active=active, piece=piece):
                    self.receive(piece)
                    for i, name in enumerate(self.files):
                        expected = "replacement" if not i or piece == "kernel" else "original"
                        if piece == "kernel" and name.endswith("/modules.order"):
                            expected = "kernel/sample.ko"
                        self.assertTrue((self.slot / name).read_text().startswith(expected))
                    self.receive(piece, "rollback-slot first")
                    self.receive("slot")
                    self.assertEqual(self.snapshot(), self.before)

    def test_refusals(self):
        self.fixture()
        self.receive("slot", "no matching backup")
        self.info.write_text("1 0 179:3 / / rw\n")
        self.receive("dtb", "unexpected root")
        self.info.write_text("1 0 179:2 / / rw\n2 0 179:3 / /mnt rw\n")
        self.receive("kernel", "spare mounted")
        (self.root / "run/board").write_text("other")
        self.receive("dtb", "wrong board")
        self.assertEqual(self.snapshot(), self.before)

    def test_interrupted_moves(self):
        for piece in ("kernel", "slot"):
            for component in ("dtb", "modules", "image"):
                with self.subTest(piece=piece, component=component):
                    self.fixture()
                    name = {"dtb": self.dt, "modules": "release", "image": "Image.gz"}[component]
                    if piece == "slot":
                        self.receive("kernel")
                    self.receive(piece, "injected failure", stop=name)
                    self.receive("slot")
                    self.assertEqual(self.snapshot(), self.before)

    def test_missing_listed_module(self):
        for active, board in (("A", "pb2"), ("B", "sk")):
            with self.subTest(board=board):
                self.fixture(active, board)
                data = self.archive(order="kernel/sample.ko\nkernel/missing.ko\n")
                self.receive("kernel", "missing.ko", data=data)
                self.assertEqual(self.snapshot(), self.before)

    def test_incomplete_module_transfer(self):
        for active, board in (("A", "pb2"), ("B", "sk")):
            for cut in ("during module", "before module", "before trailer"):
                with self.subTest(board=board, cut=cut):
                    self.fixture(active, board)
                    data = self.archive()
                    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                        module = archive.getmember("release/kernel/sample.ko")
                        offsets = {"during module": module.offset_data + 512,
                                   "before module": module.offset,
                                   "before trailer": archive.getmember("kernel.release").offset}
                    error = "tar:" if cut == "during module" else "incomplete kernel upload"
                    self.receive("kernel", error, data=data[:offsets[cut]])
                    self.assertEqual(self.snapshot(), self.before)

    def test_rejected_archives(self):
        for case in ("truncated", "missing modules"):
            with self.subTest(case=case):
                self.fixture()
                data = self.archive()[:1400] if case == "truncated" else self.archive("dtb")
                other = self.slot / ".bsp-upload.earlier"
                other.mkdir()
                self.before = self.snapshot()
                self.receive("kernel", "tar:" if case == "truncated" else "matching module release", data=data)
                self.assertEqual(self.snapshot(), self.before)

    def test_missing_image_needs_matching_backup(self):
        self.fixture()
        self.receive("kernel", "injected failure", stop="Image.gz")
        old = self.slot / ".bsp-previous"
        (old / "board").write_text("other")
        self.receive("slot", "no matching backup")
        (old / "board").write_text(self.board)
        (old / "boot/Image.gz").write_bytes(b"")
        self.receive("slot", "unpopulated spare")
        self.assertTrue((old / "boot" / self.dt).is_file())

    def test_release_checked_before_tar(self):
        self.fixture()
        (self.slot / "lib/modules/release").rename(self.slot / "lib/modules/old")
        before = self.snapshot()
        self.receive("kernel", "matching module release", data=b"")
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
