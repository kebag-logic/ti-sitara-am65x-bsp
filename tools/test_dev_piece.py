#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise developer dispatch without an SSH connection or a kernel build."""
import hashlib
import io
import os
from pathlib import Path
import shutil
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
        for tree, content in (("target", "from the last whole build"), ("per-package/ethtool/target", "rebuilt")):
            binary = self.out / tree / file
            binary.parent.mkdir(parents=True)
            binary.write_text(content)
        manifest = self.out / "build/ethtool-version/.files-list.txt"
        manifest.parent.mkdir(parents=True)
        args = ["deploy-pkg", "HOST=fixture", "PKG=ethtool", f"FILE={file}"]
        manifest.write_text("")
        self.invoke(*args, "BOARD=pb2", ok=False)
        manifest.write_text(f"ethtool,./{file}\n")
        size = len("from the last whole build")
        self.assertRegex(self.invoke(*args, "BOARD=sk"), rf"{file}\n.* {size} .* ethtool\n")
        with (self.out / ".config").open("a") as config:
            config.write("BR2_PER_PACKAGE_DIRECTORIES=y\n")
        self.assertRegex(self.invoke(*args, "BOARD=sk"), rf"{file}\n.* {len('rebuilt')} .* ethtool\n")
        self.invoke(*args, "BOARD=myir", ok=False)

    def test_sk_uses_board_binaries(self):
        self.select_profile("sk")
        ident = subprocess.check_output(["tools/board-conf.sh", "sk", "DEV_ID"], cwd=ROOT, text=True).strip()
        with (self.out / ".config").open("a") as config:
            config.write("BR2_PER_PACKAGE_DIRECTORIES=y\n")
        for tree in ("target", "per-package/milan-bridge/target"):
            # the common folder alone holds the last whole build's daemons
            if tree != "target":
                self.invoke("deploy-milan", "BOARD=sk", "HOST=fixture", ok=False)
            directory = self.out / tree / "usr/share/board" / ident / "usr/sbin"
            directory.mkdir(parents=True)
            for binary in ("milan-ctrld", "milan-mediad", "milan-dp"):
                (directory / binary).write_text("fixture")
        self.assertIn(ident + " milan", self.invoke("deploy-milan", "BOARD=sk", "HOST=fixture"))
        self.invoke("deploy-milan", "BOARD=pb2", "HOST=fixture", ok=False)
        self.assertIn(ident + " slot", self.invoke("rollback-slot", "BOARD=sk", "HOST=fixture"))


