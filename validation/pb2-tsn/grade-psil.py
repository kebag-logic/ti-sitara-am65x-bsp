#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

"""Grade BOARD-CHECK B5 (the PSI-L A/B) on the desk, per stream, per phase, per arm.

Input: the DUT's receipt tree from test-strict-psil.sh (RECEIPTS/<arm>/<phase>/:
layout.txt, stats-*.txt, iperf-*.json, filters*.txt, ...) and the peer's
captures (PCAPS/<arm>-<phase>.pcap, kept on the peer, copied to the desk).
Arms: A (the service layout: bins 3 2 1 0), B (tx-dma-bins-reset: every bin
0, all else the same), optionally L (the bus levels off). Phases: base, flood.

The measurement window of a stream is its capture, first frame to last: it
must cover the phase (duration.txt), and everything in it is accounted for.
For every AAF stream (by stream ID) in every phase:
  - frames, sequence gaps, frames missing in the window (one every 125 us);
  - latency (peer hardware receive time - (AVTP timestamp - PTO), as
    latency-peer.py) of every frame: min, p99.9, p99.99, max; every frame
    must carry its timestamp (tv), and p99.99 needs 10000 of them;
  - arrival-interval jitter: |interval - 125 us|, p99.9 and max;
  - the counting ramp, bit for bit, on the ramp channels this stream carries
    (AVB_TALKER_CHANNELS 8,8,8,8 of a 32-channel ramp: offsets 0, 8, 16, 24;
    a sample's ramp channel is its value mod 32, so the offset is read from
    the stream and checked against the expected one): every sample frame of
    the window, the first included: on the ramp, off it, a discontinuity,
    silence. Bit-exact: every expected sample frame on the ramp, in order.
For every CRF stream: frames, sequence gaps, PDUs missing in the window, the
step between consecutive first timestamps against timestamp_interval /
base_frequency, the arrival-interval jitter, and arrival - first CRF
timestamp: CRF's timing reference, graded apart from the AAF latency.
A percentile the sample count does not support (p99.9 below 1000 samples,
p99.99 below 10000) is not reported (null, with the count).
For the flood: each iperf3 client's sent and received rate, datagrams
delivered and loss (the client's end.sum_received, as iperf3 3.21 writes it
against a text-mode or daemon server; else the server's JSON), the TX FIFO
counters the DUT moved, and the hits of the bench's two egress filters.

Then, per stream: the observed end-to-end added delay, max(flood) - max(base)
and p99.99(flood) - p99.99(base), in each arm, and B - A: what the bins buy
under the stated load. It is end-to-end: talker, every arbiter on the path
(the PSI-L round robin among them, which no register changes), the wire and
the peer. It does not isolate the PSI-L stage.

It reports; it does not judge the numbers (they go to the owner): a frame
lost on the DUT or the wire is a result, printed as LOSS; a sample off the
ramp is a result (NOT bit-exact). Exit 1 when the measurement itself is
invalid:
  - an arm's layout is not the one it names;
  - tcpdump dropped frames or did not say;
  - a stream's window is shorter than its phase;
  - the streams differ between phases or arms (IDs, or AAF ramp channels);
  - no CRF;
  - an AAF frame without a timestamp, or fewer timestamped frames than the
    reported p99.99 needs (--min-samples);
  - the ramp silent at the start of the window (not playing when the
    capture began, so not every sample frame is accounted for);
  - a TX FIFO counter missing from either side or gone backwards;
  - a flood that did not reach 90 % of its rate, ran shorter than the phase,
    or did not cross the TX FIFO it stands for (its delivered datagrams
    against FIFO 4, 5 and 6's frame counts, and filter pref 90 / 91's hits).
Exit 2 on a usage error.

    python3 -I grade-psil.py RECEIPTS PCAPS [--arms A,B] [--json OUT.json]
"""

import argparse
import json
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import avtplib as A  # noqa: E402
from ramplib import Ramp  # noqa: E402

