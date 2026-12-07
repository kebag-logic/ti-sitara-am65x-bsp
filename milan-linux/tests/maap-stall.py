#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""maap-stall.py - MAAP's PROBEs from a milan-ctrld whose boot met a slow
medium (tests/run-netns-maap-stall.sh).

It captures on IFACE, starts COMMAND (milan-ctrld, preloaded by the caller)
with its output appended to LOG, and records each MAAP PROBE and ANNOUNCE as
the kernel stamped its arrival (SO_TIMESTAMPNS) for SECONDS, then stops the
program. IEEE 1722-2016 B.3.4
and Table B.7: the first PROBE starts the probe timer, MAAP_PROBE_INTERVAL_BASE
(500 ms) plus up to MAAP_PROBE_INTERVAL_VARIATION (100 ms), and each PROBE
after it is sent when the timer expires; so every gap between PROBEs is 500
to 600 ms, graded with tests/peer.py's +/-20 ms for the host.

usage: maap-stall.py IFACE SECONDS LOG -- COMMAND [ARGS...]
Exit 0 when at least two PROBEs came and every gap is 480 to 620 ms.
"""

from __future__ import annotations

import signal
import socket
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import time

SO_TIMESTAMPNS = 35
MAAP_PROBE, MAAP_ANNOUNCE = 1, 3


def main() -> int:
    if len(sys.argv) < 6 or sys.argv[4] != "--":
        print(__doc__)
        return 2
    ifname, seconds, log, command = sys.argv[1], float(sys.argv[2]), sys.argv[3], sys.argv[5:]
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    s.bind((ifname, 3))
    s.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
    s.settimeout(0.05)
    t0 = time.time_ns()
    out = open(log, "a")
    proc = subprocess.Popen(command, stdout=out, stderr=out)
    probes: list[int] = []
    announces: list[int] = []
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            try:
                d, anc, _flags, _addr = s.recvmsg(2048, 64)
            except socket.timeout:
                continue
            if len(d) < 16 or d[12:14] != b"\x22\xf0" or d[14] != 0xFE:
                continue
            stamp = time.time_ns()
            for level, kind, data in anc:
                if level == socket.SOL_SOCKET and kind == SO_TIMESTAMPNS:
                    sec, ns = struct.unpack("qq", data[:16])
                    stamp = sec * 1_000_000_000 + ns
            msg = d[15] & 0x0F
            if msg == MAAP_PROBE:
                probes.append(stamp)
            elif msg == MAAP_ANNOUNCE:
                announces.append(stamp)
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            wait_exit(proc, 5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        out.close()
    gaps = [round((probes[i + 1] - probes[i]) / 1e6) for i in range(len(probes) - 1)]
    first = f"{(probes[0] - t0) / 1e6:.0f} ms" if probes else "none"
    ok = len(probes) >= 2 and all(480 <= g <= 620 for g in gaps)
    print(f"maap-stall: first PROBE {first} after the start; {len(probes)} PROBEs, {len(announces)} ANNOUNCEs;"
          f" gaps {gaps} ms (500 to 600, +/-20)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
