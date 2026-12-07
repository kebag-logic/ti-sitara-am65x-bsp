#!/usr/bin/env python3
# Usage: python3 srp-leave-after-leaveall.py --dut IFACE --peer IFACE --ctrld BINARY
#        --dp BINARY --entity FILE --tmp DIRECTORY
# Requires the isolated veth namespace prepared by its run-netns harness.
# Reads wire traffic and daemon state; writes receipts and reports checks.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""srp-leave-after-leaveall.py - a Listener withdrawn just after the entity's own LeaveAll is still sent as a Leave.

The peer plays a Talker and a Controller. It keeps its Talker Advertise and the SR class A Domain declared, binds
STREAM_INPUT 0 to its stream and answers the probe, so the entity declares Listener Ready. Then it waits for the
entity's next LeaveAll, an MRPDU that also carries the Listener's Join (txLA!, IEEE 802.1Q-2018 Table 10-3), and
unbinds the input within the JoinTime after it, before the entity's next transmit opportunity. The peer registered
the Listener from that very MRPDU, so only a Leave (Lv) withdraws it: the entity must send one within 1 s.

A round counts when the UNBIND_RX_RESPONSE comes within 150 ms of the LeaveAll, inside the JoinTime (200 ms); a
slower round is repeated. Three rounds are graded.

