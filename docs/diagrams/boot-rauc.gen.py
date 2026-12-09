# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402
"""Boot path and the RAUC A/B choice."""

d = Diagram("boot-rauc", 900, 330)
d.box("rom", "Boot ROM", 20, 30, 110, 60)
d.box("t3", "tiboot3.bin<br>R5 SPL", 160, 30, 120, 60, "kernel")
d.box("spl", "tispl.bin<br>TF-A, OP-TEE,<br>A53 SPL", 310, 30, 130, 60, "kernel")
d.box("ub", "u-boot.img", 470, 30, 120, 60, "kernel")
d.box("bc", "bootchooser<br>BOOT_ORDER A B", 620, 30, 160, 60, "board")
d.box("a", "rootfs slot A<br>mmcblk1p2", 520, 160, 150, 60, "board")
d.box("b", "rootfs slot B<br>mmcblk1p3", 720, 160, 150, 60, "board")
d.box("good", "S99bootgood:<br>healthy? rauc status mark-good", 470, 260, 250, 60, "good")
d.box("dog", "unhealthy: S04watchdog reboots;<br>3 failed attempts: other slot", 20, 260, 330, 60, "bad")
d.arrow("rom", "t3")
d.arrow("t3", "spl")
d.arrow("spl", "ub")
d.arrow("ub", "bc")
d.arrow("bc", "a", "first with attempts left")
d.arrow("bc", "b")
d.arrow("a", "good")
d.arrow("good", "dog", "no", dashed=True)
d.write(__file__)
