#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

"""grade-psil.py, the B5 grading command, on a four-AAF-plus-CRF fixture.

Builds what test-strict-psil.sh leaves (the DUT's receipts per arm and
phase) and what the peer captures (one pcap per arm and phase): four AAF
streams carrying ramp channels 0-7, 8-15, 16-23 and 24-31 of a 32-channel
counting ramp, one CRF stream, class A delays planted per arm and phase.
The flood receipts are real output (samples/psil-flood/, SOURCE.txt): the
iperf3 3.21 client JSON of the bench's command against the documented
servers, and tc -s filter show of the bench's two egress filters; the TX
FIFO counters move by each flood's delivered datagrams on its own FIFO
(5201: 4, 5203: 5, 5202: 6) over a small background (FIFO 5: 5 frames,
FIFO 6: 50), from nonzero counts. Then runs the grader as the bench would
and checks the numbers it must find, and that it refuses each kind of
invalid measurement while loss and corruption stay results.
"""

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import avtplib as A  # noqa: E402
from ramplib import Ramp  # noqa: E402

GRADER = os.path.join(HERE, "grade-psil.py")
FLOODS = os.path.join(HERE, "samples", "psil-flood")
DST = bytes.fromhex("91e0f000fe00")
SRC = bytes.fromhex("020000000001")
SIDS = [0x0200000000010000 + i for i in range(4)]
CRF_SID = 0x0200000000010010
WIDTHS = [8, 8, 8, 8]
PTO = 2_000_000
BASE_LAT = 300_000
T0 = 1_000_000_000_000
SECONDS = 2  # 16000 frames a stream: p99.99 needs 10000
FRAMES = SECONDS * 8000 + 400  # the capture outlasts the phase, as on the bench
LAYOUT = {"A": ("3 2 1 0", "off"), "B": ("0 0 0 0", "on")}
STREAM0 = f"0x{SIDS[0]:016x}"
FIFO_OF = {5201: 4, 5203: 5, 5202: 6}
PREF_OF = {5202: 90, 5203: 91}
BACKGROUND = {4: 500, 5: 5, 6: 50, 7: 4 * FRAMES + 100}

failures = 0
CACHE = tempfile.mkdtemp(prefix="grade-psil-cache-")


def check(cond, label):
    global failures
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures += 1


def crf_frame(seq, sid, ts0, step, n=6, pull=0, base=48000, interval=160):
    hdr = struct.pack("!BBBBQIHH", A.AVTP_SUBTYPE_CRF, 0x80, seq & 0xFF, 1, sid,
                      (pull << 29) | base, 8 * n, interval)
    data = b"".join(struct.pack("!Q", ts0 + round(k * step)) for k in range(n))
    return DST + SRC + struct.pack("!HH", A.ETH_P_8021Q, (3 << 13) | 2) + struct.pack("!H", A.ETH_P_AVTP) + hdr + data


def build_pcap(path, extra=None, drop=None, corrupt=None, shifted=None, widths=WIDTHS, crf=True, crf_skew=None,
               frames=FRAMES, tv=1, sids=SIDS, crf_pdus=SECONDS * 50 + 3, silent_until=None):
    """extra[(stream, k)] = ns of delay on that frame; drop = {(stream, k)};
    corrupt = (stream, k): one sample off the ramp; shifted = (stream, k):
    that frame carries another stream's ramp channels (offset 0); tv: the
    AAF timestamp-valid bit; sids: the AAF stream IDs; crf_pdus: CRF PDUs;
    silent_until = k: AAF frames before k carry silence (the ramp not yet
    playing). Built once per argument set (CACHE), copied."""
    args = dict(extra=extra or {}, drop=drop or set(), corrupt=corrupt, shifted=shifted, widths=widths, crf=crf,
                crf_skew=crf_skew, frames=frames, tv=tv, sids=sids, crf_pdus=crf_pdus, silent_until=silent_until)
    key = hashlib.sha256(repr(sorted((k, sorted(v) if isinstance(v, set) else v) for k, v in args.items())).encode())
    cached = os.path.join(CACHE, key.hexdigest()[:16] + ".pcap")
    if not os.path.exists(cached):
        _build_pcap(cached, **args)
    shutil.copyfile(cached, path)


