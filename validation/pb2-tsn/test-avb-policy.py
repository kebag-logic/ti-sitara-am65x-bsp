#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the applied driver admission code with instant link and failed ALE allocation."""
from pathlib import Path
import re
import subprocess
import sys

ti = Path(sys.argv[1]) / "drivers/net/ethernet/ti"
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
source = (ti / "am65-cpsw-nuss.c").read_text()


def function(name, code=source):
    match = re.search(r"^(?:static )?[\w *]+\b" + name + r"\([^;]*?\n\{.*?^}", code, re.M | re.S)
    if not match:
        raise ValueError(f"{name} missing in the applied driver")
    return match.group()


opened = function("am65_cpsw_nuss_ndo_slave_open")
tail = opened.split("vlan_for_each(ndev, cpsw_restore_vlans, port);", 1)[1].split("return 0;", 1)[0]
link = function("am65_cpsw_nuss_mac_link_up")
commit = link[link.index("am65_cpsw_qos_link_up"):].rstrip("}")
assert link.index("am65_cpsw_qos_link_up") < link.index("cpsw_sl_ctl_set"), "MAC enabled before speed-dependent CBS"

body = "\n".join(function(n) for n in ("am65_cpsw_steer_names_entry", "am65_cpsw_steer_apply",
                                      "am65_cpsw_active_rules", "am65_cpsw_host_gate", "am65_cpsw_wire_ready",
                                      "am65_cpsw_host_dma_ready", "am65_cpsw_block_port",
                                      "am65_cpsw_steer_sync", "am65_cpsw_steer_add", "am65_cpsw_steer_del",
                                      "am65_cpsw_rx_recover", "avb_policy_show", "avb_policy_store"))
(out / "policy.inc").write_text(body + "\nstatic void open_tail(struct net_device *ndev) {\n"
    "struct am65_cpsw_port *port = ndev->port; struct am65_cpsw_common *common = port->common;\n"
    + tail + "}\nstatic void resolve(struct net_device *ndev, int speed) {\n"
    "struct am65_cpsw_port *port = ndev->port; struct am65_cpsw_common *common = port->common;\n"
    "int mac_control = CPSW_SL_CTL_GMII_EN;\n" + commit + "}\n")
# Both final page-pool recovery paths must propagate a persistent local fault.
for caller in ("am65_cpsw_xsk_pool_disable", "am65_cpsw_xsk_pool_enable"):
    assert "am65_cpsw_rx_recover(common)" in function(caller)
close = function("am65_cpsw_nuss_ndo_slave_stop")
close = close[close.index("if (port->phylink_started)"):close.index("phylink_disconnect_phy")]
# PM suspend marks the port before closing it; resume raises the event.
mark = re.search(r"port->avb_resume = [^;]*;", function("am65_cpsw_nuss_suspend")).group()
resumed = function("am65_cpsw_nuss_resume")
resumed = resumed.split("cpsw_ale_restore(common->ale, common->ale_context);", 1)[1].split("return 0;", 1)[0]
with (out / "policy.inc").open("a") as out_file:
    out_file.write("static void close_port(struct net_device *ndev) {\n"
                   "struct am65_cpsw_port *port = ndev->port;\n" + close + "}\n")
    out_file.write("static void suspend_mark(struct am65_cpsw_port *port) {\n" + mark + "\n}\n"
                   "static void resume_tail(struct am65_cpsw_common *common) {\n"
                   "struct am65_cpsw_port *port; int i;\n" + resumed + "}\n")
exe = out / "test-avb-policy"
# A partial driver-only replay can still run the original admission test.
# Supply the release Linux tree to exercise the PHY restart decision too.
cflags = []
if len(sys.argv) > 3:
    phy_device = (Path(sys.argv[3]) / "drivers/net/phy/phy_device.c").read_text()
    functions = ("genphy_restart_aneg", "genphy_check_and_restart_aneg")
    (out / "phy.inc").write_text("\n".join(function(name, phy_device) for name in functions))
    cflags.append("-DTEST_PHY_AN")

subprocess.run(["cc", *cflags, "-std=gnu11", "-Wall", "-Werror", "-I", str(out), str(Path(__file__).with_suffix(".c")),
                "-o", str(exe)], check=True)
subprocess.run([str(exe)], check=True)
