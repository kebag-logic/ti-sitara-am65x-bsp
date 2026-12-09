# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402
"""Strict transmit order on eth0, highest first; CBS on class A only."""

d = Diagram("traffic-priority", 900, 420)
rows = [("Class A: AAF + CRF audio  (CBS shaper, the only one)", "good"),
        ("gPTP  (time sync)", "board"),
        ("MRP: SRP reservations", "board"),
        ("ATDECC + MAAP  (control, addresses)", "board"),
        ("Best effort: interactive, then bulk", "note")]
for i, (label, kind) in enumerate(rows):
    d.box(f"q{i}", f"{i + 1}. {label}", 20, 20 + i * 75, 520, 55, kind)
d.box("sel", "Strict priority:<br>a lower row sends only<br>when every row above<br>is empty", 620, 120, 240, 120, "net")
for i in range(len(rows)):
    d.arrow(f"q{i}", "sel")
d.write(__file__)
