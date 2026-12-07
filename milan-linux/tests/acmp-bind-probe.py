#!/usr/bin/env python3
# Usage: python3 acmp-bind-probe.py --dut IFACE --peer IFACE --ctrld BINARY --entity FILE --tmp DIRECTORY
# Requires the isolated veth namespace prepared by its run-netns harness.
# Reads wire traffic and reports checks.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""acmp-bind-probe.py - no PROBE_TX_COMMAND of a replaced binding follows the BIND_RX that replaced it.

The peer plays a Controller and a silent Talker. Each round binds STREAM_INPUT 0 to the talker with
talker_unique_id 19: the entity probes at once, and retries 200 ms after it took the BIND_RX
(ACMP_TMR_NO_RESP, Milan v1.2 Table 5.26). Then it binds the input again, with unique ID 20, aimed
LEAD ms before that retry is due. Milan's PROBE_TX_COMMAND carries the binding of the BIND_RX before
it (Milan v1.2 Table 5.33), so a probe of ID 19 the peer receives after its second BIND is stale.

Both BINDs and every frame of the entity are read on one packet socket with kernel timestamps; the
BINDs are sent from another, since a packet socket does not see its own sends. A round is graded
when its second BIND is stamped from 1.5 ms before the retry is due to 0.5 ms after it, the due time
being the first BIND's stamp plus 200 ms.

Before the fix, about 4 of 10 graded rounds have a stale probe, 12 to 61 us after the BIND and
mostly 30 to 45 us: the entity served the retry's timer expiry before the BIND waiting with it.
After it, a stale probe is a true crossing on the wire, a probe already leaving as the BIND
arrives: 0 to 2 in 33 to 40 rounds, 1 to 11 us after the BIND, more often on a loaded host. So
the test fails on more than MAX_LATE stale probes LATE_US or more after the BIND, or on more than
MAX_STALE stale probes in all.

Exit 0 and "acmp-bind-probe: PASS" when every check passes.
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

LEADS_MS = (1.0, 0.75, 0.5, 0.25)
ROUNDS = 10                     # per lead
MIN_GRADED = 30                 # of the 40 rounds
MAX_LATE = 2
LATE_US = 20.0
MAX_STALE = 10
WINDOW_MS = (-1.5, 0.5)         # the second BIND against the retry's due time
TMR_NO_RESP_S = 0.200
TALKER = 0x0200C0FFEE0000F0     # answers nothing
PROBE, BIND, BIND_RSP = peer.PROBE_TX_CMD, peer.BIND_RX_CMD, peer.BIND_RX_RSP
SO_TIMESTAMPNS = 35


def frame(src: bytes, listener: int, seq: int, tuid: int) -> bytes:
    f = peer.ADP_ACMP_MC + src + struct.pack(">H", 0x22F0) + peer.acmpdu(
        BIND, controller=peer.CONTROLLER, talker=TALKER, listener=listener, tuid=tuid, luid=0, seq=seq)
    return f + b"\0" * max(0, 60 - len(f))


def read(s: socket.socket, seconds: float) -> list:
    """Every ACMP frame within `seconds`: (kernel time, message type, source MAC, talker_unique_id, sequence_id)."""
    out, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            d, anc, _, _ = s.recvmsg(2048, 64)
        except socket.timeout:
            continue
        if len(d) < 70 or d[12:14] != b"\x22\xf0" or d[14] != 0xFC:
            continue
        q = peer.parse_acmp(d[14:])
        ts = next((struct.unpack("qq", c[2][:16]) for c in anc if c[1] == SO_TIMESTAMPNS), None)
        out.append(((ts[0] + ts[1] * 1e-9) if ts else time.time(), d[15] & 0x0F, d[6:12], q["tuid"], q["seq"]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    rx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    rx.bind((a.peer, 3))
    rx.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
    rx.settimeout(0.01)
    me = rx.getsockname()[4]
    tx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    tx.bind((a.peer, 0))
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    shm = f"/milan-dp-bindprobe-{os.getpid()}"
    log_path = os.path.join(a.tmp, "ctrld-bindprobe.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", "none", "-n", "-d", shm,
                             "-N", os.path.join(a.tmp, "journal.bin")], stdout=log, stderr=log)
    graded = stale = 0
    gaps = []
    seq = 0x7400
    try:
        time.sleep(2.0)
        for lead in LEADS_MS:
            for _ in range(ROUNDS):
                seq += 1
                tx.send(frame(me, eid, seq, 19))
                got = read(rx, 0.1)
                b19 = next((x for x in got if x[1] == BIND and x[2] == me and x[4] == seq), None)
                if b19 is None or not any(x[1] == PROBE and x[2] != me and x[3] == 19 for x in got):
                    continue
                due = b19[0] + TMR_NO_RESP_S
                pre = []
                rx.settimeout(0.0002)   # never block past the aim on a quiet socket
                while time.time() < due - lead / 1e3:
                    pre += read(rx, 0.0001)
                rx.settimeout(0.01)
                seq += 1
                tx.send(frame(me, eid, seq, 20))
                got = read(rx, 0.35)
                b20 = next((x for x in got if x[1] == BIND and x[2] == me and x[4] == seq), None)
                rsp = next((x for x in got if x[1] == BIND_RSP and x[2] != me and x[4] == seq), None)
                if b20 is None or rsp is None or not WINDOW_MS[0] <= (b20[0] - due) * 1e3 <= WINDOW_MS[1]:
                    continue
                graded += 1
                after = [x for x in pre + got if x[1] == PROBE and x[2] != me and x[3] == 19 and x[0] > b20[0]]
                if after:
                    stale += 1
                    gaps.append((after[0][0] - b20[0]) * 1e6)
        n = len(LEADS_MS) * ROUNDS
        g.check(f"at least {MIN_GRADED} of {n} rounds bind again within {WINDOW_MS[0]} to +{WINDOW_MS[1]} ms "
                "of the retry's due time, and are answered", graded >= MIN_GRADED, f"{graded}")
        late = sum(1 for x in gaps if x >= LATE_US)
        g.check(f"at most {MAX_LATE} graded rounds have a PROBE_TX_COMMAND of the replaced binding "
                f"{LATE_US:.0f} us or more after the BIND_RX that replaced it, and at most {MAX_STALE} after it "
                "at all (Milan v1.2 Table 5.33)", late <= MAX_LATE and stale <= MAX_STALE,
                f"{late} and {stale} of {graded}" + (", after it by " + ", ".join(f"{x:.0f}" for x in gaps) + " us"
                                                     if gaps else ""))
    finally:
        proc.terminate()
        wait_exit(proc, 5)
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
    if g.failed:
        print(open(log_path).read()[-2000:], end="")
    print(f"acmp-bind-probe: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
