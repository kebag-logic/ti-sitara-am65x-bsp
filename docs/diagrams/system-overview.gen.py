# SPDX-License-Identifier: Apache-2.0
"""The product in one picture: USB host, the board, the AVB network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("system-overview", 900, 200)
d.box("host", "USB host<br>(audio and a<br>controller app)", 20, 80, 170, 90, "host")
d.box("board", "Bosphorus bridge<br>PocketBeagle 2 +<br>Ethernet Cap", 360, 80, 180, 90, "board", bold=True)
d.box("net", "Milan AVB network<br>(endpoints, switch,<br>gPTP grandmaster)", 710, 80, 170, 90, "net")
d.arrow("host", "board", "USB-C: UAC2 audio 32x32<br>+ NCM network (AVDECC)", both=True)
d.arrow("board", "net", "eth0: AAF/CRF streams,<br>gPTP, SRP, AVDECC", both=True)
d.write(__file__)
