#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""pace.py - a late wake of the talker never sends two PDUs of one stream closer than the pace.

A Talker sends each stream's frames as a credit-based shaper of that stream alone would (IEEE 802.1Q-2018 34.6.1,
Figure 34-1: MaxIntervalFrames, 1 here, per class measurement interval). Such a shaper lets a frame go early by
the credit it can hold, hiCredit / idleSlope = maxInterferenceSize / portTransmitRate (Annex L): the time a
1522-octet frame takes on the link. So after a late wake the talker catches up by at most that much a slot, the
pace: no two PDUs of one stream closer than 125 us less it. On a 1 Gb/s link or faster that is at most 9 PDUs of a
stream in any 1 ms. The regression fixture checks this bound.

milan-mediad streams on the DUT side of a veth pair (run-netns-talker.sh). This stops it (SIGSTOP) for STALL_S,
STALLS times, so its next wake is that late, with N slots owed, and records the peer side with the kernel's
receive time (SO_TIMESTAMPNS). It checks that milan-mediad paces at what the DUT side's link rate gives; that every
stall shows on the wire; that an AAF stream catches up at the pace, the median of the CATCH_UP gaps after each
stall 125 us less the pace, to TOLERANCE_NS; that it has at most 9 PDUs (the CRF stream 2) in any 1 ms; and that
no two PDUs of a stream are closer than 125 us less the pace, less HOST_NS. The talker spaces its sends; on this
host, with no real-time priority, the kernel's softirqs then run inside a send or a receive and move a PDU's time
on the wire by up to HOST_NS (90 us seen), which a PDU after it on time sees as a shorter gap.

It also checks that the talker sleeps out its pace waits: over CPU_WINDOW_S of each catch-up its thread is on its
CPU (/proc schedstat) at most CPU_SHARE_MAX of the time (the median of the stalls). A pace wait spun whole holds
the CPU for all of a catch-up, and a NAPI thread that shares that CPU below the talker's priority (AF_XDP, a
board with AVB_NAPI_A_TX_PRIO empty; the shipped one puts it above) then takes none of the PDUs the talker posts
until the catch-up ends, and all of them at once.

usage: pace.py DUT_IFACE PEER_IFACE MEDIAD_PID MEDIAD_LOG
"""

import array
import fcntl
import os
import re
import signal
import socket
import struct
import sys
import threading
import time

SLOT_NS = 125_000
MAX_FRAME_OCTETS = 1522         # maxInterferenceSize: a VLAN-tagged maximum-size frame (cbs_qdisc.h)
STALLS = 6
STALL_S = 0.003                 # 24 slots owed at each wake after
STALL_EVERY_S = 0.4             # room to catch up at the pace in between, at 10 Gb/s too
HOST_NS = 100_000               # this host's kernel inside a send and a receive (the docstring)
CATCH_UP = 20                   # the gaps after a stall whose median is the pace's
TOLERANCE_NS = 5_000
WINDOW_NS = 1_000_000
MOST = {0x02: 9, 0x04: 2}       # PDUs of a stream in any 1 ms: AAF, CRF (the kit's)
CPU_WINDOW_S = 0.005            # 40 slots of a catch-up (one of 24 slots owed lasts some 30 ms at 1 Gb/s)
CPU_SHARE_MAX = 0.6             # its waits slept: well under a wait spun whole (all of the window)
SIOCETHTOOL, ETHTOOL_GSET = 0x8946, 1
ETH_P_ALL, ETH_P_TSN, SO_TIMESTAMPNS = 3, 0x22F0, 35


def link_bps(ifname: str) -> int:
    """The interface's link rate (ETHTOOL_GSET), 1 Gb/s when it reports none, as milan-mediad takes it."""
    cmd = array.array("B", struct.pack("I", ETHTOOL_GSET) + bytes(40))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        fcntl.ioctl(s.fileno(), SIOCETHTOOL, struct.pack("16sP", ifname.encode(), cmd.buffer_info()[0]))
    except OSError:
        return 1_000_000_000
    finally:
        s.close()
    speed, speed_hi = struct.unpack_from("H", cmd, 12)[0], struct.unpack_from("H", cmd, 28)[0]   # struct ethtool_cmd
    mbps = speed | speed_hi << 16
    return mbps * 1_000_000 if 0 < mbps < 0xFFFFFFFF else 1_000_000_000


def record(ifname: str, src: bytes, seconds: float, out: dict) -> None:
    """Each AAF and CRF stream's PDUs from `src`: {stream_id: (subtype, [receive time ns, ...])}."""
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ALL))
    s.bind((ifname, ETH_P_ALL))
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16 << 20)
    s.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
    s.settimeout(0.1)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            d, anc, _flags, addr = s.recvmsg(2048, 1024)
        except socket.timeout:
            continue
        if addr[2] == socket.PACKET_OUTGOING or d[6:12] != src:
            continue
        at = 18 if d[12:14] == b"\x81\x00" else 14
        if struct.unpack(">H", d[at - 2:at])[0] != ETH_P_TSN or len(d) < at + 12 or d[at] not in MOST:
            continue                    # ADP and MAAP come from the same address
        ts = next((struct.unpack("qq", v[:16]) for lv, k, v in anc
                   if lv == socket.SOL_SOCKET and k == SO_TIMESTAMPNS), None)
        if ts is None:
            continue
        sid = d[at + 4:at + 12].hex()
        out.setdefault(sid, (d[at], []))[1].append(ts[0] * 1_000_000_000 + ts[1])
    s.close()


