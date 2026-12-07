#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""shaper.py - the class A cbs qdisc's idle slope follows what SRP admits.

SRP admits each declared Talker's bandwidth, and the sum is the idle slope of the class A credit-based shaper
(IEEE 802.1Q-2018 34.3, 8.6.8.2; Milan v1.2 4.3.3.2). milan-ctrld -Q sets it on the cbs qdisc avb-shaper.sh
creates; here run-netns-shaper.sh creates it on veth0 (software, offload 0), at a marker rate no step expects.

Steps: nothing declared, so the slope is 0; a PROBE_TX_COMMAND to STREAM_OUTPUT 0 declares it (16576 kb/s, Milan
v1.2 Table 4.4); to the four others too (71936 kb/s in all). At each step the qdisc's idle slope, send slope and
credits (Annex L, 1522-octet frames, the -L 1000 link) must match the idle slope milan-ctrld published. Then a
Listener Ready licenses source 0: the slope already carries its bandwidth, and licensing leaves it as it was. Last,
the Listener leaves and the probes' answers age out (15 s, acmp.c acmp_declaring), so every declaration is withdrawn
and the published slope falls to 0. The qdisc's must fall about 1 s later, not at once: the withdrawn streams' last
frames leave at the slope that carries them first (milan-ctrld SHAPER_DECREASE_HOLD_MS).