NOMINAL_NS = 125_000  # class A, 8000 frames/s
CRF_PULL = {0: 1.0, 1: 1 / 1.001, 2: 1.001, 3: 24 / 25, 4: 25 / 24, 5: 1 / 8}  # IEEE 1722-2016 table 26
ARM_LAYOUT = {  # bins sent tx0..tx3, tx-dma-bins-reset, levels sent rx tx0..tx3
    "A": ("3 2 1 0", "off", "1 4 3 2 0"),
    "B": ("0 0 0 0", "on", "1 4 3 2 0"),
    "L": ("3 2 1 0", "off", "0 0 0 0 0"),
}
# a nearest-rank percentile below these sample counts is the maximum or next to it
NEED = {"p99.9": 1_000, "p99.99": 10_000}
# iperf3 port: the switch TX FIFO test-strict-psil.sh sends it through, and the
# egress filter (pref) giving it that FIFO's priority (None: avb-prio.sh's bulk band)
FLOOD = {5201: (4, None), 5203: (5, 91), 5202: (6, 90)}


def pct(vals, q):
    return A.percentile(vals, q) if vals else None


def us(ns):
    return None if ns is None else round(ns / 1000.0, 3)


def dist(vals, keys=("min", "p99.9", "p99.99", "max")):
    """A sorted ns series in us; a percentile its count does not support is None."""
    out = {"samples": len(vals)}
    for k in keys:
        if k == "min":
            out[k] = us(pct(vals, 0))
        elif k == "max":
            out[k] = us(vals[-1] if vals else None)
        else:
            out[k] = us(pct(vals, float(k[1:]))) if len(vals) >= NEED[k] else None
    return out


class AafStream:
    def __init__(self, sid):
        self.sid = sid
        self.frames = 0
        self.timed = 0
        self.seq_gaps = 0
        self.last_seq = None
        self.lat = array("q")
        self.dev = array("q")
        self.first_rx = None
        self.last_rx = None
        self.channels = None
        self.offset = None
        self.ramp_n = None
        self.per_frame = None
        self.pat = None
        self.synced = False
        self.samples = 0
        self.leading_silence = 0
        self.off_ramp = 0
        self.discontinuities = 0
        self.silence = 0
        self.ramp_frames = 0

    def add(self, rx_ns, p, pto, ramp):
        self.frames += 1
        if self.last_seq is not None and p.seq != (self.last_seq + 1) & 0xFF:
            self.seq_gaps += 1
        self.last_seq = p.seq
        if p.tv and p.avtp_ts is not None:
            self.timed += 1
            self.lat.append(A.s32((rx_ns & 0xFFFFFFFF) - ((p.avtp_ts - pto) & 0xFFFFFFFF)))
        if self.last_rx is not None:
            self.dev.append(abs(rx_ns - self.last_rx - NOMINAL_NS))
        else:
            self.first_rx = rx_ns
        self.last_rx = rx_ns
        self.ramp(p, ramp)

    def ramp(self, p, ramp):
        ch = p.channels or 0
        if not ch or p.bit_depth != 32 or len(p.data) % (4 * ch):
            self.off_ramp += 1
            return
        self.channels = ch
        vals = struct.unpack(f"!{len(p.data) // 4}I", p.data)
        if self.per_frame is None:
            self.per_frame = len(vals) // ch
        n0 = None if self.ramp_n is None else self.ramp_n + 1
        if self.synced and len(vals) == self.per_frame * ch and n0 + self.per_frame <= ramp.N:
            # the next sample frames, all on the ramp: one comparison (the loop below says what is not)
            if self.pat is None or len(self.pat) != len(vals):
                self.pat = tuple((i * ramp.C + c) << ramp.shift for i in range(self.per_frame) for c in range(ch))
            if vals == tuple(map(((n0 * ramp.C + self.offset) << ramp.shift).__add__, self.pat)):
                self.samples += self.per_frame
                self.ramp_frames += self.per_frame
                self.ramp_n = n0 + self.per_frame - 1
                return
        for i in range(0, len(vals), ch):
            frame = vals[i:i + ch]
            self.samples += 1
            if not any(frame):
                if self.synced:
                    self.silence += 1
                else:
                    self.leading_silence += 1
                continue
            d = ramp.decode(frame[0])
            if d is None:
                self.off_ramp += 1
                continue
            n, c0 = d
            if self.offset is None:
                self.offset = c0
            if c0 != self.offset or any(frame[c] != ramp.value(n, self.offset + c) for c in range(ch)):
                self.off_ramp += 1
                continue
            if self.synced and n != (self.ramp_n + 1) % ramp.N:
                self.discontinuities += 1
            self.synced = True
            self.ramp_n = n
            self.ramp_frames += 1

    def report(self):
        lat = sorted(self.lat)
        dev = sorted(self.dev)
        span = self.last_rx - self.first_rx
        # one frame every 125 us from the first to the last: the rest were lost
        missing = max(0, round(span / NOMINAL_NS) + 1 - self.frames)
        expected = (self.frames + missing) * (self.per_frame or 0)
        return {
            "stream": f"0x{self.sid:016x}", "kind": "AAF", "frames": self.frames, "timed": self.timed,
            "span_s": round(span / 1e9, 3), "missing": missing,
            "seq_gaps": self.seq_gaps, "channels": self.channels, "ramp_offset": self.offset,
            "latency_us": dist(lat), "jitter_us": dist(dev, ("p99.9", "max")),
            "ramp": {"expected": expected, "sample_frames": self.samples, "frames": self.ramp_frames,
                     "leading_silence": self.leading_silence, "off_ramp": self.off_ramp,
                     "discontinuities": self.discontinuities, "silence_inside": self.silence,
                     "bit_exact": self.synced and expected > 0 and self.ramp_frames == expected
                     and not (self.leading_silence or self.off_ramp or self.discontinuities or self.silence)},
        }


