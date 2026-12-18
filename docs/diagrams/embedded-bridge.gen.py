# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio_lib import Diagram  # noqa: E402
"""The embedded AVB bridge: two external ports switched in hardware, the end station behind the host port."""

d = Diagram("embedded-bridge", 900, 470)
d.box("up", "Upstream device<br>on RGMII1", 20, 340, 140, 70, "net")
d.box("down", "Downstream device<br>on RGMII2", 740, 340, 140, 70, "net")
d.group("soc", "Two-port board (SK-AM62B-P1)", 195, 20, 510, 430, "note")
d.box("es", "End station, unchanged:<br>milan-ctrld,<br>milan-mediad", 215, 60, 170, 80, "board", font=13)
d.box("srp", "MSRP, MVRP bridge:<br>three MRP ports,<br>on lwSRP", 395, 60, 150, 80, "board", bold=True, font=13)
d.box("gptp", "flexptpd:<br>one PTP instance,<br>two ports", 555, 60, 130, 80, "board", bold=True, font=13)
d.box("br", "Bridge netdev over switchdev:<br>FDB, MDB, VLANs", 215, 180, 250, 50, "kernel", font=13)
d.box("ports", "Port netdevs:<br>gPTP and MRP frames", 485, 180, 200, 50, "kernel", font=13)
d.box("host", "CPSW host port: the end station's port", 215, 265, 470, 45, "kernel")
d.box("ale", "CPSW3G switch: the ALE forwards in hardware<br>each external port: 8 strict FIFOs, CBS on class A only", 215, 345, 470, 70, "kernel", bold=True)
d.arrow("up", "ale", both=True)
d.arrow("ale", "down", both=True)
d.arrow("host", "ale", both=True)
d.arrow("es", "br")
d.arrow("srp", "br")
d.arrow("srp", "ports")
d.arrow("gptp", "ports")
d.arrow("br", "host")
d.arrow("ports", "host")
d.write(__file__)
