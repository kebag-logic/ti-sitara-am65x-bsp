#!/usr/bin/env python3
# Usage: python3 maap-reprobe.py --dut IFACE --peer IFACE --ctrld BINARY
#        --dp BINARY --entity FILE --tmp DIRECTORY
# Requires the isolated veth namespace prepared by its run-netns harness.
# Reads wire traffic and daemon state; flaps the peer end; reports checks.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""maap-reprobe.py - after a link loss MAAP probes the range it held again, so every Talker keeps its destination.

The peer plays the other end of the link: it probes every STREAM_OUTPUT, so the entity declares each Talker on
MAAP base + index. Then the peer's end goes down for a second, which the entity sees as a carrier loss.

1. The range is free at the return: MAAP sends four PROBEs for the range it held and ANNOUNCEs it again
   (IEEE 1722-2016 Table B.7, note a: a range supplied with PortOperational! replaces generate_address). Every
   Talker is declared again with its old destination within REDECLARE_S of the link's return: an unchanged
   FirstValue needs no hold-off (IEEE 802.1Q-2018 35.2.2.8).
2. The range is taken at the return (a MAAP_DEFEND answers the first PROBE, Table B.7 rDefend! in PROBE): MAAP
   draws a new range, and the Talker waits out the hold-off of a changed destination, at least two LeaveAllTime
   periods after its Leave (802.1Q-2018 35.2.2.8) and within two longest LeaveAll periods (#951). The Leave is taken
   at the link loss, so both bounds count from there; HOLD_OFF_S adds the loss's detection and the capture's timing.

Exit 0 and "maap-reprobe: PASS" when every check passes.
"""
import argparse
import os
import runpy
import socket
import subprocess
import sys
import time
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import srp  # noqa: E402

DOWN_S = 1.0
REDECLARE_S = 5.0               # MAAP's four PROBEs take 1.5 to 1.8 s; the peer probes every output each second
HOLD_OFF_S = (20.0, 31.0)       # the 29.5 s hold-off from the link loss, within 802.1Q's 20 s and #951's 30 s
WAIT_S = 40.0
# the range's owner while the link was down: in PROBE, a DEFEND restarts MAAP whatever its source (IEEE 1722-2016 Table B.7)
DEFENDER = bytes.fromhex("020000000000")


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
    outputs = peer.read_conf(a.entity)["talker_stream_sources"]
    shm = f"/milan-dp-reprobe-{os.getpid()}"
    gptp_name = f"flexptpd-reprobe-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)
    wire = peer.Wire(a.peer, dut_mac)
    mrp = srp.Mrp(a.peer, dut_mac)
    log_path = os.path.join(a.tmp, "ctrld-reprobe.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm,
                             "-N", "none", "-v"], stdout=log, stderr=log)
    seq = [0x7200]
    domain = srp.msrpdu(srp.msrp_message(srp.DOMAIN, 4, srp.vector(bytes([6, 3, 0, 2]), [srp.JOIN_IN])))

    def probe_all() -> None:
        mrp.send(srp.MSRP, domain)
        for uid in range(outputs):
            wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                    listener=peer.LISTENER_PEER, tuid=uid, luid=0, seq=seq[0]))
            seq[0] += 1

    def declared_at(since: float, base: int, timeout: float) -> dict:
        """The first time each output's Talker is declared after `since` on base + its index, probing each second."""
        found, next_probe, end = {}, 0.0, time.monotonic() + timeout
        while len(found) < outputs and time.monotonic() < end:
            if time.monotonic() >= next_probe:
                probe_all()
                next_probe = time.monotonic() + 1.0
            for v_t, v in ((t, v) for t, v in values(since)):
                n = v["stream_id"] - (mac << 16)
                if 0 <= n < outputs and n not in found and srp.declared(v) and v["da"] == base + n:
                    found[n] = v_t
            time.sleep(0.05)
        return found

    def values(since: float) -> list:
        with mrp.lock:
            frames = [(t, f) for t, e, f in mrp.frames if e == srp.MSRP and t > since]
        return [(t, v) for t, f in frames for v in srp.parse_msrp(f)
                if v["attr"] in (srp.TALKER_ADVERTISE, srp.TALKER_FAILED)]

    def flap() -> tuple[float, float]:
        t_down = time.monotonic()
        subprocess.run(["ip", "link", "set", a.peer, "down"], check=True)
        time.sleep(DOWN_S)
        # the return is timed before the command, which the entity's first PROBE can beat
        t_up = time.monotonic()
        subprocess.run(["ip", "link", "set", a.peer, "up"], check=True)
        return t_down, t_up

    def maap_after(since: float) -> list:
        return [peer.parse_maap(f[14:]) for _, f in wire.all(peer.is_sub(peer.SUB_MAAP), since)]

    def wait_dp(pred, timeout: float) -> dict:
        dp, end = {}, time.monotonic() + timeout
        while time.monotonic() < end:
            dp = peer.milan_dp(a.dp, shm)
            if pred(dp):
                break
            time.sleep(0.05)
        return dp

    try:
        dp = wait_dp(lambda d: d.get("maap_valid") == "1", 10.0)
        if not g.check(f"MAAP: a range of {outputs} addresses",
                       dp.get("maap_valid") == "1" and dp.get("maap_count") == str(outputs),
                       f"{dp.get('maap_valid')}/{dp.get('maap_count')}"):
            return 1
        base = int(dp["maap_base"], 16)
        if not g.check("MSRP: every STREAM_OUTPUT probed declares its Talker on MAAP base + its index",
                       len(declared_at(time.monotonic(), base, 5.0)) == outputs):
            return 1

        # 1. the range is still free when the link returns
        t_down, t_up = flap()
        found = declared_at(t_up, base, WAIT_S)
        maap = maap_after(t_up)
        g.check("MAAP: four PROBEs for the held range at the link's return, then its ANNOUNCE (IEEE 1722-2016 "
                "Table B.7 note a)", [(m["msg"], m["start"], m["count"]) for m in maap[:5]] ==
                [(peer.MAAP_PROBE, base, outputs)] * 4 + [(peer.MAAP_ANNOUNCE, base, outputs)],
                f"held {base:#x}; then {[(m['msg'], hex(m['start'])) for m in maap[:5]]}")
        dp = peer.milan_dp(a.dp, shm)
        g.check("MAAP: the held range valid again", dp.get("maap_valid") == "1" and
                int(dp.get("maap_base", "0"), 16) == base, f"{dp.get('maap_valid')}/{dp.get('maap_base')}")
        late = max(found.values()) - t_up if len(found) == outputs else None
        g.check(f"MSRP: every Talker declared again on its old destination within {REDECLARE_S:.0f} s of the "
                "link's return (an unchanged FirstValue: IEEE 802.1Q-2018 35.2.2.8)",
                late is not None and late <= REDECLARE_S,
                f"the last after {late:.2f} s" if late is not None else
                f"{len(found)} of {outputs} in {WAIT_S:.0f} s")

        # 2. the range is taken when the link returns: its owner DEFENDs it against the first PROBE
        t_down, t_up = flap()
        first = wire.wait(lambda f: peer.is_sub(peer.SUB_MAAP, peer.MAAP_PROBE)(f) and
                          peer.parse_maap(f[14:])["start"] == base, 5.0, t_up)
        if first is not None:
            wire.sock.send(peer.eth(dut_mac, DEFENDER, peer.maap_pdu(peer.MAAP_DEFEND, base, outputs, base, outputs)))
        dp = wait_dp(lambda d: d.get("maap_valid") == "1" and int(d.get("maap_base", "0"), 16) != base, 5.0)
        moved = int(dp.get("maap_base", "0"), 16)
        g.check("MAAP: the held range probed again, then given up for a new one when defended (Table B.7 rDefend!)",
                first is not None and dp.get("maap_valid") == "1" and moved != base,
                f"{dp.get('maap_valid')}/{dp.get('maap_base')}")
        found = declared_at(t_up, moved, WAIT_S)
        gap = (min(found.values()) - t_down) if found else None
        g.check(f"MSRP: a Talker declared on the new range only {HOLD_OFF_S[0]:.0f} to {HOLD_OFF_S[1]:.0f} s after "
                "the link loss (802.1Q-2018 35.2.2.8; #951)",
                gap is not None and HOLD_OFF_S[0] <= gap <= HOLD_OFF_S[1],
                f"after {gap:.2f} s" if gap is not None else f"none in {WAIT_S:.0f} s")
    finally:
        proc.terminate()
        wait_exit(proc, 5)
        mrp.stop = True
        wire.stop = True
        log.close()
        for path in ("/dev/shm" + shm, ptp.path):
            try:
                os.unlink(path)
            except OSError:
                pass
    if g.failed:
        print(open(log_path).read()[-2000:], end="")
    print(f"maap-reprobe: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
