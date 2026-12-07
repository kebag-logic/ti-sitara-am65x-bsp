#!/usr/bin/env python3
# Usage: python3 srp-redeclare.py --dut IFACE --peer IFACE --ctrld BINARY
#        --dp BINARY --entity FILE --tmp DIRECTORY
# Requires the isolated veth namespace prepared by its run-netns harness.
# Reads wire traffic and daemon state; writes receipts and reports checks.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""srp-redeclare.py - a declared Talker whose destination MAAP takes away is declared again 29 to 30 s after its Leave.

The peer plays the other end of the link: it probes STREAM_OUTPUT 0, so the entity declares its Talker Advertise
on MAAP base + 0, then announces the entity's MAAP range from a MAC that wins IEEE 1722-2016 B.3.6.4 compare_MAC.
The entity gives the range up (B.3.6, Table B.6: rAnnounce! in DEFEND), withdraws the Talker and takes another
range. The same StreamID is declared again with the new destination only after a wait: at least two LeaveAllTime
periods after the Leave (IEEE 802.1Q-2018 35.2.2.8), two LeaveAll periods (Milan v1.2 Table 5.3), and within two
longest LeaveAll periods, 30 s, on the wire (the owner's ruling on #951). The board's hold-off is 29.5 s, so this test
grades 29 to 30 s on the wire, from the Leave the peer receives to the new declaration it receives, with a
PROBE_TX_COMMAND every 9 s meanwhile.

Exit 0 and "srp-redeclare: PASS" when every check passes.
"""
import argparse
import os
import socket
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import srp  # noqa: E402

# a MAC that wins compare_MAC against the entity's 02:00:00:00:00:01: lower in octet-wise reverse order
WINNER = bytes.fromhex("020000000000")
WINDOW = (29.0, 30.0)           # the hold-off, 29.5 s, within its spread and the capture's timing; at most 30 s (#951)
WAIT_S = 40.0                   # past the window, so that a late declaration is timed, not only missed


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--dp", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    mac = peer.mac_int(dut_mac)
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    sid = (mac << 16) | 0
    shm = f"/milan-dp-srpre-{os.getpid()}"
    gptp_name = f"flexptpd-srpre-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)  # noqa: F841 (kept alive for the run)
    wire = peer.Wire(a.peer, dut_mac)
    mrp = srp.Mrp(a.peer, dut_mac)
    log_path = os.path.join(a.tmp, "ctrld-srpre.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm,
                             "-N", "none", "-v"], stdout=log, stderr=log)
    seq = [0x7100]

    def probe_tx() -> None:
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                listener=peer.LISTENER_PEER, tuid=0, luid=0, seq=seq[0]))
        seq[0] += 1

    def talker(v: dict) -> bool:
        return v["attr"] in (srp.TALKER_ADVERTISE, srp.TALKER_FAILED) and v["stream_id"] == sid

    try:
        dp = {}
        for _ in range(200):
            dp = peer.milan_dp(a.dp, shm)
            if dp.get("maap_valid") == "1":
                break
            time.sleep(0.05)
        if not g.check("MAAP: a range of five addresses", dp.get("maap_valid") == "1" and dp.get("maap_count") == "5",
                       f"{dp.get('maap_valid')}/{dp.get('maap_count')}"):
            return 1
        base = int(dp["maap_base"], 16)
        domain = srp.msrp_message(srp.DOMAIN, 4, srp.vector(bytes([6, 3, 0, 2]), [srp.JOIN_IN]))
        mrp.send(srp.MSRP, srp.msrpdu(domain))
        tp = time.monotonic()
        probe_tx()
        first = mrp.wait(srp.MSRP, lambda v: talker(v) and srp.declared(v), 5.0, tp)
        if not g.check("MSRP: PROBE_TX_COMMAND to STREAM_OUTPUT 0 declares its Talker on MAAP base + 0 (Milan v1.2 "
                       "4.3.3.1)", first is not None and first["da"] == base, str(first and hex(first["da"]))):
            return 1

        # the winner announces the entity's range: B.3.6.4 compare_MAC is FALSE at the entity, which gives it up
        ta = time.monotonic()
        for _ in range(3):
            wire.sock.send(peer.eth(peer.MAAP_MC, WINNER, peer.maap_pdu(peer.MAAP_ANNOUNCE, base, 5)))
            time.sleep(0.1)
        lv = mrp.wait(srp.MSRP, lambda v: talker(v) and v["event"] == srp.LV and v["da"] == base, 5.0, ta)
        if not g.check("MSRP: the Talker on the lost destination withdrawn (Lv) within 5 s of the winning "
                       "MAAP_ANNOUNCE", lv is not None):
            return 1
        with mrp.lock:
            t_lv = min(t for t, e, f in mrp.frames if e == srp.MSRP and t >= ta
                       and any(talker(v) and v["event"] == srp.LV and v["da"] == base for v in srp.parse_msrp(f)))

        # PROBE_TX_COMMAND every 9 s, as a Controller probing the output would, until the new declaration or WAIT_S
        new, t_new, next_probe = None, None, t_lv
        while time.monotonic() < t_lv + WAIT_S:
            if time.monotonic() >= next_probe:
                probe_tx()
                next_probe += 9.0
            with mrp.lock:
                frames = [(t, f) for t, e, f in mrp.frames if e == srp.MSRP and t > t_lv]
            hits = [(t, v) for t, f in frames for v in srp.parse_msrp(f)
                    if talker(v) and srp.declared(v) and v["da"] != base]
            if hits:
                t_new, new = hits[0]
                break
            time.sleep(0.05)
        dp = peer.milan_dp(a.dp, shm)
        g.check("MAAP: another range taken", dp.get("maap_valid") == "1" and int(dp.get("maap_base", "0"), 16) != base,
                f"{dp.get('maap_valid')}/{dp.get('maap_base')}")
        gap = (t_new - t_lv) if t_new is not None else None
        g.check("MSRP: the same StreamID declared again with the new destination, MAAP's new base + 0",
                new is not None and int(dp.get("maap_base", "0"), 16) == new["da"],
                f"after {gap:.2f} s, destination {new['da']:#x}" if new else f"none in {WAIT_S:.0f} s")
        g.check("MSRP: at least two LeaveAllTime periods (2 x 10 s) between the Leave and the new declaration "
                "(IEEE 802.1Q-2018 35.2.2.8, Table 10-7)", gap is not None and gap >= 20.0,
                f"{gap:.2f} s" if gap is not None else "none")
        g.check(f"MSRP: the new declaration {WINDOW[0]:.0f} to {WINDOW[1]:.0f} s after the Leave on the "
                "wire (the owner's ruling on #951: two longest LeaveAll periods; Milan v1.2 Table 5.3)",
                gap is not None and WINDOW[0] <= gap <= WINDOW[1],
                f"{gap:.2f} s" if gap is not None else f"none in {WAIT_S:.0f} s")
    finally:
        proc.terminate()
        wait_exit(proc, 5)
        mrp.stop = True
        wire.stop = True
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
    if g.failed:
        print(open(log_path).read()[-2000:], end="")
    print(f"srp-redeclare: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
