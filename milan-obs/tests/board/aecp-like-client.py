#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""Controller side of the AECP-like request loop: one request in flight, like
an AEM command and its response, every interval; prints the round-trip
distribution, and with <raw> also every round trip in us, one per line, in
send order (for ab-compare.py).
usage: aecp-like-client.py <host> <port> <count> <interval_ms> <label> [<raw>]"""
import socket, struct, sys, time

host, port, label = sys.argv[1], int(sys.argv[2]), sys.argv[5]
count, ivl = int(sys.argv[3]), float(sys.argv[4])
raw = sys.argv[6] if len(sys.argv) > 6 else None
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(1.0)
rtt, lost = [], 0
time.sleep(0.2)
for seq in range(count):
    t0 = time.perf_counter_ns()
    s.sendto(struct.pack("!IQ", seq, t0) + bytes(52), (host, port))
    while True:
        try:
            d, _ = s.recvfrom(1500)
        except socket.timeout:
            lost += 1
            break
        if struct.unpack("!I", d[:4])[0] == seq:
            rtt.append((time.perf_counter_ns() - t0) / 1e3)
            break
    time.sleep(max(0.0, ivl / 1e3 - (time.perf_counter_ns() - t0) / 1e9))
if raw:
    with open(raw, "w") as f:
        f.writelines(f"{x:.1f}\n" for x in rtt)
rtt.sort()
q = lambda p: rtt[min(len(rtt) - 1, int(p * len(rtt)))] if rtt else float("nan")
print(f"[{label}] aecp-like n={len(rtt)} lost={lost} rtt_us p50={q(0.5):.0f} p99={q(0.99):.0f} "
      f"p999={q(0.999):.0f} max={rtt[-1] if rtt else float('nan'):.0f}")
