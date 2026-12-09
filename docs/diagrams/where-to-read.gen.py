# SPDX-License-Identifier: Apache-2.0
"""Where a manager reads each number."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402

d = Diagram("where-to-read", 900, 400)
items = [("Entity visible time", "controller app + a stopwatch"),
         ("gPTP lock, time error", "milan-dp -g"),
         ("Milan counters", "controller app: GET_COUNTERS"),
         ("Audio health", "milan-dp: listener_*, talker_*"),
         ("CPU load", "htop"),
         ("usb0 traffic", "ip -s link show usb0")]
for i, (what, where) in enumerate(items):
    y = 20 + i * 62
    d.box(f"w{i}", what, 20, y, 300, 46, "note", bold=True)
    d.box(f"r{i}", where, 480, y, 400, 46, "board")
    d.arrow(f"w{i}", f"r{i}")
d.write(__file__)
