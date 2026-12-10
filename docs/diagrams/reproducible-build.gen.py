# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402
"""What the release tag pins, what the build host supplies, and the hashes that prove the result."""

d = Diagram("reproducible-build", 900, 420)
d.box("tag", "release tag vX.Y.Z<br>(the release commit itself)", 20, 30, 220, 60, "board")
d.box("pins", "pinned by the tag:<br>buildroot.pin, flexptp.pin,<br>milan-fpga.pin, linux gitlink", 20, 130, 220, 80, "board")
d.box("date", "commit date =<br>SOURCE_DATE_EPOCH<br>commit SHA = build ID", 20, 250, 220, 80, "board")
d.box("host", "not pinned: the build host's<br>cross gcc and ld, tar, gzip, xz,<br>e2fsprogs, mtools, fakeroot, python", 290, 330, 300, 70, "note")
d.box("build", "kernel + Buildroot<br>BR2_REPRODUCIBLE=y,<br>path-free debug info", 330, 130, 220, 80, "kernel")
d.box("bundle", "bundle .raucb<br>payload + signature", 590, 40, 150, 60, "plain")
d.box("card", "factory card<br>.img, .img.xz", 760, 40, 130, 60, "plain")
d.box("check", "re-verify the sha256 of: bundle payload,<br>rootfs.tar.gz, .img, .img.xz<br>(the signature differs per signing)", 570, 200, 320, 80, "good")
d.arrow("tag", "pins")
d.arrow("pins", "build")
d.arrow("date", "build")
d.arrow("host", "build", dashed=True)
d.arrow("build", "bundle")
d.arrow("build", "card")
d.arrow("bundle", "check")
d.arrow("card", "check")
d.write(__file__)
