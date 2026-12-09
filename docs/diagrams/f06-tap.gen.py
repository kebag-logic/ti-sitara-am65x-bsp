# SPDX-License-Identifier: Apache-2.0
"""Finding 6: an inline tap can damage frames after its own capture point."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("f06-tap", 900, 250)
d.box("peer", "test peer", 20, 60, 140, 60, "net")
d.box("tapin", "tap port A", 230, 60, 130, 60, "note")
d.box("cap", "capture point:<br>the copy looks clean", 195, 165, 200, 60, "note")
d.box("tapout", "tap port B", 450, 60, 130, 60, "note")
d.box("dut", "board eth0<br>rx error counters", 710, 60, 170, 60, "board")
d.arrow("peer", "tapin")
d.arrow("tapin", "tapout")
d.arrow("tapin", "cap", dashed=True)
d.arrow("tapout", "dut", "damage here", color="#b85450")
d.write(__file__)
