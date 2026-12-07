#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Judge a peer-side Ethernet pcap of DUT TX under iperf + SSH load.
Capture AFTER the shaped port; a DUT tcpdump sees pre-shaper frames and
cannot prove the wire rate. No Scapy dependency. Classic pcap, Ethernet only.
"""
import argparse
from collections import defaultdict, deque
import struct


def judge(path, idle):
    with open(path, "rb") as f:
        h = f.read(24)
        formats = {b"\xd4\xc3\xb2\xa1": ("<", 1e-6), b"\xa1\xb2\xc3\xd4": (">", 1e-6),
                   b"\x4d\x3c\xb2\xa1": ("<", 1e-9), b"\xa1\xb2\x3c\x4d": (">", 1e-9)}
        endian, unit = formats[h[:4]]
        assert struct.unpack(endian + "I", h[20:24])[0] == 1, "Ethernet pcap required"
        streams = defaultdict(list)
        total = []
        while ph := f.read(16):
            sec, sub, cap, length = struct.unpack(endian + "IIII", ph)
            pkt = f.read(cap)
            assert len(pkt) == cap
            if len(pkt) < 30 or pkt[12:14] != b"\x81\x00" or pkt[16:18] != b"\x22\xf0":
                continue
            if pkt[14] >> 5 != 3 or pkt[18] not in (2, 4):
                continue
            at = sec + sub * unit
            key = (pkt[18], pkt[22:30])
            seq = pkt[20]
            rows = streams[key]
            if rows:
                assert seq == (rows[-1][1] + 1) % 256, f"loss/duplicate in {key[1].hex()}"
            rows.append((at, seq))
            total.append((at, (length + 24) * 8))  # FCS + preamble + IFG
    assert sum(k[0] == 2 for k in streams) == 4, "four AAF streams required"
    assert sum(k[0] == 4 for k in streams) == 1, "one CRF stream required"
    for (subtype, sid), rows in streams.items():
        span = rows[-1][0] - rows[0][0]
        rate = (len(rows) - 1) / span
        want = 8000 if subtype == 2 else 500
        assert span >= 10 and abs(rate / want - 1) < .02, (sid.hex(), span, rate)
        print(f"PASS wire {sid.hex()} subtype {subtype}: {rate:.2f} PDU/s, no sequence gaps")
    total.sort()
    # 1 ms windows; tolerate one MTU of credit plus one MTU at either edge
    # (pcap timestamp granularity and frame accounting). Detect unshaped bursts.
    window = deque()
    bits = 0
    for at, size in total:
        window.append((at, size)); bits += size
        while at - window[0][0] > .001:
            bits -= window.popleft()[1]
        assert bits <= idle * .001 + 3 * 1542 * 8, "aggregate wire-rate burst exceeds CBS bound"
    print("PASS wire aggregate AAF+CRF shaping bound")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pcap")
    ap.add_argument("--idle-kbps", type=int, default=71936)
    a = ap.parse_args()
    judge(a.pcap, a.idle_kbps * 1000)
