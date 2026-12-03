#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""maap-yield.py - take the talker's MAAP range from it, ROUNDS times, and
time its last stream frame to the range it lost.

Each round waits until the DUT streams to its range, then announces that range
(MAAP_ANNOUNCE, IEEE 1722-2016 B.2) from a source MAC that wins compare_MAC
(B.3.6.4), so milan-ctrld yields it and probes for another. The round reads
when the announce left this interface and the last frame the talker sent to
the lost range after it (kernel receive times on this interface, both).
The range of the first round is BASE and COUNT; a later round's is the one
the DUT announces after it probed again.

Prints one line per round and exits 1 when a frame to the lost range came
more than LIMIT_MS after the announce in any round.

usage: maap-yield.py IFACE BASE COUNT ROUNDS LIMIT_MS
  BASE as 12 hex digits, the DUT's maap_base (milan-dp)
"""

import socket
import struct
import sys
import time

ETH_P_ALL = 0x0003
SO_TIMESTAMPNS = 35
MAAP_MCAST = bytes.fromhex("91e0f000ff00")
# compare_MAC reverses the octets: this station wins against 02:00:00:00:00:01
WINNER = bytes.fromhex("020000000000")
ANNOUNCE = 3
STREAM_WAIT_S = 20.0            # a round's range must carry frames by then
STEADY_FRAMES = 200             # frames to the range before the announce
TAIL_S = 0.1                    # frames to the lost range are counted this long after


def maap(mtype, start, count):
    """A MAAP PDU of IEEE 1722-2016 B.2 from WINNER, padded to 60 octets."""
    pdu = struct.pack("!BBH8s6sH6sH", 0xFE, mtype, (1 << 11) | 16, bytes(8),
                      start.to_bytes(6, "big"), count, bytes(6), 0)
    frame = MAAP_MCAST + WINNER + struct.pack("!H", 0x22F0) + pdu
    return frame + bytes(60 - len(frame))


def parse(frame):
    """(destination MAC, ethertype, payload offset), through one VLAN tag."""
    et = struct.unpack_from("!H", frame, 12)[0]
    off = 14
    if et == 0x8100 and len(frame) >= 18:
        et = struct.unpack_from("!H", frame, 16)[0]
        off = 18
    return int.from_bytes(frame[0:6], "big"), et, off


def frames(rx, until):
    """(kernel receive time, frame) until the monotonic deadline."""
    while time.monotonic() < until:
        try:
            frame, anc, _flags, _addr = rx.recvmsg(2048, 64)
        except socket.timeout:
            continue
        t = time.time()
        for level, kind, val in anc:
            if level == socket.SOL_SOCKET and kind == SO_TIMESTAMPNS and len(val) >= 16:
                sec, nsec = struct.unpack("qq", val[:16])
                t = sec + nsec / 1e9
        yield t, frame


def main():
    if len(sys.argv) != 6:
        print(__doc__, file=sys.stderr)
        return 2
    iface = sys.argv[1]
    base, count = int(sys.argv[2], 16), int(sys.argv[3])
    rounds, limit = int(sys.argv[4]), float(sys.argv[5]) / 1e3

    rx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ALL))
    rx.bind((iface, 0))
    rx.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
    rx.settimeout(0.2)
    # a second socket sends, so the first one sees the announce leave (a
    # packet socket is not shown its own frames)
    tx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    tx.bind((iface, 0))
    dut_mac = None

    bad = 0
    for r in range(1, rounds + 1):
        # the DUT streams to [base, base + count)
        seen = 0
        for t, f in frames(rx, time.monotonic() + STREAM_WAIT_S):
            dst, et, off = parse(f)
            if et == 0x22F0 and len(f) > off and f[off] in (0x02, 0x04) and base <= dst < base + count:
                dut_mac = f[6:12]
                seen += 1
                if seen >= STEADY_FRAMES:
                    break
        if seen < STEADY_FRAMES:
            print(f"round {r}: no stream to {base:012x} (+{count}) within {STREAM_WAIT_S:.0f} s")
            return 1

        tx.send(maap(ANNOUNCE, base, count))
        t_ann = None
        last = None
        after = 0
        new = None
        deadline = time.monotonic() + STREAM_WAIT_S
        for t, f in frames(rx, deadline):
            dst, et, off = parse(f)
            if et != 0x22F0 or len(f) <= off:
                continue
            if f[off] == 0xFE and f[6:12] == WINNER and t_ann is None:
                t_ann = t
            elif f[off] in (0x02, 0x04) and base <= dst < base + count:
                if t_ann is not None:
                    after += 1
                    last = t
            elif (f[off] == 0xFE and f[6:12] == dut_mac and (f[off + 1] & 0x0F) == ANNOUNCE
                  and t_ann is not None):
                start = int.from_bytes(f[off + 12:off + 18], "big")
                n = struct.unpack_from("!H", f, off + 18)[0]
                if start != base:
                    new = (start, n)
            if t_ann is not None and new is not None and t > t_ann + TAIL_S:
                break
        if t_ann is None:
            print(f"round {r}: the announce was not seen leaving {iface}")
            return 1
        lag = (last - t_ann) if last is not None else 0.0
        ok = lag <= limit
        bad += not ok
        print(f"round {r}: {'ok' if ok else 'LATE'}: {after} frames to the lost range "
              f"{base:012x} (+{count}) after the announce, the last at +{lag * 1e3:.3f} ms "
              f"(limit {limit * 1e3:.1f} ms)")
        if new is None:
            print(f"round {r}: the DUT announced no new range within {STREAM_WAIT_S:.0f} s")
            return 1
        base, count = new
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