class KernelSums(unittest.TestCase):
    """dev-kernel and deploy-kernel in a small checkout of their own, with a stand-in kernel tree."""

    KERNEL = """
Image.gz:
	@test ! -e fail-image
	@mkdir -p arch/arm64/boot && echo "image $$(cat source)" > arch/arm64/boot/Image.gz
modules: ;
modules_install:
	@mkdir -p $(INSTALL_MOD_PATH)/lib/modules/release/kernel/sound/soc/codecs
	@cd $(INSTALL_MOD_PATH)/lib/modules/release && echo module > kernel/sound/soc/codecs/snd-soc-kl-tdm8-dummy.ko
	@cd $(INSTALL_MOD_PATH)/lib/modules/release && echo kernel/sound/soc/codecs/snd-soc-kl-tdm8-dummy.ko > modules.order
	@test ! -e fail-install
	@test -e no-depmod || for f in dep dep.bin; do echo index > $(INSTALL_MOD_PATH)/lib/modules/release/modules.$$f; done
"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bsp = Path(tmp.name) / "bsp"
        for path in ("Makefile", "VERSION", "boards", "tools", "scripts", "res/kernel-build-stamps.sh", "res/build-date.sh"):
            source, copy = ROOT / path, self.bsp / path
            copy.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if source.is_dir() else shutil.copy)(source, copy)

        def setting(key):
            return subprocess.check_output(["tools/board-conf.sh", "pb2", key], cwd=ROOT, text=True).strip()

        self.dt = setting("DEV_DTB") + ".dtb"
        self.stage = self.bsp / setting("STAGE_DIR")
        self.linux = self.bsp / "linux"
        (self.linux / "include/config").mkdir(parents=True)
        (self.linux / "include/config/kernel.release").write_text("release\n")
        (self.linux / ".config").write_text("configured\n")
        (self.linux / ".dev-profile").write_text(setting("DEV_ROOT") + "\n")
        (self.linux / "Makefile").write_text(self.KERNEL)
        (self.linux / "source").write_text("1")
        for path, text in ((setting("DEV_SCRIPT"), ""), ("res/tdm8-pb2/check-ethcap-dtb.sh", "")):
            (self.bsp / path).parent.mkdir(parents=True, exist_ok=True)
            (self.bsp / path).write_text("#!/bin/sh\n" + text)
            (self.bsp / path).chmod(0o755)
        (self.bsp / setting("DTB_DIR") / self.dt).write_text("tree")
        self.other = subprocess.check_output(["tools/board-conf.sh", "sk", "DEV_DTB"], cwd=ROOT, text=True).strip() + ".dtb"
        folder = self.bsp / subprocess.check_output(["tools/board-conf.sh", "sk", "DTB_DIR"], cwd=ROOT, text=True).strip()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / self.other).write_text("other tree")
        self.script = self.bsp / setting("DEV_SCRIPT")
        self.upload = Path(tmp.name) / "upload.tar"
        ssh = Path(tmp.name) / "bin/ssh"
        ssh.parent.mkdir()
        ssh.write_text(f"#!/bin/sh\ncat > {self.upload}\n")
        ssh.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{ssh.parent}:{os.environ['PATH']}")

    def make(self, target, *args):
        return subprocess.run(["make", "--no-print-directory", target, "BOARD=pb2", "HOST=fixture", *args],
                              cwd=self.bsp, env=self.env, text=True, capture_output=True)

    def refused(self, why):
        self.upload.unlink(missing_ok=True)
        run = self.make("deploy-kernel")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(why, run.stderr)
        self.assertFalse(self.upload.exists())

    def test_a_whole_build_is_sent_with_its_sums_last(self):
        self.refused("build dev-kernel first")
        run = self.make("dev-kernel")
        self.assertEqual(run.returncode, 0, run.stderr)
        run = self.make("deploy-kernel")
        self.assertEqual(run.returncode, 0, run.stderr)
        with tarfile.open(self.upload) as archive:
            files = {m.name: archive.extractfile(m).read() for m in archive if m.isfile()}
        self.assertEqual(list(files)[-1], "dev-kernel.sha256")
        sums = dict(reversed(line.split("  ")) for line in files.pop("dev-kernel.sha256").decode().splitlines())
        self.assertEqual(files[self.dt], b"tree")
        self.assertNotIn(self.other, sums)
        self.assertEqual(sums, {name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
        self.assertIn("release/modules.dep.bin", sums)

    def test_a_build_that_stopped_is_not_sent(self):
        for stop in ("fail-image", "fail-install", "no-depmod"):
            with self.subTest(stop=stop):
                run = self.make("dev-kernel")
                self.assertEqual(run.returncode, 0, run.stderr)
                (self.linux / stop).touch()
                self.assertNotEqual(self.make("dev-kernel").returncode, 0)
                self.refused("build dev-kernel first")
                (self.linux / stop).unlink()
        # the configuration, which runs first, fails
        self.assertEqual(self.make("dev-kernel").returncode, 0)
        (self.linux / ".config").unlink()
        self.script.write_text("#!/bin/sh\nexit 1\n")
        self.assertNotEqual(self.make("dev-kernel").returncode, 0)
        self.refused("build dev-kernel first")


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

    def archive(self, piece="kernel", spoil=lambda upload: None):
        """An upload as dev-piece.sh sends it; spoil changes it after its sums were taken."""
        upload = self.root / "upload"
        shutil.rmtree(upload, ignore_errors=True)
        built = ["Image.gz", "release/modules.order", "release/modules.dep", "release/modules.dep.bin",
                 "release/kernel/sample.ko"]
        contents = {"release/modules.order": "kernel/sample.ko\n"}
        for name in [self.dt, *built]:
            path = upload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents.get(name, "replacement " + name + " " * 2048))
        sums = upload / "dev-kernel.sha256"
        sums.write_text("".join(f"{hashlib.sha256((upload / n).read_bytes()).hexdigest()}  {n}\n" for n in [self.dt, *built]))
        spoil(upload)
        names = ["release/kernel" if (upload / "release/kernel").is_symlink() and "/kernel/" in n else n for n in built]
        names += ["release/kernel/additional.ko"]
        paths = [self.dt] if piece == "dtb" else [self.dt, *(n for n in names if os.path.lexists(upload / n)), sums.name]
        return subprocess.check_output(["tar", "-cf", "-", *paths], cwd=upload)

    def receive(self, piece, error=None, stop="", data=None, release="release"):
        args = {"slot": [], "dtb": [self.dt], "kernel": [self.dt, release]}[piece]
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

    def test_files_that_are_not_the_builds(self):
        def to_spare(upload):
            shutil.rmtree(upload / "release/kernel")
            (upload / "release/kernel").symlink_to("../../lib/modules/release/kernel")

        cases = {
            "module missing": ("sample.ko", lambda u: (u / "release/kernel/sample.ko").unlink()),
            "module cut short": ("sample.ko", lambda u: (u / "release/kernel/sample.ko").write_text("r")),
            "image of another build": ("Image.gz", lambda u: (u / "Image.gz").write_text("another")),
            "device tree changed after the build": ("not the build's files", lambda u: (u / self.dt).write_text("changed")),
            "a file the build does not list": ("files the build does not list",
                                               lambda u: (u / "release/kernel/additional.ko").write_text("x")),
            "no index": ("missing or empty: release/modules.dep", lambda u: (u / "release/modules.dep").unlink()),
            "empty index": ("missing or empty: release/modules.dep.bin",
                            lambda u: (u / "release/modules.dep.bin").write_text("")),
            "folder linked to the spare": ("only files and folders", to_spare),
        }
        for active, board in (("A", "pb2"), ("B", "sk")):
            for case, (error, spoil) in cases.items():
                with self.subTest(board=board, case=case):
                    self.fixture(active, board)
                    self.receive("kernel", error, data=self.archive(spoil=spoil))
                    self.assertEqual(self.snapshot(), self.before)

    def test_a_check_that_fails_itself_refuses_the_upload(self):
        def cut(upload):
            (upload / "release/kernel/sample.ko").write_text("x")

        broken = {
            "sha256sum stops early": ("not the build's files", cut,
                                      'sha256sum() { head -1 "$2" | command sha256sum -c -; return 1; }\n'),
            "find fails": ("cannot check the upload", lambda u: None, "find() { return 1; }\n"),
        }
        for active, board in (("A", "pb2"), ("B", "sk")):
            for case, (error, spoil, function) in broken.items():
                with self.subTest(board=board, case=case):
                    self.fixture(active, board)
                    self.script = function + self.script
                    self.receive("kernel", error, data=self.archive(spoil=spoil))
                    self.assertEqual(self.snapshot(), self.before)

    def test_unsafe_release_names(self):
        for name in ("..", ".hidden", "a/b", "-x"):
            with self.subTest(name=name):
                self.fixture()
                self.receive("kernel", "invalid module release", release=name)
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
                                   "before trailer": archive.getmember("dev-kernel.sha256").offset}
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
                self.receive("kernel", "tar:" if case == "truncated" else "incomplete kernel upload", data=data)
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
