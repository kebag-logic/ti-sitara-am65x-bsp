#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Desk CBS/strict-priority model, NOT a measurement of CPSW silicon.
Four AAF streams at 8000 PDU/s each + CRF at 500 PDU/s share FIFO 7 (class A,
the only shaped FIFO). The shared channel (FIFO 4) is continuously backlogged
with bulk (iperf) and carries 100 SSH frames/s: in front of its ring a prio
qdisc serves SSH (interactive) before bulk, and the ring holds at most
BQL_BYTES once admitted (BQL stops the queue only past its limit); the DMA
completes a frame when it has read it into the port FIFO, so up to FIFO_BYTES
more of bulk can wait there (docs/traffic-priority.md).
A second phase bursts class A to prove the shaper bounds aggregate output.
The SSH delay must stay within the bound derived from BQL_BYTES + FIFO_BYTES;
without the prio qdisc (SSH behind iperf's backlog in one FIFO) it does not.
Board acceptance is documented in docs/traffic-priority.md.
"""
from collections import deque
import heapq
import random

IDLE = 59_648_000  # sum of SRP reservation, 8+8+4+4 AAF plus one CRF
WIRE = [258, 258, 162, 162, 70]  # octets including FCS, preamble and IFG
BULK_WIRE, BULK_LEN = 1542, 1514  # wire octets, and the octets BQL and the FIFO count
SSH_WIRE, SSH_LEN = 128, 100
BQL_BYTES = 3028  # avb-shaper.sh's limit_max on the shared queue
FIFO_BYTES = 17 * 1024  # the whole port TX FIFO, 17 1 KB blocks (TRM 12.3.1.4.6.5), conservatively
QDISC_BACKLOG = 1000  # iperf keeps the qdisc's queue full (txqueuelen)
MIN_IP_LEN = 42  # Ethernet + IPv4 + UDP, no payload: the shortest frame any user sends
MIN_RAW_LEN = 14  # a packet socket's bare header (CAP_NET_RAW, root only)


def wire(n):
    # octets on the wire, untagged: the hardware pads to 60, then FCS, preamble, IFG
    return max(n, 60) + 24


def bql_admit(sizes, limit=BQL_BYTES):
    """The frames the driver takes before BQL stops the queue, no completion
    meanwhile: the driver reports skb->len (before the hardware pads it), and
    BQL stops the queue only once the bytes queued exceed the limit."""
    queued = 0
    taken = []
    for n in sizes:
        if queued > limit:
            break
        taken.append(n)
        queued += n
    return taken


def ring_worst(min_len, limit=BQL_BYTES, max_len=BULK_LEN):
    """The most wire octets ahead in the ring: frames whose bytes stay within
    the limit, then one more frame of the largest size. Exact: a frame of 120
    bytes or more never helps, two of half its size take more wire."""
    best = [0] + [-1] * limit
    for b in range(1, limit + 1):
        for n in range(min_len, min(b, 119) + 1):
            if best[b - n] >= 0:
                best[b] = max(best[b], best[b - n] + wire(n))
    return max(best) + wire(max_len)


def check_ring_bound():
    us = lambda octets: octets * 8 / 1000  # at 1 Gbit/s
    full = bql_admit([BULK_LEN] * 10)
    assert len(full) == 3 and sum(full) == 4542, full
    mixed = bql_admit([60] * 50 + [BULK_LEN] * 5)
    assert len(mixed) == 51 and sum(mixed) == 4514 and sum(map(wire, mixed)) == 5738, mixed
    w60, w42, w14 = ring_worst(60), ring_worst(MIN_IP_LEN), ring_worst(MIN_RAW_LEN)
    assert sum(map(wire, bql_admit([60] * 49 + [88] + [BULK_LEN] * 5))) == w60 == 5766, w60
    assert sum(map(wire, bql_admit([MIN_IP_LEN] * 72 + [BULK_LEN] * 5))) == w42 == 7586, w42
    assert sum(map(wire, bql_admit([MIN_RAW_LEN] * 216 + [BULK_LEN] * 5))) == w14 == 19682, w14
    bound = {60: w60, MIN_IP_LEN: w42, MIN_RAW_LEN: w14}
    rnd = random.Random(1)
    for _ in range(20000):
        lo = rnd.choice(tuple(bound))
        sizes = [rnd.choice((lo, rnd.randint(lo, 200), rnd.randint(lo, BULK_LEN), BULK_LEN)) for _ in range(300)]
        got = sum(map(wire, bql_admit(sizes)))
        assert got <= bound[lo], (lo, got, sizes)
    print(f"PASS shared ring past BQL's limit (no completion): 3 full frames {us(3 * wire(BULK_LEN)):.3f} us; "
          f"frames of 60 B and up {us(w60):.3f} us; any IP sender (42 B) {us(w42):.3f} us; "
          f"raw packet sockets (14 B) {us(w14):.3f} us; 20000 random mixed-size queues within them")


def ssh_bound(link):
    # Ahead of an SSH frame leaving the qdisc: at most BQL_BYTES in the ring and
    # FIFO_BYTES in the port FIFO, plus the frame on the wire; class A takes at
    # most its idle slope's share meanwhile (the CBS), plus one class A frame.
    frames = (BQL_BYTES + FIFO_BYTES) // BULK_LEN + 2
    return (frames * BULK_WIRE + SSH_WIRE) * 8 / (link - IDLE) * 1e9 + max(WIRE) * 8 / link * 1e9


def run(link, seconds=2, burst=False, shaped=True, prio=True):
    arrivals = []
    for stream, size in enumerate(WIRE):
        period = 125_000 if stream < 4 else 2_000_000
        for seq, at in enumerate(range(0, seconds * 1_000_000_000, period)):
            # Flush each millisecond together: same average, a real backlog.
            heapq.heappush(arrivals, (at // 1_000_000 * 1_000_000 if burst else at,
                                     7, stream, seq, size))
    for seq, at in enumerate(range(0, seconds * 1_000_000_000, 10_000_000)):
        heapq.heappush(arrivals, (at, 1, 5, seq, SSH_WIRE))
    expected = [seconds * 8000] * 4 + [seconds * 500, seconds * 100]
    seen = [0] * 6
    q7 = deque()
    # the shared channel: the prio qdisc's bands (or one FIFO), the ring, the port FIFO
    band1 = deque()
    qdisc = deque([None] * QDISC_BACKLOG)  # None: a bulk frame
    ring = deque()
    ring_bytes = 0
    fifo = deque()
    fifo_bytes = 0
    now = credit = 0.0  # time ns, credit bits
    departures = []
    max_delay = [0.0] * 6
    max_depth = bulk = 0
    end = seconds * 1e9
    while now < end or arrivals or q7 or band1 or any(x is not None for x in qdisc) or \
            any(x is not None for x in ring) or any(x is not None for x in fifo):
        while arrivals and arrivals[0][0] <= now:
            item = heapq.heappop(arrivals)
            if item[1] == 7:
                q7.append(item)
            elif prio:
                band1.append(item)
            else:
                qdisc.append(item)
        max_depth = max(max_depth, len(q7))
        # the qdisc hands frames to the ring while BQL leaves the queue open
        while ring_bytes <= BQL_BYTES:
            if band1:
                item = band1.popleft()
            else:
                item = qdisc.popleft() if qdisc else None
                while len(qdisc) < QDISC_BACKLOG:
                    qdisc.append(None)  # iperf refills its queue
            ring.append(item)
            ring_bytes += SSH_LEN if item else BULK_LEN
        # the DMA reads the ring into the port FIFO while the FIFO has room; it completes them
        while ring and fifo_bytes + (SSH_LEN if ring[0] else BULK_LEN) <= FIFO_BYTES:
            item = ring.popleft()
            n = SSH_LEN if item else BULK_LEN
            ring_bytes -= n
            fifo.append(item)
            fifo_bytes += n
        if q7 and (credit >= -1e-6 or not shaped):
            at, _, stream, seq, size = q7.popleft()
            port = 7
        else:
            item = fifo.popleft()
            fifo_bytes -= SSH_LEN if item else BULK_LEN
            port = 4
            if item:
                at, _, stream, seq, size = item
            else:
                size = BULK_WIRE
                bulk += 1
        dt = size * 8 / link * 1e9
        if port == 7:
            credit += (IDLE - link) * dt / 1e9
        elif q7 or credit < 0:
            credit += IDLE * dt / 1e9
            if not q7:
                credit = min(credit, 0)
        else:
            credit = 0
        now += dt
        if port == 7 or item:
            assert seq == seen[stream], (stream, seq, seen[stream])
            seen[stream] += 1
            max_delay[stream] = max(max_delay[stream], now - at)
        if port == 7:
            departures.append((now, size * 8))
    assert seen == expected and max_depth < 512
    assert max(max_delay[:5]) < 2_000_000, max_delay
    assert bulk > 0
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
    return bounded, bulk, max_depth, max(max_delay[:5]), max_delay[5]


def main():
    check_ring_bound()
    for link in (100_000_000, 1_000_000_000):
        for burst in (False, True):
            bounded, bulk, depth, delay, ssh = run(link, burst=burst)
            assert bounded
            assert ssh <= ssh_bound(link), (ssh, ssh_bound(link))
            print(f"PASS model {link//1000000} Mbit/s burst={burst}: 4x16000 AAF + 1000 CRF, "
                  f"zero loss; aggregate CBS bounded; FIFO4 {bulk} bulk frames; "
                  f"SSH on FIFO4 max {ssh/1000:.1f} us (bound {ssh_bound(link)/1000:.1f} us); "
                  f"class-A max {delay/1000:.1f} us, depth {depth}")
    assert not run(1_000_000_000, burst=True, shaped=False)[0]
    print("PASS negative control: removing CBS violates the aggregate bound")
    ssh = run(1_000_000_000, prio=False)[4]
    assert ssh > ssh_bound(1_000_000_000), ssh
    print(f"PASS negative control: without the prio qdisc SSH waits {ssh/1000:.1f} us behind iperf's backlog,"
          f" past the {ssh_bound(1_000_000_000)/1000:.1f} us bound")


if __name__ == "__main__":
    main()
