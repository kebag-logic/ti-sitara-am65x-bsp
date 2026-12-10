# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402
"""The factory card: environments, boot FAT, two root slots and persistent storage (res/sdcard/layout.json)."""

d = Diagram("factory-card", 900, 230)
d.box("env", "U-Boot env<br>2 copies at<br>512 and 768 KiB", 10, 30, 150, 80, "kernel")
d.box("p1", "p1 BOOT (FAT)<br>300 MiB at 1 MiB<br>bootloader files", 170, 30, 170, 80, "kernel")
d.box("p2", "p2 rootfs.0<br>slot A, 1.5 GiB", 350, 30, 150, 80, "board")
d.box("p3", "p3 rootfs.1<br>slot B, 1.5 GiB", 510, 30, 150, 80, "board")
d.box("p4", "p4 data (/data)<br>256 MiB, grows to<br>the card end", 670, 30, 220, 80, "host")
d.box("note", "Labels and UUIDs are derived from the image name: the same on every card of one release.<br>RAUC installs into the slot not booted; the other slot stays as the fallback.", 10, 140, 880, 60, "note")
d.write(__file__)
