#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""talker-ring.py - a talker on AF_XDP keeps its socket when its outputs stop and start again.

run-netns-talker-ring.sh starts this inside a network namespace. It plays flexptpd (peer.py's status block), starts
milan-ctrld and milan-mediad's talker on AF_XDP on the DUT end of the veth pair, and reads the PDUs on the other
end. With all five outputs streaming, the outputs stop and start again twice:

  link      the DUT's end down for a second and up again, as `ip link set down` does on the board; MAAP probes the
            range it held, and the outputs start again on their old destinations
  moved     no link loss: this end announces the DUT's MAAP range from a MAC that wins IEEE 1722-2016 B.3.6.4's
            compare, and the outputs start again on the range the DUT takes instead

After each, graded:

  socket    the talker sends on the AF_XDP socket it had before (ss lists the same one): it opened none, and fell
            back to no packet socket (milan-dp's transport stays 1 copy or 2 zero copy)
  restart   each output's new run starts at sequence number 0 and skips none from there (IEEE 1722-2016 4.4.4.6);
            its PDUs are told from any sent late by their presentation time, at most the PTO ahead of the arrival.
            Arrivals are the kernel's receive times: a stall of this recorder delays no PDU
  errors    no send error from a second after the last output started again to the end of the capture

What a port that is down leaves in the ring is not graded here: the kernel's copy mode, the only one a veth has,
sends it when the port is up again. The board's driver drops it as the port opens (CPSW patch 0039); the count of
PDUs sent late, outside the PTO window of their arrival, is printed.

usage (inside the namespace): talker-ring.py --dut veth0 --peer veth1 --build DIR --entity FILE --tmp DIR
"""

from __future__ import annotations

import argparse
import errno
import functools
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import peer  # noqa: E402
import tu  # noqa: E402

AAF_SUBTYPE, CRF_SUBTYPE = 0x02, 0x04
OUTPUTS = 5                              # four AAF outputs and the CRF output
DOWN_S = 1.0                             # the DUT's end down this long
BACK_S = 12.0                            # at most this long for every output to stream again
SETTLE_S = 1.0                           # send errors are counted from this long after the last start
TAIL_S = 4.0                             # and for this long
GAP_NS = 300_000_000                     # an output that stops is silent longer than this before its start
AHEAD_MAX_NS = tu.PTO_NS + 100_000_000   # a fresh PDU's presentation time is the PTO ahead of its sending, give
                                         # or take the host's scheduling
WINNER = bytes.fromhex("020000000000")   # compare_MAC reverses the octets: wins against 02:00:00:00:00:01
SO_TIMESTAMPNS = 35                      # asm-generic/socket.h, also SCM_TIMESTAMPNS: the receive time, CLOCK_REALTIME
SEND_ERRORS = ("talker_send_errors", "talker1_send_errors", "talker2_send_errors", "talker3_send_errors",
               "crftx_send_errors")


def presented(pdu: bytes) -> int | None:
    """A PDU's presentation time, gPTP's low 32 bits: AAF's avtp_timestamp, CRF's first timestamp."""
    if pdu[0] == AAF_SUBTYPE and len(pdu) >= 16:
        return struct.unpack_from(">I", pdu, 12)[0]
    if pdu[0] == CRF_SUBTYPE and len(pdu) >= 28:
        return struct.unpack_from(">Q", pdu, 20)[0] & 0xFFFFFFFF
    return None


def record(ifname: str, talker_mac: bytes, stop: threading.Event, out: list) -> None:
    """Each AAF and CRF PDU from `talker_mac` until `stop`, as (arrival on CLOCK_REALTIME, stream ID, sequence
    number, presentation time less the arrival on gPTP time, here CLOCK_TAI: no PHC on a veth). The arrival is
    the kernel's receive time. A link going down ends no read: its one ENETDOWN is passed over."""
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(peer.ETH_P_ALL))
    s.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
    s.bind((ifname, peer.ETH_P_ALL))
    s.settimeout(0.05)
    tai_offset = time.clock_gettime_ns(time.CLOCK_TAI) - time.time_ns()
    try:
        while not stop.is_set():
            try:
                d, cmsgs, _, _ = s.recvmsg(2048, socket.CMSG_SPACE(16))
            except socket.timeout:
                continue
            except OSError as e:
                if e.errno == errno.ENETDOWN:
                    continue
                raise
            stamps = [c[2] for c in cmsgs if c[0] == socket.SOL_SOCKET and c[1] == SO_TIMESTAMPNS]
            sec, nsec = struct.unpack("qq", stamps[0][:16]) if stamps else divmod(time.time_ns(), 10**9)
            arrival = sec * 1_000_000_000 + nsec
            at = peer.avtp_at(d) if len(d) >= 34 and d[6:12] == talker_mac else None
            t = presented(d[at:]) if at is not None else None
            if t is not None:
                out.append((arrival, struct.unpack_from(">Q", d, at + 4)[0], d[at + 2],
                            tu.since(t, arrival + tai_offset)))
    finally:
        s.close()


def xdp_sockets() -> set:
    """The inodes of the namespace's AF_XDP sockets: the talker's one."""
    out = subprocess.run(["ss", "--xdp", "-a", "-e"], capture_output=True, text=True, check=False).stdout
    return set(re.findall(r"ino:(\d+)", out))


def streaming(view: dict) -> bool:
    return view.get("talker3_active") == "1" and view.get("crftx_active") == "1"


def send_errors(view: dict) -> int:
    return sum(int(view.get(k, "0")) for k in SEND_ERRORS)


def restart(g, a, dut_mac: bytes, view, what: str, stop_outputs) -> None:
    """Stop the outputs with `stop_outputs` and grade their start again (the module's docstring)."""
    sockets = xdp_sockets()
    pdus: list = []
    stop = threading.Event()
    rec = threading.Thread(target=record, args=(a.peer, dut_mac, stop, pdus))
    rec.start()
    try:
        time.sleep(1.0)
        since = time.time_ns()
        stop_outputs()
        back = time.monotonic() + BACK_S
        while not streaming(view()) and time.monotonic() < back:
            time.sleep(0.1)
        time.sleep(SETTLE_S)
        errors = send_errors(view())
        time.sleep(TAIL_S)
        current = view()
    finally:
        stop.set()
        rec.join()

    g.check(f"{what}: every output streams again", streaming(current), str(tu.starts(current)))
    g.check(f"{what}: the talker sends on the AF_XDP socket it had, transport 1 copy or 2 zero copy",
            xdp_sockets() == sockets and len(sockets) == 1 and current.get("talker_transport") in ("1", "2"),
            f"sockets {sorted(sockets)} then {sorted(xdp_sockets())}, transport {current.get('talker_transport')}")
    fresh: dict = {}
    late: dict = {}
    for arrival, sid, seq, ahead in pdus:
        if arrival <= since:
            continue
        if 0 < ahead <= AHEAD_MAX_NS:
            fresh.setdefault(hex(sid), []).append((arrival, seq))
        else:
            late[hex(sid)] = late.get(hex(sid), 0) + 1
    # an output's new run: its PDUs after the silence between its stop and its start
    runs = {}
    for sid, v in fresh.items():
        gap = next((i for i in range(1, len(v)) if v[i][0] - v[i - 1][0] > GAP_NS), 0)
        runs[sid] = [seq for _, seq in v[gap:]] if gap or v[0][0] - since > GAP_NS else [None]
    skips = {sid: [s[i] for i in range(1, len(s)) if s[i] != (s[i - 1] + 1) & 0xFF] for sid, s in runs.items()}
    g.check(f"{what}: each output's new run starts at sequence number 0 and skips none",
            len(runs) == OUTPUTS and all(s[0] == 0 for s in runs.values()) and not any(skips.values()),
            f"first {({sid: s[0] for sid, s in runs.items()})}, skipped to {skips}")
    g.check(f"{what}: no send error from {SETTLE_S:.0f} s after the start again for {TAIL_S:.0f} s",
            send_errors(current) == errors, f"{errors} then {send_errors(current)}")
    print(f"{what}: PDUs sent late, past the PTO window: {late or 'none'}")


def link_step(a) -> None:
    subprocess.run(["ip", "link", "set", a.dut, "down"], check=True)
    time.sleep(DOWN_S)
    subprocess.run(["ip", "link", "set", a.dut, "up"], check=True)


def moved_step(a, view) -> None:
    """The DUT's range announced from WINNER: the DUT yields it (IEEE 1722-2016 B.3.6.4)."""
    current = view()
    base, count = int(current["maap_base"], 16), int(current["maap_count"])
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    s.bind((a.peer, 0))
    s.send(peer.MAAP_MC + WINNER + struct.pack(">H", 0x22F0)
           + peer.maap_pdu(peer.MAAP_ANNOUNCE, base, count).ljust(46, b"\0"))
    s.close()
    away = time.monotonic() + BACK_S
    while view().get("maap_base") == current["maap_base"] and time.monotonic() < away:
        time.sleep(0.05)


def grade(g, a, dut_mac: bytes, view) -> None:
    current = {}
    for _ in range(150):
        current = view()
        if streaming(current):
            break
        time.sleep(0.1)
    if not g.check("the four AAF talkers and the CRF talker stream", streaming(current), str(tu.starts(current))):
        return
    if not g.check("the talker sends on AF_XDP (transport 1 copy, 2 zero copy)",
                   current.get("talker_transport") in ("1", "2"), f"transport {current.get('talker_transport')}"):
        return
    restart(g, a, dut_mac, view, "link", functools.partial(link_step, a))
    restart(g, a, dut_mac, view, "moved", functools.partial(moved_step, a, view))


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--build", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    dut_mac = tu.interface_mac(a.dut)
    pid = os.getpid()
    gptp, dp, block = f"flexptpd.{a.dut}", f"/milan-dp-ring-{pid}", f"/milan-media-ring-{pid}"
    log_path = Path(a.tmp) / "ring.log"
    ptp = peer.FakeFlexptpd(gptp, peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:]))
    with open(log_path, "w") as log:
        # the talker on AF_XDP TX queue 3, the inputs on packet sockets
        procs = tu.start_bridge(a, gptp, dp, block, log, ("-x", "3,-1"))
        try:
            grade(g, a, dut_mac, functools.partial(peer.milan_dp, f"{a.build}/milan-dp", dp, block))
        finally:
            tu.stop_bridge(procs, dp, block)
            ptp.close()
    if g.failed:
        print(log_path.read_text()[-3000:], end="")
    print(f"talker-ring: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
