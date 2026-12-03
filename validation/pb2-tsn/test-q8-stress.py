#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Desk CBS/strict-priority model, NOT a measurement of CPSW silicon.
Four AAF streams at 8000 PDU/s each + CRF at 500 PDU/s share FIFO 7.
FIFO 0 is continuously backlogged (iperf); FIFO 1 carries 100 SSH frames/s.
A second phase bursts class A to prove the shaper bounds aggregate output.
Board acceptance is documented in docs/traffic-priority.md.
"""
from collections import deque
import heapq

IDLE = 59_648_000  # sum of SRP reservation, 8+8+4+4 AAF plus one CRF
WIRE = [258, 258, 162, 162, 70]  # octets including FCS, preamble and IFG


def run(link, seconds=2, burst=False, shaped=True):
    arrivals = []
    for stream, size in enumerate(WIRE):
        period = 125_000 if stream < 4 else 2_000_000
        for seq, at in enumerate(range(0, seconds * 1_000_000_000, period)):
            # Flush each millisecond together: same average, a real backlog.
            heapq.heappush(arrivals, (at // 1_000_000 * 1_000_000 if burst else at,
                                     7, stream, seq, size))
    for seq, at in enumerate(range(0, seconds * 1_000_000_000, 10_000_000)):
        heapq.heappush(arrivals, (at, 1, 5, seq, 128))
    expected = [seconds * 8000] * 4 + [seconds * 500, seconds * 100]
    seen = [0] * 6
    q = {7: deque(), 1: deque()}
    now = credit = 0.0  # time ns, credit bits
    departures = []
    max_delay = [0.0] * 6
    max_depth = bulk = 0
    end = seconds * 1e9
    while now < end or arrivals or q[7] or q[1]:
        while arrivals and arrivals[0][0] <= now:
            item = heapq.heappop(arrivals)
            q[item[1]].append(item)
        max_depth = max(max_depth, len(q[7]))
        if q[7] and (credit >= -1e-6 or not shaped):
            at, _, stream, seq, size = q[7].popleft()
            fifo = 7
        elif q[1]:
            at, _, stream, seq, size = q[1].popleft()
            fifo = 1
        else:
            fifo, size = 0, 1542
            bulk += 1
        dt = size * 8 / link * 1e9
        if fifo == 7:
            credit += (IDLE - link) * dt / 1e9
        elif q[7] or credit < 0:
            credit += IDLE * dt / 1e9
            if not q[7]:
                credit = min(credit, 0)
        else:
            credit = 0
        now += dt
        if fifo != 0:
            assert seq == seen[stream], (stream, seq, seen[stream])
            seen[stream] += 1
            max_delay[stream] = max(max_delay[stream], now - at)
        if fifo == 7:
            departures.append((now, size * 8))
    assert seen == expected and max_depth < 512
    assert max(max_delay[:5]) < 2_000_000, max_delay
    assert max_delay[5] < 2_000_000 and bulk > 0
    # Every interval of 100 us: CIR + at most the maximum packet and
    # credit earned during a non-preemptible interfering frame.
    allowance = 1542 * 8 * IDLE / link + max(WIRE) * 8
    left = bits = 0
    bounded = True
    for right, (at, size) in enumerate(departures):
        bits += size
        while at - departures[left][0] > 100_000:
            bits -= departures[left][1]
            left += 1
        if bits > IDLE * 100_000 / 1e9 + allowance + 1:
            bounded = False
    return bounded, bulk, max_depth, max(max_delay[:5])


def main():
    for link in (100_000_000, 1_000_000_000):
        for burst in (False, True):
            bounded, bulk, depth, delay = run(link, burst=burst)
            assert bounded
            print(f"PASS model {link//1000000} Mbit/s burst={burst}: 4x16000 AAF + 1000 CRF, "
                  f"zero loss; aggregate CBS bounded; FIFO0 {bulk} frames; "
                  f"FIFO1 SSH served; class-A max {delay/1000:.1f} us, depth {depth}")
    assert not run(1_000_000_000, burst=True, shaped=False)[0]
    print("PASS negative control: removing CBS violates the aggregate bound")


if __name__ == "__main__":
    main()
