#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise developer dispatch without an SSH connection or a kernel build."""
import os
from pathlib import Path
import subprocess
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


if __name__ == "__main__":
    unittest.main()
