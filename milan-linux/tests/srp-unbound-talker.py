#!/usr/bin/env python3
# Usage: python3 srp-unbound-talker.py --dut IFACE --peer IFACE --ctrld BINARY
#        --dp BINARY --entity FILE --tmp DIRECTORY
# Requires the isolated veth namespace prepared by its run-netns harness.
# Reads wire traffic and daemon state; writes receipts and reports checks.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""srp-unbound-talker.py - a STREAM_INPUT bound to a stream whose Talker Advertise was declared while nothing bound it.

The peer plays a bridge port: as an AVB bridge does, it declares each Talker Advertise once, and declares it again
only at a LeaveAll, its own (never during the test) or one it receives (IEEE 802.1Q-2018 10.7.9, rLA!).

A full participant registers every declaration it receives (10.7.8), so the entity registers the Advertise although
no sink binds its StreamID yet. When the BIND_RX comes, it declares Listener Ready at once (Milan v1.2 5.3.8.5), from
that registration: within 2 s, with no LeaveAll from the entity (10.7.9: a LeaveAll comes only from the
leavealltimer, 10 to 15 s, Milan v1.2 Table 4.3), so with no declaration again from the peer.

Before the target, the peer also declares 80 other Talkers no sink binds: more than the pool keeps for them. The
bound side must not lack a block for its own attributes.

Exit 0 and "srp-unbound-talker: PASS" when both checks pass.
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
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import srp  # noqa: E402

OTHERS = 80                     # unbound Talkers declared besides the target, more than the pool keeps for them
OTHERS_FIRST = 0x0200000099990000


def leave_alls(mrp, since):
    """The times of the entity's MSRPDUs carrying a LeaveAll in any VectorAttribute, a value-less one too."""
    out = []
    with mrp.lock:
        frames = [(t, f) for t, e, f in mrp.frames if e == srp.MSRP and t >= since]
    for t, pdu in frames:
        p = 1
        while p + 4 <= len(pdu) and pdu[p] != 0:
            alen, llen = pdu[p + 1], struct.unpack_from(">H", pdu, p + 2)[0]
            q, end = p + 4, p + 4 + llen
            while q + 2 <= end:
                hdr = struct.unpack_from(">H", pdu, q)[0]
                if hdr == 0:
                    break
                n = hdr & 0x1FFF
                if hdr >> 13:
                    out.append(t)
                q += 2 + alen + (n + 2) // 3 + ((n + 3) // 4 if pdu[p] == srp.LISTENER else 0)
            p = end
    return out


def advertise(stream: int, dest_mac: int, n: int = 1) -> bytes:
    """A Talker Advertise message: n consecutive StreamIDs and destinations from these, JoinIn each."""
    first = struct.pack(">Q", stream) + dest_mac.to_bytes(6, "big") + struct.pack(">HHHBI", 2, 217, 1,
                                                                                   srp.PRIORITY_AND_RANK, 0)
    return srp.msrp_message(srp.TALKER_ADVERTISE, 25, srp.vector(first, [srp.JOIN_IN] * n))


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
    shm = f"/milan-dp-srpub-{os.getpid()}"
    gptp_name = f"flexptpd-srpub-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)  # noqa: F841 (kept alive for the run)
    wire = peer.Wire(a.peer, dut_mac)
    mrp = srp.Mrp(a.peer, dut_mac)
    log_path = os.path.join(a.tmp, "ctrld-srpub.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm,
                             "-N", "none", "-v"], stdout=log, stderr=log)
    try:
        for _ in range(200):
            if peer.milan_dp(a.dp, shm).get("maap_valid") == "1":
                break
            time.sleep(0.05)
        domain = srp.msrp_message(srp.DOMAIN, 4, srp.vector(struct.pack(">BBH", 6, 3, 2), [srp.JOIN_IN]))
        stream = peer.PEER_STREAM
        # the bridge's Domain and the target's Advertise, then 80 others, each declared once while nothing binds them
        mrp.send(srp.MSRP, srp.msrpdu(domain, advertise(stream, peer.PEER_STREAM_DMAC)))
        time.sleep(0.2)
        mrp.send(srp.MSRP, srp.msrpdu(advertise(OTHERS_FIRST, 0x91E0F000F000, OTHERS)))
        time.sleep(1.0)
        t0 = time.monotonic()
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.BIND_RX_CMD, controller=peer.CONTROLLER,
                                                talker=peer.TALKER_PEER, listener=eid, tuid=0, luid=0, seq=0x7700))
        lst, answered, redeclared = None, False, False
        end = t0 + 4.0
        while time.monotonic() < end and lst is None:
            # answer the ACMP probe of the talker, as the talker would
            pr = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, peer.PROBE_TX_CMD)(f)
                           and peer.parse_acmp(f[14:])["luid"] == 0, 0.05, t0)
            if pr is not None and not answered:
                q = peer.parse_acmp(pr[1][14:])
                wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_RSP, stream_id=stream, controller=q["controller"],
                                                        talker=peer.TALKER_PEER, listener=eid, tuid=q["tuid"],
                                                        luid=q["luid"], dmac=peer.PEER_STREAM_DMAC, seq=q["seq"],
                                                        vlan=2))
                answered = True
            # a bridge declares again at a LeaveAll it receives (rLA!): only then
            if not redeclared and leave_alls(mrp, t0):
                redeclared = True
                mrp.send(srp.MSRP, srp.msrpdu(domain, advertise(stream, peer.PEER_STREAM_DMAC)))
            lst = mrp.wait(srp.MSRP, lambda v: v["attr"] == srp.LISTENER and v["stream_id"] == stream
                           and srp.declared(v) and v["decl"] == srp.READY, 0.05, t0)
        took = time.monotonic() - t0
        la = leave_alls(mrp, t0)
        la_in = [t for t in la if t - t0 < 2.0]
        g.check("MSRP: no LeaveAll from the entity in the 2 s after BIND_RX (802.1Q-2018 10.7.9: only from the "
                "leavealltimer)", not la_in, f"one after {la_in[0] - t0:.2f} s" if la_in else "none")
        g.check(f"MSRP: Listener Ready within 2 s of BIND_RX, from the Advertise registered while unbound, beside "
                f"{OTHERS} other unbound Talkers (802.1Q-2018 10.7.8; Milan v1.2 5.3.8.5)",
                lst is not None and took < 2.0 and not redeclared,
                (f"after {took:.2f} s" if lst else "none in 4 s") + (", after the peer declared again" if redeclared
                                                                    else ""))
    finally:
        proc.terminate()
        wait_exit(proc, 5)
        mrp.stop = True
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
    if g.failed:
        print(open(log_path).read()[-2000:], end="")
    print(f"srp-unbound-talker: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
