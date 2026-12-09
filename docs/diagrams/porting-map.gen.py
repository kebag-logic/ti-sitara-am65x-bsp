# SPDX-License-Identifier: Apache-2.0
"""What moves when porting from PocketBeagle 2 to SK-AM62B-P1 (red: must change)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("porting-map", 900, 430)
d.text("h1", "PocketBeagle 2 + Ethernet Cap", 20, 10, 330, 30, font=15)
d.text("h2", "SK-AM62B-P1", 550, 10, 330, 30, font=15)
rows = [("CPSW port 2, cap PHY at MDIO 0", "CPSW port 1 (PHY 0) or 2 (PHY 1);<br>disable the other port", "bad"),
        ("usb0: dr_mode = peripheral", "usb0: role switch (TPS65988);<br>force the device role", "bad"),
        ("boot and RAUC on microSD", "microSD (MMC1) or eMMC (MMC0)", "net"),
        ("512 MiB DDR", "2 GB DDR4", "good"),
        ("AM6254, 4 x A53: CPUs 1-3 isolated", "AM6254, 4 x A53: same CPU plan", "good")]
for i, (a, b, kind) in enumerate(rows):
    y = 50 + i * 72
    d.box(f"a{i}", a, 20, y, 330, 56, "board")
    d.box(f"b{i}", b, 550, y, 330, 56, kind)
    d.arrow(f"a{i}", f"b{i}")
d.write(__file__)