Exit 0 and "srp-leave-after-leaveall: PASS" when every check passes.
"""
import argparse
import os
import socket
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import srp  # noqa: E402

ROUNDS = 3
ATTEMPTS = 6
WINDOW_S = 0.150                # the UNBIND_RX_RESPONSE after the LeaveAll, inside the 200 ms JoinTime
LEAVEALL_WAIT_S = 20.0          # the entity's LeaveAll period is 10 to 15 s (IEEE 802.1Q-2018 Table 10-7: 1.5x)
LV_WAIT_S = 1.0


def leave_all_types(pdu: bytes) -> set:
    """The attribute types whose Message in an MSRPDU carries a LeaveAll (IEEE 802.1Q-2018 10.8.2.6)."""
    out, p = set(), 1
    while p + 4 <= len(pdu) and pdu[p] != 0:
        attr, alen, llen = pdu[p], pdu[p + 1], struct.unpack_from(">H", pdu, p + 2)[0]
        q, end = p + 4, p + 4 + llen
        while q + 2 <= end:
            hdr = struct.unpack_from(">H", pdu, q)[0]
            if hdr == 0:
                break
            n = hdr & 0x1FFF
            if hdr >> 13:
                out.add(attr)
            q += 2 + alen + (n + 2) // 3 + ((n + 3) // 4 if attr == srp.LISTENER else 0)
        p = end
    return out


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
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    stream = peer.PEER_STREAM
    shm = f"/milan-dp-srpla-{os.getpid()}"
    gptp_name = f"flexptpd-srpla-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)  # noqa: F841 (kept alive for the run)
    wire = peer.Wire(a.peer, dut_mac)
    wire.control_only()
    mrp = srp.Mrp(a.peer, dut_mac)
    log_path = os.path.join(a.tmp, "ctrld-srpla.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm,
                             "-N", "none", "-v"], stdout=log, stderr=log)
    domain = srp.msrp_message(srp.DOMAIN, 4, srp.vector(bytes([6, 3, 0, 2]), [srp.JOIN_IN]))
    talker = srp.msrp_message(srp.TALKER_ADVERTISE, 25, srp.vector(
        srp.talker_value(srp.TALKER_ADVERTISE, stream, peer.PEER_STREAM_DMAC, srp.PEER_LATENCY_NS), [srp.JOIN_IN]))
    declaring = [True]

    def declare() -> None:
        # the peer's declarations, often enough that the entity's LeaveAll never ages them out (LeaveTime 5 s)
        while declaring[0]:
            mrp.send(srp.MSRP, srp.msrpdu(domain, talker))
            time.sleep(0.5)

    seq = [0x7300]

    def acmp(msg: int) -> float:
        t = time.monotonic()
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(msg, controller=peer.CONTROLLER, talker=peer.TALKER_PEER,
                                                listener=eid, tuid=0, luid=0, seq=seq[0]))
        seq[0] += 1
        return t

    def listener(v: dict) -> bool:
        return v["attr"] == srp.LISTENER and v["stream_id"] == stream

    def bind() -> bool:
        """STREAM_INPUT 0 bound to the peer's stream, its probe answered, its Listener Ready declared."""
        t = acmp(peer.BIND_RX_CMD)
        pr = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, peer.PROBE_TX_CMD)(f)
                       and peer.parse_acmp(f[14:])["luid"] == 0, 2.0, t)
        if pr is None:
            return False
        q = peer.parse_acmp(pr[1][14:])
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_RSP, stream_id=stream, controller=q["controller"],
                                                talker=peer.TALKER_PEER, listener=eid, tuid=q["tuid"],
                                                luid=q["luid"], dmac=peer.PEER_STREAM_DMAC, seq=q["seq"], vlan=2))
        return mrp.wait(srp.MSRP, lambda v: listener(v) and srp.declared(v) and v["decl"] == srp.READY,
                        4.0, t) is not None

    threading.Thread(target=declare, daemon=True).start()
    try:
        dp = {}
        for _ in range(200):
            dp = peer.milan_dp(a.dp, shm)
            if dp.get("srp") == "1":
                break
            time.sleep(0.05)
        if not g.check("datapath: SRP attached (srp=1)", dp.get("srp") == "1", str(dp.get("srp"))):
            return 1
        graded = 0
        for attempt in range(ATTEMPTS):
            if graded == ROUNDS:
                break
            if not g.check(f"attempt {attempt + 1}: STREAM_INPUT 0 bound, its Listener Ready declared "
                           "(Milan v1.2 4.3.3.2)", bind()):
                return 1
            # the entity's next LeaveAll that carries the Listener's declaration
            since = time.monotonic()
            seen, t_la = 0, None
            while t_la is None and time.monotonic() < since + LEAVEALL_WAIT_S:
                with mrp.lock:
                    frames = mrp.frames[seen:]
                    seen = len(mrp.frames)
                for t, e, f in frames:
                    if e == srp.MSRP and t >= since and srp.LISTENER in leave_all_types(f) \
                            and any(listener(v) and srp.declared(v) for v in srp.parse_msrp(f)):
                        t_la = t
                        break
                if t_la is None:
                    time.sleep(0.002)
            if not g.check(f"attempt {attempt + 1}: the entity's LeaveAll carries the Listener's Join "
                           "(txLA!, IEEE 802.1Q-2018 Table 10-3)", t_la is not None,
                           "" if t_la is not None else f"none in {LEAVEALL_WAIT_S:.0f} s"):
                return 1
            t_unbind = acmp(peer.UNBIND_RX_CMD)
            rsp = wire.wait(peer.is_sub(peer.SUB_ACMP, peer.UNBIND_RX_RSP), 1.0, t_unbind)
            if rsp is None or rsp[0] - t_la > WINDOW_S:
                print(f"[----] attempt {attempt + 1}: the UNBIND_RX_RESPONSE "
                      f"{'missing' if rsp is None else f'{(rsp[0] - t_la) * 1e3:.0f} ms after the LeaveAll'}, "
                      f"not within {WINDOW_S * 1e3:.0f} ms: not graded", flush=True)
                mrp.wait(srp.MSRP, lambda v: listener(v) and v["event"] == srp.LV, LV_WAIT_S, t_unbind)
                continue
            graded += 1
            lv = None
            end = t_unbind + LV_WAIT_S
            while lv is None and time.monotonic() < end:
                with mrp.lock:
                    lv = next((t for t, e, f in mrp.frames if e == srp.MSRP and t >= t_la and
                               any(listener(v) and v["event"] == srp.LV for v in srp.parse_msrp(f))), None)
                time.sleep(0.01)
            g.check(f"round {graded}: the Listener unbound {(rsp[0] - t_la) * 1e3:.1f} ms after the entity's "
                    f"LeaveAll leaves (Lv) within {LV_WAIT_S:.0f} s of the UNBIND_RX_COMMAND",
                    lv is not None, f"Lv {lv - t_unbind:.3f} s after it" if lv is not None else "no Lv")
        g.check(f"{ROUNDS} rounds graded in {ATTEMPTS} attempts", graded == ROUNDS, str(graded))
    finally:
        declaring[0] = False
        proc.terminate()
        try:
            wait_exit(proc, 5)
        except subprocess.TimeoutExpired:
            # Pool load can leave AF_PACKET teardown in kernel D-state.
            # SIGKILL is pending until that wait ends. Keep the ownership,
            # and never remove the test's resources before confirmed reap.
            print(f"[INFO] cleanup: pid {proc.pid} still exiting; SIGKILL and bounded 60 s drain", flush=True)
            proc.kill()
            proc.wait(60)
        mrp.stop = True
        wire.stop = True
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
    if g.failed:
        print(open(log_path).read()[-2000:], end="")
    print(f"srp-leave-after-leaveall: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