def talker_tid(pid: int):
    """milan-mediad's talker thread (its name), or None."""
    for tid in os.listdir(f"/proc/{pid}/task"):
        try:
            with open(f"/proc/{pid}/task/{tid}/comm") as f:
                if f.read().strip() == "milan-talker":
                    return int(tid)
        except OSError:
            continue
    return None


def oncpu_ns(pid: int, tid: int):
    """The thread's time on a CPU so far (/proc/<pid>/task/<tid>/schedstat, its first field), or None."""
    try:
        with open(f"/proc/{pid}/task/{tid}/schedstat") as f:
            return int(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def most_in_window(t: list) -> int:
    most, lo = 0, 0
    for hi in range(len(t)):
        while t[hi] - t[lo] >= WINDOW_NS:
            lo += 1
        most = max(most, hi - lo + 1)
    return most


def main() -> int:
    dut, peer, pid, log = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    # /sys/class/net is the host's inside `unshare -rn`, so ask a socket
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((dut, 0))
    src = probe.getsockname()[4]
    probe.close()
    rate = link_bps(dut)
    pace = MAX_FRAME_OCTETS * 8 * 1_000_000_000 // rate
    floor_ns = SLOT_NS - pace - HOST_NS
    seconds = STALLS * STALL_EVERY_S + 0.5
    pdus: dict = {}
    rec = threading.Thread(target=record, args=(peer, src, seconds, pdus))
    rec.start()
    time.sleep(0.3)
    tid = talker_tid(pid)
    shares = []
    for _ in range(STALLS):
        os.kill(pid, signal.SIGSTOP)
        time.sleep(STALL_S)
        os.kill(pid, signal.SIGCONT)
        if tid is not None:
            c0, w0 = oncpu_ns(pid, tid), time.monotonic_ns()
            time.sleep(CPU_WINDOW_S)
            c1, w1 = oncpu_ns(pid, tid), time.monotonic_ns()
            if c0 is not None and c1 is not None:
                shares.append((c1 - c0) / (w1 - w0))
        time.sleep(STALL_EVERY_S - STALL_S - CPU_WINDOW_S)
    rec.join()

    failed = 0

    def check(name: str, ok: bool, detail: str) -> None:
        nonlocal failed
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        failed += 0 if ok else 1

    said = re.findall(r"paced at (\d+) ns", open(log, errors="replace").read())
    check(f"milan-mediad paces at a 1522-octet frame's time at {dut}'s {rate // 1_000_000} Mb/s: {pace} ns "
          "(IEEE 802.1Q-2018 Annex L hiCredit / idleSlope)", said[-1:] == [str(pace)],
          f"milan-mediad says {said[-1] if said else 'nothing'}")
    check("PDUs recorded", bool(pdus), f"{sum(len(t) for _, t in pdus.values())} PDUs of {len(pdus)} streams")
    share = sorted(shares)[len(shares) // 2] if shares else None
    check(f"the talker sleeps out its pace waits: on its CPU at most {CPU_SHARE_MAX:.0%} of the first "
          f"{CPU_WINDOW_S * 1000:.0f} ms of a catch-up (the median of the {STALLS} stalls)",
          len(shares) == STALLS and share <= CPU_SHARE_MAX,
          "no milan-talker thread" if tid is None else
          f"{STALLS - len(shares)} stalls without its /proc schedstat" if len(shares) < STALLS else
          f"shares {[round(x, 2) for x in shares]}")
    for sid, (subtype, t) in sorted(pdus.items()):
        gaps = [b - a for a, b in zip(t, t[1:])]
        if not gaps:
            check(f"stream {sid}", False, "fewer than 2 PDUs")
            continue
        after = [i + 1 for i, g in enumerate(gaps) if g >= STALL_S * 1e9 * 0.8]
        what = "CRF" if subtype == 0x04 else "AAF"
        check(f"{what} stream {sid}: each of the {STALLS} stalls ({STALL_S * 1000:.0f} ms, {STALL_S * 8000:.0f} slots "
              "owed at the wake after) on the wire", len(after) >= STALLS,
              f"{len(after)} gaps of {STALL_S * 800:.1f} ms or more")
        if subtype == 0x02:
            medians = [sorted(gaps[i:i + CATCH_UP])[CATCH_UP // 2] for i in after if i + CATCH_UP <= len(gaps)]
            check(f"AAF stream {sid}: after each stall, the owed slots at the pace: the median of the {CATCH_UP} gaps "
                  f"after it 125 us less the pace, {SLOT_NS - pace} ns, +/- {TOLERANCE_NS // 1000} us",
                  len(medians) >= STALLS and all(abs(m - (SLOT_NS - pace)) <= TOLERANCE_NS for m in medians),
                  f"medians {medians} ns")
        check(f"{what} stream {sid}: no two PDUs closer than 125 us less the pace ({SLOT_NS - pace} ns), less "
              f"{HOST_NS // 1000} us of this host's kernel", min(gaps) >= floor_ns,
              f"smallest gap {min(gaps)} ns, {sum(1 for g in gaps if g < floor_ns)} under {floor_ns} ns")
        most = most_in_window(t)
        check(f"{what} stream {sid}: at most {MOST.get(subtype, 9)} PDUs in any 1 ms (IEEE 802.1Q-2018 34.6.1)",
              most <= MOST.get(subtype, 9), f"{most} at most")
    print(f"pace: {'PASS' if failed == 0 else 'FAIL'} ({failed} failed)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