class CrfStream:
    def __init__(self, sid, ppm):
        self.sid = sid
        self.ppm = ppm
        self.frames = 0
        self.seq_gaps = 0
        self.last_seq = None
        self.last_ts = None
        self.step_errors = 0
        self.lead = array("q")
        self.dev = array("q")
        self.first_rx = None
        self.last_rx = None
        self.want = None

    def add(self, rx_ns, payload):
        if len(payload) < 28:
            return
        self.frames += 1
        if self.first_rx is None:
            self.first_rx = rx_ns
        seq = payload[2]
        if self.last_seq is not None and seq != (self.last_seq + 1) & 0xFF:
            self.seq_gaps += 1
        self.last_seq = seq
        word = struct.unpack("!I", payload[12:16])[0]
        pull, base = word >> 29, word & 0x1FFFFFFF
        length, ts_interval = struct.unpack("!HH", payload[16:20])
        n = length // 8
        ts = struct.unpack(f"!{n}Q", payload[20:20 + 8 * n]) if n else ()
        if not ts or not base or pull not in CRF_PULL:
            self.step_errors += 1
            self.last_rx = rx_ns
            return
        step = ts_interval * 1e9 / (base * CRF_PULL[pull])  # ns between two timestamps
        want = step * n  # between two PDUs' first timestamps
        self.want = want
        # the media clock may run off gPTP by up to --crf-ppm
        if self.last_ts is not None and abs(ts[0] - self.last_ts - want) > want * self.ppm / 1e6 + 1:
            self.step_errors += 1
        self.last_ts = ts[0]
        self.lead.append(rx_ns - ts[0])
        if self.last_rx is not None:
            self.dev.append(int(abs(rx_ns - self.last_rx - want)))
        self.last_rx = rx_ns

    def report(self):
        lead = sorted(self.lead)
        dev = sorted(self.dev)
        span = self.last_rx - self.first_rx
        missing = max(0, round(span / self.want) + 1 - self.frames) if self.want else None
        return {
            "stream": f"0x{self.sid:016x}", "kind": "CRF", "frames": self.frames, "span_s": round(span / 1e9, 3),
            "missing": missing, "seq_gaps": self.seq_gaps, "timestamp_step_errors": self.step_errors,
            "arrival_minus_timestamp_us": dist(lead), "jitter_us": dist(dev, ("p99.9", "max")),
        }