def _build_pcap(path, extra, drop, corrupt, shifted, widths, crf, crf_skew, frames, tv, sids, crf_pdus, silent_until):
    ramp = Ramp(32)
    offsets = [sum(widths[:i]) for i in range(len(widths))]
    recs = []
    for s, (sid, ch, off) in enumerate(zip(sids, widths, offsets)):
        for k in range(frames):
            if (s, k) in drop:
                continue
            delay = extra.get((s, k), 0)
            rx = T0 + k * 125_000 + BASE_LAT + delay
            avtp = (T0 + k * 125_000 + PTO) & 0xFFFFFFFF
            o = 0 if shifted == (s, k) else off
            if silent_until is not None and k < silent_until:
                vals = [0] * (6 * ch)
            else:
                vals = [ramp.value(6 * k + i, o + c) for i in range(6) for c in range(ch)]
            if corrupt == (s, k):
                vals[1] ^= 1 << 12
            payload = struct.pack(f"!{len(vals)}I", *vals)
            recs.append((rx, A.build_aaf_frame(DST, SRC, sid, k, avtp, payload, ch, tv=tv)))
    if crf:
        step = 160 * 1e9 / 48000  # Milan CRF: 48 kHz, every 160th edge, 6 a PDU: 20 ms
        for k in range(crf_pdus):
            ts0 = T0 + k * 20_000_000
            if crf_skew is not None and k == crf_skew:
                ts0 += 50_000
            recs.append((ts0 + 500_000 + (7_000 if k == 10 else 0), crf_frame(k, CRF_SID, ts0, step)))
    recs.sort(key=lambda r: r[0])
    A.write_pcap(path, recs)


def sample_iperf(port, kind="real"):
    """real: the client JSON against a -D server; json-server: against a -J
    server (one run, the same for every port); legacy: the shape round 3's
    fixture had (server_output_json.end.sum, no sum_received), as older
    iperf3 versions write it."""
    if kind == "json-server":
        with open(os.path.join(FLOODS, "iperf-json-server.json")) as f:
            return json.load(f)
    with open(os.path.join(FLOODS, f"iperf-{port}.json")) as f:
        j = json.load(f)
    if kind == "legacy":
        r = j["end"]["sum_received"]
        return {"end": {"sum": j["end"]["sum_sent"]},
                "server_output_json": {"end": {"sum": {k: r[k] for k in (
                    "seconds", "bytes", "bits_per_second", "packets", "lost_packets", "lost_percent")}}}}
    return j


def delivered(j):
    e = j["end"].get("sum_received") or j["server_output_json"]["end"]["sum"]
    return e["packets"] - e["lost_packets"]


def stats(bins, fifo, levels="1 4 3 2 0", drop=()):
    b = bins.split()
    lv = levels.split()
    lines = ["NIC statistics:", "     tx_dma_sched_bins_sent: 1"]
    lines += [f"     tx{q}_dma_sched_bin_sent: {b[q]}" for q in range(4)]
    lines += ["     dma_bus_levels_sent: 1", f"     rx_dma_bus_level_sent: {lv[0]}"]
    lines += [f"     tx{q}_dma_bus_level_sent: {lv[q + 1]}" for q in range(4)]
    for q in range(8):
        for k in (f"tx_pri{q}", f"tx_pri{q}_drop"):
            if k not in drop:
                lines.append(f"     {k}: {fifo.get(k, 0)}")
    return "\n".join(lines) + "\n"


def filters(path, hits):
    """The real tc -s output, each pref's packet count replaced."""
    with open(path) as f:
        t = f.read()
    out, pref = [], None
    for line in t.splitlines():
        m = re.match(r"filter .* pref (\d+) ", line + " ")
        if m:
            pref = int(m.group(1))
        if line.strip().startswith("Sent ") and pref in hits:
            line = re.sub(r"Sent \d+ bytes \d+ pkt", f"Sent {hits[pref] * 1514} bytes {hits[pref]} pkt", line)
        out.append(line)
    return "\n".join(out) + "\n"


