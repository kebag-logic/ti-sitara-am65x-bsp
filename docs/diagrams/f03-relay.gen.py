# SPDX-License-Identifier: Apache-2.0
"""Finding 3: the relay before and after the board-address rule."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("f03-relay", 900, 260)
d.box("host", "USB host:<br>ssh to the board", 20, 30, 170, 70, "host")
d.box("relay", "relay forward rule", 300, 30, 200, 70, "board")
d.box("eth", "before: a copy leaks<br>onto the AVB port", 640, 10, 230, 60, "bad")
d.box("drop", "3.96.38: ether daddr @board<br>counter drop", 640, 110, 230, 60, "good")
d.box("local", "the board answers on usb0", 20, 170, 240, 60, "board")
d.arrow("host", "relay")
d.arrow("relay", "eth", color="#b85450")
d.arrow("relay", "drop", color="#82b366")
d.arrow("host", "local", "both versions", dashed=True)
d.write(__file__)