usage: shaper.py --dut IF --peer IF --ctrld PATH --dp PATH --entity PATH --tmp DIR [--no-shaper]
--no-shaper runs milan-ctrld without -Q: the plant. The qdisc then keeps its marker rate, and every qdisc
check must fail.
Prints "shaper: PASS" or "shaper: FAIL (n failed)"; the exit status is 0 only for PASS.
"""
import argparse
import json
import os
import socket
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import srp  # noqa: E402

PARENT = "100:2"
LINK_KBPS = 1_000_000
MAX_FRAME_OCTETS = 1522
# Milan v1.2 Table 4.4 at 48 kHz, class A: AAF PCM32 8 channels each, and CRF
SOURCE_KBPS = (16576, 16576, 16576, 16576, 5632)


def cbs_of(dev: str) -> dict | None:
    """The cbs qdisc at PARENT on dev, as tc reports it."""
    out = subprocess.run(["tc", "-j", "qdisc", "show", "dev", dev], capture_output=True, text=True, check=True)
    for q in json.loads(out.stdout):
        if q.get("kind") == "cbs" and q.get("parent") == PARENT:
            return q["options"]
    return None


def expected(idle_kbps: int) -> dict:
    """The qdisc's parameters for an idle slope, as 802.1Q-2018 Annex L derives them."""
    send = idle_kbps - LINK_KBPS
    return {"idleslope": idle_kbps, "sendslope": send,
            "hicredit": -(-MAX_FRAME_OCTETS * idle_kbps // LINK_KBPS),
            "locredit": MAX_FRAME_OCTETS * send // LINK_KBPS}


def wait_cbs(dev: str, want: dict, timeout: float = 3.0) -> dict | None:
    """The cbs options once they match want, or the last seen after timeout."""
    end = time.monotonic() + timeout
    got = cbs_of(dev)
    while time.monotonic() < end:
        got = cbs_of(dev)
        if got is not None and all(got.get(k) == v for k, v in want.items()):
            break
        time.sleep(0.05)
    return got


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--dp", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    ap.add_argument("--no-shaper", action="store_true")
    a = ap.parse_args()
    g = peer.Grader()
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    shm = f"/milan-dp-shaper-{os.getpid()}"
    gptp_name = f"flexptpd-shaper-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)  # noqa: F841 (kept alive for the run)
    wire = peer.Wire(a.peer, dut_mac)
    mrp = srp.Mrp(a.peer, dut_mac)
    args = [a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm, "-N", "none", "-L", "1000", "-v"]
    if not a.no_shaper:
        args += ["-Q", PARENT]
    log_path = os.path.join(a.tmp, "ctrld-shaper.log")
    log = open(log_path, "w")
    proc = subprocess.Popen(args, stdout=log, stderr=log)
    try:
        for _ in range(200):
            if peer.milan_dp(a.dp, shm).get("maap_valid") == "1":
                break
            time.sleep(0.05)
        got = wait_cbs(a.dut, expected(0))
        g.check("nothing declared: the class A idle slope is 0", got is not None and got["idleslope"] == 0, str(got))
        steps = ((1, "STREAM_OUTPUT 0 declared"), (5, "all five STREAM_OUTPUTs declared"))
        for probed, what in steps:
            for n in range(probed):
                wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                        listener=peer.LISTENER_PEER, tuid=n, luid=0,
                                                        seq=0x7100 + 8 * probed + n))
            kbps = sum(SOURCE_KBPS[:probed])
            want = expected(kbps)
            got = wait_cbs(a.dut, want)
            published = peer.milan_dp(a.dp, shm).get("idle_slope_bps")
            g.check(f"{what}: the cbs qdisc's idle slope, send slope and credits for {kbps} kb/s "
                    "(802.1Q-2018 34.3, Annex L)", got is not None and all(got.get(k) == v for k, v in want.items()),
                    f"{got} against {want}")
            g.check(f"{what}: the idle slope milan-ctrld published, {kbps} kb/s", published == str(kbps * 1000),
                    str(published))
        # a Listener Ready for STREAM_OUTPUT 0 licenses it, under a slope that already has its bandwidth
        domain = srp.msrp_message(srp.DOMAIN, 4, srp.vector(struct.pack(">BBH", 6, 3, 2), [srp.JOIN_IN]))
        ready = srp.msrp_message(srp.LISTENER, 8, srp.vector(struct.pack(">Q", peer.mac_int(dut_mac) << 16),
                                                             [srp.JOIN_IN], [srp.READY]))
        licensed = False
        for _ in range(60):
            mrp.send(srp.MSRP, srp.msrpdu(domain, ready))
            time.sleep(0.05)
            licensed = "licensed:1" in peer.milan_dp(a.dp, shm).get("source0", "")
            if licensed:
                break
        got = cbs_of(a.dut)
        g.check("a Listener Ready licenses source 0 under the slope of the five declared, unchanged",
                licensed and got is not None and got["idleslope"] == sum(SOURCE_KBPS),
                f"licensed {licensed}, {got}")
        # the Listener leaves; with the probes' answers aged out, every declaration is withdrawn
        leave = srp.msrp_message(srp.LISTENER, 8, srp.vector(struct.pack(">Q", peer.mac_int(dut_mac) << 16),
                                                             [srp.LV], [srp.READY]))
        for _ in range(3):
            mrp.send(srp.MSRP, srp.msrpdu(domain, leave))
            time.sleep(0.1)
        published_at = lowered_at = None
        end = time.monotonic() + 30.0
        # the qdisc first: milan-ctrld publishes the slope before it sets the qdisc, so a qdisc seen at 0 before the
        # published slope is a fall with no hold
        while time.monotonic() < end and (published_at is None or lowered_at is None):
            now = time.monotonic()
            got = cbs_of(a.dut)
            if lowered_at is None and got is not None and got["idleslope"] == 0:
                lowered_at = now
            if published_at is None and peer.milan_dp(a.dp, shm).get("idle_slope_bps") == "0":
                published_at = now
            time.sleep(0.02)
        g.check("every declaration withdrawn: the published slope falls to 0", published_at is not None,
                "it did not in 30 s" if published_at is None else "it did")
        held = lowered_at - published_at if published_at is not None and lowered_at is not None else None
        g.check("the qdisc's slope falls 0.8 to 2.5 s after the published one, once the withdrawn streams' frames "
                "have left", held is not None and 0.8 <= held <= 2.5,
                f"{held:+.2f} s after it" if held is not None else f"the qdisc did not fall: {got}")
    finally:
        mrp.stop = True
        proc.terminate()
        wait_exit(proc, 5)
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
    if g.failed:
        print(open(log_path).read()[-2000:], end="")
    print(f"shaper: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