def receipts(root, arm, phase, bins=None, reset=None, dropped=0, received=None, duration=SECONDS, iperf="real",
             fifo=None, drop_keys=(), counter_reset=None, hits=None, seconds=None):
    """fifo: {q: frames} replacing the computed moves; counter_reset: a key
    whose after-count is below its before-count; hits: {pref: packets};
    received: Mb/s written into every receiver summary; seconds: the flood's."""
    d = os.path.join(root, arm, phase)
    os.makedirs(d, exist_ok=True)
    b, r = LAYOUT[arm]
    move = dict(BACKGROUND)
    js = {}
    if phase == "flood":
        for port in FIFO_OF:
            js[port] = sample_iperf(port, iperf)
            move[FIFO_OF[port]] += delivered(js[port])
    move.update(fifo or {})
    before = {f"tx_pri{q}": 1_000_000 * (q + 1) for q in range(8)}
    before.update({f"tx_pri{q}_drop": 0 for q in range(8)})
    after = dict(before)
    for q, n in move.items():
        after[f"tx_pri{q}"] += n
    if counter_reset:
        after[counter_reset] = 7
    with open(os.path.join(d, "stats-before.txt"), "w") as f:
        f.write(stats(bins or b, before))
    with open(os.path.join(d, "stats-after.txt"), "w") as f:
        f.write(stats(bins or b, after, drop=drop_keys))
    with open(os.path.join(d, "privflags.txt"), "w") as f:
        f.write(f"Private flags for eth0:\ntx-dma-strict-bins: on\ndma-bus-levels    : on\ntx-dma-bins-reset : {reset or r}\n")
    with open(os.path.join(d, "duration.txt"), "w") as f:
        f.write(f"{duration}\n")
    with open(os.path.join(d, "capture.log"), "w") as f:
        f.write(f"tcpdump: listening on eth0\n{FRAMES * 4} packets captured\n{FRAMES * 4} packets received by filter\n"
                f"{dropped} packets dropped by kernel\n")
    if phase != "flood":
        return
    with open(os.path.join(d, "rate.txt"), "w") as f:
        f.write("200M\n")
    for port, j in js.items():
        srv = (j.get("server_output_json") or {}).get("end") or {}
        for s in (j["end"].get("sum_received"), srv.get("sum"), srv.get("sum_received")):
            if s and received is not None:
                s["bits_per_second"] = received * 1e6
            if s and seconds is not None:
                s["seconds"] = seconds
        with open(os.path.join(d, f"iperf-{port}.json"), "w") as f:
            json.dump(j, f)
    h = {pref: delivered(js[port]) for port, pref in PREF_OF.items()}
    h.update(hits or {})
    with open(os.path.join(d, "filters.txt"), "w") as f:
        f.write(filters(os.path.join(FLOODS, "filters.txt"), {}))
    with open(os.path.join(d, "filters-after.txt"), "w") as f:
        f.write(filters(os.path.join(FLOODS, "filters-after.txt"), h))


def fixture(root, kw=None):
    """The good fixture; kw overrides one piece: (arm, phase) -> dict of overrides."""
    rec = os.path.join(root, "receipts")
    caps = os.path.join(root, "pcaps")
    os.makedirs(caps, exist_ok=True)
    plant = {
        ("A", "base"): {"extra": {(0, 100): 2_000}},
        ("A", "flood"): {"extra": {(0, 200): 20_000, (2, 300): 9_000}},
        ("B", "base"): {"extra": {(0, 100): 2_000}},
        ("B", "flood"): {"extra": {(0, 200): 70_000, (2, 300): 9_000}},
    }
    for (arm, phase), p in plant.items():
        o = (kw or {}).get((arm, phase), {})
        build_pcap(os.path.join(caps, f"{arm}-{phase}.pcap"), **{**p, **o.get("pcap", {})})
        receipts(rec, arm, phase, **o.get("receipts", {}))
    return rec, caps