def read_kv(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                if ":" in line:
                    k, v = line.split(":", 1)
                    out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def layout_problems(arm, d):
    """The arm's layout as test-strict-psil.sh recorded it, against what the arm names."""
    st = read_kv(os.path.join(d, "stats-before.txt"))
    pf = read_kv(os.path.join(d, "privflags.txt"))
    bins, reset, levels = ARM_LAYOUT[arm]
    got_bins = " ".join(st.get(f"tx{q}_dma_sched_bin_sent", "?") for q in range(4))
    got_levels = " ".join([st.get("rx_dma_bus_level_sent", "?")] + [st.get(f"tx{q}_dma_bus_level_sent", "?") for q in range(4)])
    problems = []
    if st.get("dma_bus_levels_sent") != "1":
        problems.append(f"dma_bus_levels_sent {st.get('dma_bus_levels_sent')}: the levels are not what the driver sent")
    if st.get("tx_dma_sched_bins_sent") != "1" or got_bins != bins:
        problems.append(f"bins sent {st.get('tx_dma_sched_bins_sent')} '{got_bins}', arm {arm} is '{bins}'")
    if pf.get("tx-dma-bins-reset") != reset:
        problems.append(f"tx-dma-bins-reset {pf.get('tx-dma-bins-reset')}, arm {arm} is {reset}")
    if got_levels != levels:
        problems.append(f"bus levels sent (rx tx0..tx3) '{got_levels}', arm {arm} is '{levels}'")
    return problems


def fifo_frames(d):
    """The TX FIFO counters' moves over the phase (ethtool -S before and after),
    and what makes them unusable: a counter absent on either side, or one that
    went backwards (reset or wrapped during the phase)."""
    before = read_kv(os.path.join(d, "stats-before.txt"))
    after = read_kv(os.path.join(d, "stats-after.txt"))
    fifo, problems = {}, []
    for q in range(8):
        for k in (f"tx_pri{q}", f"tx_pri{q}_drop"):
            if k not in before or k not in after:
                problems.append(f"{k} missing from stats-{'before' if k not in before else 'after'}.txt")
                continue
            try:
                b, a = int(before[k]), int(after[k])
            except ValueError:
                problems.append(f"{k} is not a count ('{before[k]}', '{after[k]}')")
                continue
            if a < b:
                problems.append(f"{k} went from {b} to {a}: reset or wrapped during the phase")
                continue
            fifo[k] = a - b
    return fifo, problems


def filter_hits(path):
    """tc -s filter show: each pref's packets (the first 'Sent B bytes P pkt' after it); None if unreadable."""
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    hits, pref = {}, None
    for line in lines:
        w = line.split()
        try:
            if w[:1] == ["filter"] and "pref" in w:
                pref = int(w[w.index("pref") + 1])
            elif w[:1] == ["Sent"] and len(w) >= 5 and w[4] == "pkt" and pref is not None and pref not in hits:
                hits[pref] = int(w[3])
        except (ValueError, IndexError):
            return None
    return hits


def iperf_summary(path, rate):
    """One flood client's numbers. The receiver's: the client's end.sum_received
    (iperf3 3.21, -u -J --get-server-output, against a text-mode or -D
    server); else the server's JSON (a server run with -J):
    server_output_json.end.sum_received, then its end.sum (older iperf3)."""
    out = {"requested": rate}
    try:
        with open(path) as f:
            j = json.load(f)
    except (OSError, ValueError):
        return {**out, "error": f"{os.path.basename(path)} missing or not JSON"}
    if not isinstance(j, dict):
        return {**out, "error": f"{os.path.basename(path)} is not an iperf3 report"}
    if j.get("error"):
        return {**out, "error": f"iperf3: {j['error']}"}
    end = j.get("end") or {}
    srv = (j.get("server_output_json") or {}).get("end") or {}
    sent = end.get("sum_sent") or end.get("sum") or {}
    rcv = None
    for src, s in (("end.sum_received", end.get("sum_received")),
                   ("server_output_json.end.sum_received", srv.get("sum_received")),
                   ("server_output_json.end.sum", srv.get("sum"))):
        if s and s.get("sender") is not True and s.get("bytes"):
            rcv = s
            break
    if rcv is None:
        return {**out, "error": "no receiver summary with bytes (end.sum_received, server_output_json)"}
    blk = ((j.get("start") or {}).get("test_start") or {}).get("blksize") or 1472
    pk, lost = rcv.get("packets"), rcv.get("lost_packets")
    delivered = pk - lost if isinstance(pk, int) and isinstance(lost, int) else rcv["bytes"] // blk
    bps = rcv.get("bits_per_second")
    return {**out, "source": src, "sent_mbps": None if sent.get("bits_per_second") is None else round(sent["bits_per_second"] / 1e6, 1),
            "received_mbps": None if bps is None else round(bps / 1e6, 1), "seconds": rcv.get("seconds"),
            "delivered": delivered, "lost_percent": rcv.get("lost_percent")}


def flood_report(d):
    """rate.txt: the RATE test-strict-psil.sh asked iperf3 for (200M), in b/s."""
    try:
        r = open(os.path.join(d, "rate.txt")).read().split()[0]
        rate = int(r[:-1]) * {"K": 10**3, "M": 10**6, "G": 10**9}[r[-1]] if r[-1] in "KMG" else int(r)
    except (OSError, ValueError, IndexError):
        rate = None
    out = {port: iperf_summary(os.path.join(d, f"iperf-{port}.json"), rate) for port in FLOOD}
    before = filter_hits(os.path.join(d, "filters.txt"))
    after = filter_hits(os.path.join(d, "filters-after.txt"))
    hits = {}
    for _, pref in FLOOD.values():
        if pref is not None:
            hits[pref] = None if before is None or after is None or pref not in after else after[pref] - before.get(pref, 0)
    return {"iperf": out, "filter_hits": hits}


def flood_problems(fl, fifo, duration, min_flood):
    """Each flood landed: its rate, its length, and its datagrams on its FIFO and filter."""
    problems = []
    for port, (q, pref) in FLOOD.items():
        f = fl["iperf"][port]
        req = f.get("requested")
        if f.get("error"):
            problems.append(f"port {port}: {f['error']}")
            continue
        if f["received_mbps"] is None or not req or f["received_mbps"] * 1e6 < min_flood * req:
            problems.append(f"port {port} flood {f['received_mbps']} Mb/s received of {req and req / 1e6} requested")
        if duration and (f["seconds"] is None or f["seconds"] < 0.95 * duration):
            problems.append(f"port {port} flood ran {f['seconds']} s, the phase {duration} s")
        n = f["delivered"]
        got = fifo.get(f"tx_pri{q}")
        if got is not None and got < n:
            problems.append(f"port {port}: {n} datagrams delivered, FIFO {q} sent {got} frames: "
                            f"the flood did not cross FIFO {q}")
        if pref is not None:
            h = fl["filter_hits"].get(pref)
            if h is None:
                problems.append(f"port {port}: no hit count for filter pref {pref} (filters.txt, filters-after.txt)")
            elif h < n:
                problems.append(f"port {port}: {n} datagrams delivered, filter pref {pref} matched {h}: "
                                f"the flood was not steered to FIFO {q}")
    return problems


def capture_dropped(d):
    """tcpdump's own count of the frames it dropped (capture.log), None if it did not say."""
    try:
        with open(os.path.join(d, "capture.log")) as f:
            for line in f:
                w = line.split()
                if len(w) >= 2 and w[1] == "packets" and line.rstrip().endswith("dropped by kernel"):
                    return int(w[0])
    except (OSError, ValueError):
        pass
    return None


def grade_phase(pcap, d, args, ramp):
    try:
        duration = int(open(os.path.join(d, "duration.txt")).read().split()[0])
    except (OSError, ValueError, IndexError):
        duration = None
    aaf, crf = {}, {}
    for ts, data in A.read_pcap(pcap):
        fr = A.parse_ethernet(data)
        if fr is None or fr.ethertype != A.ETH_P_AVTP or len(fr.payload) < 12:
            continue
        sub = fr.payload[0]
        if sub == A.AVTP_SUBTYPE_AAF:
            p = A.parse_avtp_stream(fr.payload)
            if p is None or not p.sv:
                continue
            aaf.setdefault(p.stream_id, AafStream(p.stream_id)).add(ts, p, args.pto_ns, ramp)
        elif sub == A.AVTP_SUBTYPE_CRF:
            sid = struct.unpack("!Q", fr.payload[4:12])[0]
            crf.setdefault(sid, CrfStream(sid, args.crf_ppm)).add(ts, fr.payload)
    streams = [aaf[k].report() for k in sorted(aaf)] + [crf[k].report() for k in sorted(crf)]
    return {"duration_s": duration, "streams": streams, "capture_dropped": capture_dropped(d)}


def stream_problems(r, min_samples):
    """What makes one phase's streams unusable as evidence (loss and corruption are results, not here)."""
    problems = []
    for s in r["streams"]:
        if r["duration_s"] and s["span_s"] < r["duration_s"]:
            problems.append(f"{s['kind']} {s['stream']} captured {s['span_s']} s, the phase ran {r['duration_s']} s")
        if s["kind"] != "AAF":
            continue
        if s["timed"] < s["frames"]:
            problems.append(f"AAF {s['stream']}: {s['frames'] - s['timed']} of {s['frames']} frames carry no "
                            f"timestamp (tv): not in the latency")
        if s["timed"] < min_samples:
            problems.append(f"AAF {s['stream']}: {s['timed']} timestamped frames, p99.99 needs {min_samples}")
        if s["ramp"]["leading_silence"]:
            problems.append(f"AAF {s['stream']}: the ramp silent for the first {s['ramp']['leading_silence']} of "
                            f"{s['ramp']['expected']} sample frames: not playing when the capture began")
    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("receipts")
    ap.add_argument("pcaps")
    ap.add_argument("--arms", default="A,B")
    ap.add_argument("--pto-ns", type=int, default=2_000_000)
    ap.add_argument("--ramp-channels", type=int, default=32)
    ap.add_argument("--shift", type=int, default=0)
    ap.add_argument("--stream-channels", default="8,8,8,8", help="AVB_TALKER_CHANNELS: the ramp channels per AAF stream")
    ap.add_argument("--min-flood", type=float, default=0.9, help="received/requested below this: the flood did not land")
    ap.add_argument("--min-samples", type=int, default=NEED["p99.99"],
                    help="timestamped frames per AAF stream and phase (p99.99 needs 10000)")
    ap.add_argument("--crf-ppm", type=float, default=100.0, help="CRF timestamp step tolerance (media clock vs gPTP)")
    ap.add_argument("--json")
    args = ap.parse_args()
    arms = args.arms.split(",")
    if any(a not in ARM_LAYOUT for a in arms):
        print(f"grade-psil: arms are {','.join(ARM_LAYOUT)}", file=sys.stderr)
        return 2
    if args.min_samples < NEED["p99.99"]:
        print(f"grade-psil: --min-samples below {NEED['p99.99']} cannot support p99.99", file=sys.stderr)
        return 2
    widths = [int(x) for x in args.stream_channels.split(",")]
    offsets = [sum(widths[:i]) for i in range(len(widths))]
    ramp = Ramp(args.ramp_channels, args.shift)
    result, invalid, loss = {}, [], []
    for arm in arms:
        for phase in ("base", "flood"):
            d = os.path.join(args.receipts, arm, phase)
            pcap = os.path.join(args.pcaps, f"{arm}-{phase}.pcap")
            if not os.path.isfile(pcap) or not os.path.isdir(d):
                print(f"grade-psil: {arm} {phase}: {pcap} or {d} missing", file=sys.stderr)
                return 2
            for p in layout_problems(arm, d):
                invalid.append(f"{arm} {phase}: {p}")
            r = grade_phase(pcap, d, args, ramp)
            aafs = [s for s in r["streams"] if s["kind"] == "AAF"]
            if [s["ramp_offset"] for s in aafs] != offsets or [s["channels"] for s in aafs] != widths:
                invalid.append(f"{arm} {phase}: AAF streams carry ramp channels at offsets "
                               f"{[s['ramp_offset'] for s in aafs]} x {[s['channels'] for s in aafs]}, want {offsets} x {widths}")
            if r["capture_dropped"] != 0:
                invalid.append(f"{arm} {phase}: tcpdump dropped {r['capture_dropped']} frames (capture.log)")
            if not r["duration_s"]:
                invalid.append(f"{arm} {phase}: no duration.txt")
            for p in stream_problems(r, args.min_samples):
                invalid.append(f"{arm} {phase}: {p}")
            for s in r["streams"]:
                if s["seq_gaps"] or s.get("missing"):
                    # tcpdump dropped none (else invalid above): the DUT or the wire lost them, a result
                    loss.append(f"{arm} {phase}: {s['kind']} {s['stream']} {s.get('missing', '-')} frames missing, "
                                f"{s['seq_gaps']} sequence gaps")
            if not any(s["kind"] == "CRF" for s in r["streams"]):
                invalid.append(f"{arm} {phase}: no CRF stream captured")
            fifo, problems = fifo_frames(d)
            r["fifo_frames"] = fifo
            for p in problems:
                invalid.append(f"{arm} {phase}: {p}")
            if phase == "flood":
                r["flood"] = flood_report(d)
                for p in flood_problems(r["flood"], fifo, r["duration_s"], args.min_flood):
                    invalid.append(f"{arm} flood: {p}")
            result[f"{arm}/{phase}"] = r
    # the same streams in every phase and arm: else nothing is compared with its like
    ids = {key: sorted(f"{s['kind']} {s['stream']}" for s in r["streams"]) for key, r in result.items()}
    ref = next(iter(ids))
    for key, got in ids.items():
        if got != ids[ref]:
            invalid.append(f"{key}: streams {got}, {ref} has {ids[ref]}: not the same streams")
    # the end-to-end added delay, and what the bins buy
    added = {}
    for arm in arms:
        base = {s["stream"]: s for s in result[f"{arm}/base"]["streams"] if s["kind"] == "AAF"}
        for s in result[f"{arm}/flood"]["streams"]:
            if s["kind"] != "AAF" or s["stream"] not in base:
                continue
            b = base[s["stream"]]["latency_us"]
            f = s["latency_us"]
            added.setdefault(s["stream"], {})[arm] = {
                "max": None if None in (f["max"], b["max"]) else round(f["max"] - b["max"], 3),
                "p99.99": None if None in (f["p99.99"], b["p99.99"]) else round(f["p99.99"] - b["p99.99"], 3)}
    for sid, per in added.items():
        if "A" in per and "B" in per and None not in (per["A"]["max"], per["B"]["max"], per["A"]["p99.99"], per["B"]["p99.99"]):
            per["B-A"] = {"max": round(per["B"]["max"] - per["A"]["max"], 3),
                          "p99.99": round(per["B"]["p99.99"] - per["A"]["p99.99"], 3)}
    for key, r in result.items():
        print(f"== {key} ({r['duration_s']} s, tcpdump dropped {r['capture_dropped']})")
        for s in r["streams"]:
            if s["kind"] == "AAF":
                l, j, rp = s["latency_us"], s["jitter_us"], s["ramp"]
                print(f"  AAF {s['stream']} ch {s['ramp_offset']}+{s['channels']}: {s['frames']} frames "
                      f"({s['timed']} timed) over {s['span_s']} s, {s['missing']} missing, {s['seq_gaps']} seq gaps; "
                      f"latency us min {l['min']} p99.9 {l['p99.9']} p99.99 {l['p99.99']} max {l['max']}; "
                      f"jitter us p99.9 {j['p99.9']} max {j['max']}; ramp "
                      f"{'bit-exact' if rp['bit_exact'] else 'NOT bit-exact'} ({rp['frames']} of {rp['expected']} "
                      f"sample frames on it, {rp['off_ramp']} off, {rp['discontinuities']} discontinuities, "
                      f"{rp['silence_inside']} silent, {rp['leading_silence']} silent before it)")
            else:
                l, j = s["arrival_minus_timestamp_us"], s["jitter_us"]
                print(f"  CRF {s['stream']}: {s['frames']} frames over {s['span_s']} s, {s['missing']} missing, "
                      f"{s['seq_gaps']} seq gaps, {s['timestamp_step_errors']} timestamp step errors; arrival - "
                      f"timestamp us min {l['min']} p99.9 {l['p99.9']} p99.99 {l['p99.99']} max {l['max']} "
                      f"({l['samples']} samples); jitter us p99.9 {j['p99.9']} max {j['max']}")
        print(f"  TX FIFO frames: {r['fifo_frames']}")
        if "flood" in r:
            for port, f in r["flood"]["iperf"].items():
                print(f"  flood port {port} (FIFO {FLOOD[port][0]}): {f}")
            print(f"  egress filter hits: {r['flood']['filter_hits']}")
    print("== observed end-to-end added delay, max(flood) - max(base) and p99.99, us (not the PSI-L stage alone)")
    for sid, per in added.items():
        print(f"  {sid}: " + "; ".join(f"{k} max {v['max']} p99.99 {v['p99.99']}" for k, v in per.items()))
    for p in loss:
        print(f"LOSS {p}")
    for p in invalid:
        print(f"INVALID {p}")
    print("RESULT: " + ("INVALID MEASUREMENT" if invalid else "REPORTED (the numbers go to the owner)"))
    if args.json:
        with open(args.json, "w") as f:
            json.dump({"phases": result, "added_delay_us": added, "loss": loss, "invalid": invalid}, f, indent=1)
    return 1 if invalid else 0


if __name__ == "__main__":
    sys.exit(main())
