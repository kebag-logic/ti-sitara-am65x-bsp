# SPDX-License-Identifier: Apache-2.0
"""The USB control relay: only AVDECC crosses; frames to the board itself stay local."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("control-relay", 900, 300)
d.box("host", "USB host<br>controller app", 20, 40, 150, 70, "host")
d.box("usb0", "usb0", 230, 50, 90, 50, "kernel")
d.box("relay", "control relay (nft bridge)<br>ATDECC only, 500 frames/s<br>drop: daddr = board MAC", 380, 30, 230, 90, "board")
d.box("eth0", "eth0", 670, 50, 90, 50, "kernel")
d.box("net", "AVB<br>network", 800, 40, 90, 70, "net")
d.box("lu", "board stack<br>(milan-ctrld, ssh)", 175, 190, 190, 60, "board")
d.box("le", "board stack<br>(milan-ctrld, ssh)", 620, 190, 190, 60, "board")
d.arrow("host", "usb0", both=True)
d.arrow("usb0", "relay", both=True)
d.arrow("relay", "eth0", "AVDECC", both=True)
d.arrow("eth0", "net", both=True)
d.arrow("usb0", "lu", "to a board MAC", dashed=True)
d.arrow("eth0", "le", "to a board MAC", dashed=True)
d.write(__file__)