def grade(rec, caps, *extra):
    out = os.path.join(os.path.dirname(rec), "grade.json")
    if os.path.exists(out):
        os.unlink(out)
    p = subprocess.run([sys.executable, "-I", GRADER, rec, caps, "--json", out, *extra],
                       capture_output=True, text=True)
    j = None
    if os.path.exists(out):
        with open(out) as f:
            j = json.load(f)
    return p.returncode, p.stdout + p.stderr, j


def stream(j, key, sid):
    return next(s for s in j["phases"][key]["streams"] if s["stream"] == sid)


def case(kw=None, *extra):
    tmp = tempfile.mkdtemp(prefix="grade-psil-")
    try:
        return grade(*fixture(tmp, kw or {}), *extra)
    finally:
        shutil.rmtree(tmp)


def invalid_only(rc, out, want):
    """exit 1, each wanted INVALID text present, and every INVALID line one of them"""
    lines = [x for x in out.splitlines() if x.startswith("INVALID ")]
    return rc == 1 and all(any(w in x for x in lines) for w in want) and all(any(w in x for w in want) for x in lines)


def main():
    rc, out, j = case()
    check(rc == 0 and "RESULT: REPORTED" in out, f"good fixture (real iperf3 3.21 client JSON): exit {rc}, reported")
    if j is None or rc:
        print(out[-3000:])
        return 1
    check(not j["invalid"] and not j["loss"], "good fixture: no INVALID, no LOSS")
    for key in ("A/base", "A/flood", "B/base", "B/flood"):
        aaf = [s for s in j["phases"][key]["streams"] if s["kind"] == "AAF"]
        check([s["ramp_offset"] for s in aaf] == [0, 8, 16, 24] and [s["channels"] for s in aaf] == WIDTHS,
              f"{key}: each AAF ID graded on its ramp channels (offsets 0 8 16 24, widths 8 8 8 8)")
        check(all(s["ramp"]["bit_exact"] and s["ramp"]["frames"] == FRAMES * 6 == s["ramp"]["expected"] for s in aaf),
              f"{key}: every AAF stream bit-exact over all {FRAMES * 6} expected sample frames")
        check(all(s["frames"] == FRAMES == s["timed"] and s["missing"] == 0 and s["seq_gaps"] == 0
                  and s["latency_us"]["samples"] == FRAMES for s in aaf),
              f"{key}: {FRAMES} frames per stream, all timed, none missing")
        c = [s for s in j["phases"][key]["streams"] if s["kind"] == "CRF"]
        check(len(c) == 1 and c[0]["timestamp_step_errors"] == 0 and c[0]["seq_gaps"] == 0 and c[0]["missing"] == 0
              and c[0]["arrival_minus_timestamp_us"]["min"] == 500.0
              and c[0]["arrival_minus_timestamp_us"]["max"] == 507.0 and c[0]["jitter_us"]["max"] == 7.0,
              f"{key}: CRF graded apart: steps clean, arrival - timestamp 500..507 us, jitter max 7 us")
        lead = c[0]["arrival_minus_timestamp_us"]
        check(lead["samples"] == SECONDS * 50 + 3 and lead["p99.9"] is None and lead["p99.99"] is None,
              f"{key}: CRF's {SECONDS * 50 + 3} samples: no p99.9 or p99.99 reported (1000 and 10000 needed)")
    a = stream(j, "A/flood", STREAM0)
    check(a["latency_us"]["max"] == 320.0 and a["latency_us"]["min"] == 300.0 and a["jitter_us"]["max"] == 20.0
          and a["latency_us"]["p99.99"] == 300.0,
          f"A flood stream 0: latency max 320 us, min 300, p99.99 300 (one frame in {FRAMES}), jitter max 20 us")
    ad = j["added_delay_us"][STREAM0]
    check(ad["A"]["max"] == 18.0 and ad["B"]["max"] == 68.0 and ad["B-A"]["max"] == 50.0 and ad["B-A"]["p99.99"] == 0.0,
          f"stream 0 end-to-end added delay: A 18 us, B 68 us, B - A 50 us ({ad})")
    s2 = j["added_delay_us"][f"0x{SIDS[2]:016x}"]
    check(s2["A"]["max"] == 9.0 and s2["B-A"]["max"] == 0.0, "stream 2 added delay graded on its own: 9 us, B - A 0")
    check(len(j["added_delay_us"]) == 4 and all("B-A" in v for v in j["added_delay_us"].values()),
          "added delay and B - A for all four AAF streams")
    fl = j["phases"]["A/flood"]["flood"]
    real = {p: delivered(sample_iperf(p)) for p in FIFO_OF}
    check(fl["iperf"]["5202"]["received_mbps"] == 200.0 and fl["iperf"]["5202"]["requested"] == 200_000_000
          and fl["iperf"]["5202"]["source"] == "end.sum_received" and fl["iperf"]["5202"]["delivered"] == real[5202]
          and fl["filter_hits"] == {"91": real[5203], "90": real[5202]}
          and j["phases"]["A/flood"]["fifo_frames"]["tx_pri5"] == 5 + real[5203],
          "flood: the receiver's rate from the client's end.sum_received, datagrams, filter hits, FIFO moves recorded")
    check("end-to-end added delay" in out and "not the PSI-L stage alone" in out, "labelled end-to-end added delay")

    # the documented peer's output, and the fallbacks
    rc, out, j = case({(x, "flood"): {"receipts": {"iperf": "json-server"}} for x in "AB"})
    check(rc == 0 and j["phases"]["B/flood"]["flood"]["iperf"]["5201"]["source"] == "end.sum_received",
          f"a -J peer server (its end.sum 0 bytes in 3.21): the client's end.sum_received read, reported ({rc})")
    rc, out, j = case({(x, "flood"): {"receipts": {"iperf": "legacy"}} for x in "AB"})
    check(rc == 0 and j["phases"]["A/flood"]["flood"]["iperf"]["5203"]["source"] == "server_output_json.end.sum",
          f"no end.sum_received (older iperf3): server_output_json.end.sum read, reported ({rc})")

    # the measurement's own faults: INVALID
    rc, out, j = case({("B", "base"): {"receipts": {"bins": "3 2 1 0", "reset": "off"}}})
    check(invalid_only(rc, out, ["INVALID B base: bins sent", "INVALID B base: tx-dma-bins-reset off"]),
          f"arm B with A's bins: invalid ({rc})")
    rc, out, j = case({("A", "flood"): {"receipts": {"dropped": 5}}})
    check(invalid_only(rc, out, ["tcpdump dropped 5"]), f"tcpdump dropped frames: invalid ({rc})")
    rc, out, j = case({("B", "flood"): {"receipts": {"received": 100.0}}})
    check(invalid_only(rc, out, ["INVALID B flood: port 5201 flood 100.0 Mb/s", "port 5202 flood 100.0",
                                 "port 5203 flood 100.0"]), f"flood landed at half its rate: invalid ({rc})")
    rc, out, j = case({("A", "flood"): {"receipts": {"seconds": 1.0}}})
    check(invalid_only(rc, out, ["INVALID A flood: port 5201 flood ran 1.0 s, the phase 2 s", "port 5202 flood ran",
                                 "port 5203 flood ran"]), f"a flood shorter than the phase: invalid ({rc})")
    rc, out, j = case({("A", "base"): {"receipts": {"duration": 3}}})
    check(rc == 1 and "the phase ran 3 s" in out, f"capture shorter than the phase: invalid ({rc})")
    rc, out, j = case({("B", "base"): {"pcap": {"crf": False}}})
    check(rc == 1 and "INVALID B base: no CRF" in out and "not the same streams" in out, f"no CRF: invalid ({rc})")
    rc, out, j = case({("A", "base"): {"pcap": {"widths": [8, 4, 8, 4]}}})
    check(rc == 1 and "INVALID A base: AAF streams carry ramp channels at offsets [0, 8, 12, 20]" in out,
          f"a stream on the wrong ramp channels: invalid ({rc})")
    # the flood on its own FIFO and filter, the counters whole
    tx0 = {4: BACKGROUND[4] + sum(real.values()), 5: BACKGROUND[5], 6: BACKGROUND[6]}
    rc, out, j = case({(x, "flood"): {"receipts": {"fifo": tx0, "hits": {90: 0, 91: 0}}} for x in "AB"})
    check(invalid_only(rc, out, [f"port 5203: {real[5203]} datagrams delivered, FIFO 5 sent 5 frames",
                                 f"port 5202: {real[5202]} datagrams delivered, FIFO 6 sent 50 frames",
                                 "filter pref 91 matched 0", "filter pref 90 matched 0"]),
          f"every flood on TX0/FIFO 4, FIFOs 5 and 6 only their background: invalid ({rc})")
    rc, out, j = case({("B", "flood"): {"receipts": {"fifo": tx0}}})
    check(invalid_only(rc, out, ["INVALID B flood: port 5203", "did not cross FIFO 5",
                                 "INVALID B flood: port 5202", "did not cross FIFO 6"]),
          f"filters matched but FIFOs 5 and 6 moved only their background: invalid ({rc})")
    rc, out, j = case({("A", "flood"): {"receipts": {"hits": {91: 3}}}})
    check(invalid_only(rc, out, [f"INVALID A flood: port 5203: {real[5203]} datagrams delivered, filter pref 91 matched 3"]),
          f"filter pref 91 matched 3: invalid ({rc})")
    rc, out, j = case({("A", "flood"): {"receipts": {"counter_reset": "tx_pri6"}}})
    check(rc == 1 and "INVALID A flood: tx_pri6 went from 7000000 to 7: reset or wrapped" in out,
          f"a FIFO counter gone backwards: invalid ({rc})")
    rc, out, j = case({("B", "base"): {"receipts": {"drop_keys": ("tx_pri5", "tx_pri7_drop")}}})
    check(invalid_only(rc, out, ["INVALID B base: tx_pri5 missing from stats-after.txt",
                                 "INVALID B base: tx_pri7_drop missing from stats-after.txt"]),
          f"FIFO counters missing after: invalid ({rc})")
    # enough timed samples, the same streams, the whole window
    rc, out, j = case({("A", "flood"): {"pcap": {"tv": 0}}})
    check(rc == 1 and f"INVALID A flood: AAF {STREAM0}: {FRAMES} of {FRAMES} frames carry no timestamp" in out
          and f"AAF {STREAM0}: 0 timestamped frames, p99.99 needs 10000" in out
          and "B-A" not in j["added_delay_us"][STREAM0], f"no AAF timestamps: invalid, no A/B ({rc})")
    few = 8000 + 400
    rc, out, j = case({(x, p): {"pcap": {"frames": few, "crf_pdus": 53}, "receipts": {"duration": 1}}
                       for x in "AB" for p in ("base", "flood")})
    check(rc == 1 and f"AAF {STREAM0}: {few} timestamped frames, p99.99 needs 10000" in out
          and all(s["latency_us"]["p99.99"] is None for s in j["phases"]["A/base"]["streams"] if s["kind"] == "AAF")
          and not any("B-A" in v for v in j["added_delay_us"].values()),
          f"{few} frames a stream (1 s): no p99.99, no A/B, invalid ({rc})")
    rc, out, j = case({}, "--min-samples", "5000")
    check(rc == 2, f"--min-samples below 10000: usage error ({rc})")
    rc, out, j = case({("B", "flood"): {"pcap": {"sids": [x ^ 0x100 for x in SIDS]}}})
    check(invalid_only(rc, out, ["INVALID B/flood: streams"]) and "not the same streams" in out,
          f"arm B flood's streams under other IDs: invalid ({rc})")
    rc, out, j = case({("A", "base"): {"pcap": {"crf_pdus": 1}}})
    check(invalid_only(rc, out, ["INVALID A base: CRF 0x0200000000010010 captured 0.0 s, the phase ran 2 s"]),
          f"a single CRF PDU: invalid ({rc})")
    rc, out, j = case({("A", "flood"): {"pcap": {"silent_until": 8000}}})
    s0 = j and stream(j, "A/flood", STREAM0)
    check(rc == 1 and f"INVALID A flood: AAF {STREAM0}: the ramp silent for the first 48000 of {FRAMES * 6}" in out
          and not s0["ramp"]["bit_exact"] and s0["ramp"]["frames"] == (FRAMES - 8000) * 6,
          f"the ramp silent for the first second: invalid, NOT bit-exact ({rc}, {s0 and s0['ramp']})")

    # loss and corruption: results, the measurement valid
    rc, out, j = case({("B", "flood"): {"pcap": {"drop": {(1, 500)}}}})
    s1 = j and stream(j, "B/flood", f"0x{SIDS[1]:016x}")
    check(rc == 0 and s1["missing"] == 1 and s1["seq_gaps"] == 1 and not s1["ramp"]["bit_exact"]
          and s1["ramp"]["expected"] == FRAMES * 6 and s1["ramp"]["frames"] == (FRAMES - 1) * 6
          and f"LOSS B flood: AAF 0x{SIDS[1]:016x} 1 frames missing" in out,
          f"one class A frame lost under flood: a LOSS result, its samples not bit-exact, measurement valid ({rc})")
    rc, out, j = case({("A", "flood"): {"pcap": {"corrupt": (3, 700)}}})
    s3 = j and stream(j, "A/flood", f"0x{SIDS[3]:016x}")
    check(rc == 0 and not s3["ramp"]["bit_exact"] and s3["ramp"]["off_ramp"] == 1 and "NOT bit-exact" in out
          and stream(j, "A/flood", STREAM0)["ramp"]["bit_exact"],
          f"one sample off the ramp in stream 3 only: that stream NOT bit-exact ({rc})")
    rc, out, j = case({("B", "base"): {"pcap": {"corrupt": (1, 0)}}})
    s1 = j and stream(j, "B/base", f"0x{SIDS[1]:016x}")
    check(rc == 0 and not s1["ramp"]["bit_exact"] and s1["ramp"]["off_ramp"] == 1,
          f"the window's first sample off the ramp: counted, NOT bit-exact ({rc}, {s1 and s1['ramp']})")
    rc, out, j = case({("B", "flood"): {"pcap": {"shifted": (2, 900)}}})
    s2 = j and stream(j, "B/flood", f"0x{SIDS[2]:016x}")
    check(rc == 0 and not s2["ramp"]["bit_exact"] and s2["ramp"]["off_ramp"] == 6 and s2["ramp_offset"] == 16,
          f"one frame of stream 2 on channels 0-3: its 6 sample frames off the ramp ({s2 and s2['ramp']})")
    rc, out, j = case({("A", "base"): {"pcap": {"crf_skew": 20}}})
    c = j and [s for s in j["phases"]["A/base"]["streams"] if s["kind"] == "CRF"][0]
    check(c and c["timestamp_step_errors"] == 2, f"a CRF timestamp 50 us off its step: 2 step errors ({c and c['timestamp_step_errors']})")

    tmp = tempfile.mkdtemp(prefix="grade-psil-")
    try:
        rec, caps = fixture(tmp)
        rc, out, _ = grade(rec, caps, "--arms", "A,X")
        check(rc == 2, f"unknown arm: usage error ({rc})")
        os.unlink(os.path.join(caps, "B-flood.pcap"))
        rc, out, _ = grade(rec, caps)
        check(rc == 2 and "B-flood.pcap" in out, f"missing capture: usage error ({rc})")
        rc, out, j = grade(rec, caps, "--arms", "A")
        check(rc == 0 and all("B-A" not in v for v in j["added_delay_us"].values()), f"--arms A alone grades, no A/B ({rc})")
    finally:
        shutil.rmtree(tmp)
    print(f"{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(CACHE)
