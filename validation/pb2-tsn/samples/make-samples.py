#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

"""Regenerate the committed fixtures the self-tests judge.

Every fixture is synthetic and deterministic (fixed seeds): the tool outputs
(cyclictest, tc, ethtool) follow the formats those tools print,
and the captures are built frame by frame. Replace a text fixture with a real
capture from the bench whenever one is available.

    python3 -I make-samples.py            # rewrite every fixture next to this file
    python3 -I make-samples.py --v12 DIR  # the V1.2 known-latency captures, into DIR

Exit 0 = written, 2 = usage error.
"""

import argparse
import math
import os
import random
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
sys.path.insert(0, KIT)
import avtplib as A  # noqa: E402
from ramplib import Ramp  # noqa: E402

DST = bytes.fromhex("91e0f000fe00")
SRC = bytes.fromhex("020000000012")
SID_8CH = 0x020000FFFE000012
SID_2CH = 0x020000FFFE000013
PTO = 2_000_000
STEP = 125_000
SPF = 6


def write(name, text):
    path = os.path.join(HERE, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


# ------------------------------------------------------------ cyclictest ----

def cyclictest(maxes, total=18_000_000, truncated=False):
    rnd = random.Random(1)
    ncpu = len(maxes)
    out = ["# /dev/cpu_dma_latency set to 0us", "# Histogram"]
    for us in range(0, 400):
        row = []
        for c in range(ncpu):
            v = int(total * math.exp(-((us - 8) ** 2) / 8.0) / 5.0) if us < 30 else 0
            if us == maxes[c]:
                v = max(v, 1)
            row.append(v)
        out.append(f"{us:06d} " + "\t".join(f"{v:06d}" for v in row))
    if truncated:
        return "\n".join(out[:120]) + "\n"
    out.append("# Total: " + " ".join(f"{total:09d}" for _ in maxes))
    out.append("# Min Latencies: " + " ".join(f"{rnd.randint(3, 5):05d}" for _ in maxes))
    out.append("# Avg Latencies: " + " ".join(f"{rnd.randint(7, 11):05d}" for _ in maxes))
    out.append("# Max Latencies: " + " ".join(f"{m:05d}" for m in maxes))
    out.append("# Histogram Overflows: " + " ".join("00000" for _ in maxes))
    out.append("# Histogram Overflow at cycle number:")
    for c in range(ncpu):
        out.append(f"# Thread {c}:")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ gPTP ----
# The gPTP fixtures (gptp-status-*.txt, gptp-watch-*.txt) are not generated:
# they are `milan-dp -g` and milan-gptp-watch outputs from the bench.


# ---------------------------------------------------------------- shaper ----

def qdisc(offloaded=True):
    off = " offloaded" if offloaded else ""
    return f"""qdisc mqprio 100: root refcnt 9{off} tc 3 map 0 0 1 2 0 0 0 0 0 0 0 0 0 0 0 0
             queues:(0:0) (1:1) (2:2)
             mode:channel
             shaper:bw_rlimit\tmin_rate:0bit 1Mbit 17Mbit \tmax_rate:0bit 2Mbit 20Mbit
 Sent 98765432 bytes 412345 pkt (dropped 0, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
qdisc pfifo_fast 0: parent 100:3 bands 3 priomap 1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1
 Sent 4950000 bytes 21153 pkt (dropped 0, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
qdisc pfifo_fast 0: parent 100:2 bands 3 priomap 1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1
 Sent 120000 bytes 1000 pkt (dropped 0, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
qdisc pfifo_fast 0: parent 100:1 bands 3 priomap 1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1
 Sent 93695432 bytes 390192 pkt (dropped 0, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
"""


def privflags(rrobin):
    return f"Private flags for eth0:\np0-rx-ptype-rrobin: {'on' if rrobin else 'off'}\n"


def ethtool_s(pri):
    host = ["p0_rx_good_frames", "p0_rx_multicast_frames", "p0_tx_good_frames"]
    lines = ["NIC statistics:"]
    for k in host:
        lines.append(f"     {k}: 123456")
    for p in range(8):
        lines.append(f"     p0_tx_pri{p}: {1000 * p}")
    lines.append("     rx_good_frames: 445566")
    lines.append("     tx_good_frames: 778899")
    for p in range(8):
        lines.append(f"     tx_pri{p}: {pri.get(p, 0)}")
    for p in range(8):
        lines.append(f"     tx_pri{p}_bcnt: {pri.get(p, 0) * 238}")
    for p in range(8):
        lines.append(f"     tx_pri{p}_drop: 0")
    return "\n".join(lines) + "\n"


def shaper_dir(name, offloaded=True, rrobin=False, move=(0, 1, 2)):
    before = {0: 500000, 1: 1000, 2: 80000}
    after = dict(before)
    for p in move:
        after[p] += {0: 812000, 1: 2000, 2: 80000}[p]
    write(f"shaper-{name}/qdisc.txt", qdisc(offloaded))
    write(f"shaper-{name}/privflags.txt", privflags(rrobin))
    write(f"shaper-{name}/stats-before.txt", ethtool_s(before))
    write(f"shaper-{name}/stats-after.txt", ethtool_s(after))


# ------------------------------------------------------------------ prio ----
# check-prio.sh's readings: the 4-class layout avb-shaper.sh sets with class B
# off, avb-prio.sh's filters and steering rules, the counters around 10 s with
# streams, gPTP and an ATDECC controller on the link, and the RX NAPI threads.

PRIO_LAYOUT = "4| 0 0 0 3 0 0 1 2 0 0 0 0 0 0 0 0|1@0 1@1 1@2 1@3|0 0 0 20mbit|0 0 0 20mbit\n"


def prio_qdisc(ntc=4, cbs=("100:4",)):
    out = [f"qdisc mqprio 100: root refcnt 9 offloaded tc {ntc} map 0 0 0 3 0 0 1 2 0 0 0 0 0 0 0 0 ",
           "             queues:" + " ".join(f"({q}:{q})" for q in range(ntc)) + " ",
           "             mode:dcb", "             shaper:dcb", ""]
    for q in range(ntc, 0, -1):
        parent = f"100:{q}"
        if parent in cbs:
            out.append(f"qdisc cbs 8001: parent {parent} hicredit 30 locredit -1470 sendslope -980000 idleslope 20000 offload 1 ")
        else:
            out.append(f"qdisc pfifo_fast 0: parent {parent} bands 3 priomap 1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1")
    out.append("qdisc clsact ffff: parent ffff:fff1 ")
    return "\n".join(out) + "\n"


def prio_filters():
    out = []
    for i, (pref, prio, pkt) in enumerate(((48001, "none", 812000), (48002, "none", 0), (48003, ":7", 1830),
                                           (48004, ":6", 412)), 1):
        out += [f"filter protocol all pref {pref} bpf chain 0 ",
                f"filter protocol all pref {pref} bpf chain 0 handle 0x1 not_in_hw bytecode '...'",
                f"\taction order 1: skbedit  priority {prio} continue",
                f"\t index {i} ref 1 bind 1 installed 600 sec used 0 sec",
                "\tAction statistics:",
                f"\tSent {pkt * 90} bytes {pkt} pkt (dropped 0, overlimits 0 requeues 0) ",
                "\tbacklog 0b 0p requeues 0", ""]
    return "\n".join(out)


def prio_rules(flows=(5, 5, 4, 4)):
    """ethtool -n: avb-prio.sh's rules by destination (a kernel with ethcap 0008, without 0013)."""
    macs = ("01:80:C2:00:00:0E", "01:80:C2:00:00:21", "91:E0:F0:01:00:00", "91:E0:F0:00:FF:00")
    out = ["6 RX rings available", "Total 4 rules", ""]
    for loc, (mac, flow) in enumerate(zip(macs, flows), 18):
        out += [f"Filter: {loc}", "\tFlow Type: Raw Ethernet",
                "\tSrc MAC addr: 00:00:00:00:00:00 mask: FF:FF:FF:FF:FF:FF",
                f"\tDest MAC addr: {mac} mask: 00:00:00:00:00:00",
                "\tEthertype: 0x0 mask: 0xFFFF", f"\tAction: Direct to queue {flow}", ""]
    return "\n".join(out)


def prio_rules_ethertype(flows=(2, 2, 5, 5, 5, 4), locs=range(18, 24)):
    """ethtool -n (ethtool 7.1's rxclass.c format): avb-prio.sh's rules by EtherType and PCP (ethcap 0013)."""
    matches = (("0x22F0", "0x6000"), ("0x22F0", "0x4000"), ("0x88F7", None), ("0x22EA", None), ("0x88F5", None),
               ("0x22F0", None))
    out = ["6 RX rings available", "Total 6 rules", ""]
    for loc, (etype, tci), flow in sorted(zip(locs, matches, flows)):
        out += [f"Filter: {loc}", "\tFlow Type: Raw Ethernet",
                "\tSrc MAC addr: 00:00:00:00:00:00 mask: FF:FF:FF:FF:FF:FF",
                "\tDest MAC addr: 00:00:00:00:00:00 mask: FF:FF:FF:FF:FF:FF",
                f"\tEthertype: {etype} mask: 0x0"]
        if tci:
            out += ["\tVLAN EtherType: 0x0 mask: 0xffff", f"\tVLAN: {tci} mask: 0x1fff",
                    "\tUser-defined: 0x0 mask: 0xffffffffffffffff"]
        out += [f"\tAction: Direct to queue {flow}", ""]
    return "\n".join(out)


def prio_stats(pri, drops):
    lines = ["NIC statistics:"]
    for p in range(8):
        lines.append(f"     tx_pri{p}: {pri.get(p, 0)}")
    for p in range(8):
        lines.append(f"     tx_pri{p}_drop: {drops.get(p, 0)}")
    return "\n".join(lines) + "\n"


def prio_irqs(counts):
    out = ["           CPU0       CPU1       CPU2       CPU3       "]
    for q in range(6):
        cpu2 = counts[q] if q == 2 else 0
        cpu0 = 0 if q == 2 else counts[q]
        out.append(f" {423 + q}: {cpu0:10d} {0:10d} {cpu2:10d} {0:10d}  MSI-INTA {1971731 + q} Level     8000000.ethernet-rx{q}")
    return "\n".join(out) + "\n"


def prio_dir(name, layout=PRIO_LAYOUT, cbs=("100:4",), drops=None, flows=(5, 5, 4, 4), napi=None, rules=None,
             dscp=None):
    """rules: ethtool -n's text (default: the destination rules with flows); dscp: dscp.txt's (None: no file)."""
    before = {0: 500000, 1: 3000, 2: 9000, 3: 2000000}
    after = {0: before[0] + 812000, 1: before[1] + 412, 2: before[2] + 1830, 3: before[3] + 80000}
    irq_before = [4, 90000, 2000000, 0, 3000, 9000]
    irq_after = [4, 902000, 2080000, 0, 3400, 10800]
    napi = napi or {0: 1, 1: 1, 2: 59, 3: 1, 4: 39, 5: 59}
    write(f"prio-{name}/layout.txt", layout)
    write(f"prio-{name}/qdisc.txt", prio_qdisc(cbs=cbs))
    write(f"prio-{name}/filters.txt", prio_filters())
    write(f"prio-{name}/rules.txt", rules if rules is not None else prio_rules(flows))
    if dscp is not None:
        write(f"prio-{name}/dscp.txt", dscp)
    write(f"prio-{name}/stats-before.txt", prio_stats(before, {}))
    write(f"prio-{name}/stats-after.txt", prio_stats(after, drops or {}))
    write(f"prio-{name}/irq-before.txt", prio_irqs(irq_before))
    write(f"prio-{name}/irq-after.txt", prio_irqs(irq_after))
    write(f"prio-{name}/napi.txt", "".join(f"rx {q} pid {590 + q} policy 1 prio {napi[q]}\n" for q in range(6)))


# ---------------------------------------------------------------- usbnet ----

def usbnet_dir(name, rps="1", woken=0, packets=52):
    """check-usbnet.sh's readings: usb0's rx-0 rps_cpus, and the snapshots around 10 s of traffic in which
    `packets` frames came in on usb0, processed by backlog_napi/0 or, unsteered, by backlog_napi/3."""
    before = {"rx_packets": 15230, "backlog_napi/0": 4120, "backlog_napi/1": 3, "backlog_napi/2": 3,
              "backlog_napi/3": 3}
    after = dict(before)
    after["rx_packets"] += packets
    after["backlog_napi/3" if woken else "backlog_napi/0"] += max(woken, packets - 4)
    write(f"usbnet-{name}/rps.txt", f"rx-0 {rps}\n")
    write(f"usbnet-{name}/before.txt", "".join(f"{k} {v}\n" for k, v in before.items()))
    write(f"usbnet-{name}/after.txt", "".join(f"{k} {v}\n" for k, v in after.items()))


# -------------------------------------------------------------- captures ----

def aaf_stream(n_frames, channels, sid, rnd, latency_ns, t0_ns, gap_at=None, tv0_at=(), bad_step_at=None):
    """Frames of one AAF stream carrying a counting ramp, with their peer RX times."""
    ramp = Ramp(channels)
    recs = []
    for i in range(n_frames):
        ingress = t0_ns + i * STEP
        avtp = ingress + PTO
        if bad_step_at is not None and i == bad_step_at:
            avtp += 50
        if gap_at is not None and i == gap_at:
            continue
        vals = ramp.chunk(i * SPF, SPF)
        payload = b"".join(struct.pack("!I", v) for v in vals)
        fr = A.build_aaf_frame(DST, SRC, sid, i, avtp, payload, channels,
                               tv=0 if i in tv0_at else 1)
        lat = latency_ns(i) if callable(latency_ns) else latency_ns
        rx = ingress + lat + rnd.randint(-2000, 2000)
        recs.append((rx, fr))
    return recs


def other_frames(t0):
    gptp = bytes.fromhex("0180c200000e") + SRC + struct.pack("!H", 0x88F7) + bytes(44)
    adp = bytes.fromhex("91e0f0010000") + SRC + struct.pack("!H", A.ETH_P_AVTP) + bytes([0xFA, 0x01]) + bytes(66)
    crf = DST + SRC + struct.pack("!HH", A.ETH_P_8021Q, (3 << 13) | 2) + struct.pack("!H", A.ETH_P_AVTP) \
        + bytes([A.AVTP_SUBTYPE_CRF, 0x81]) + bytes(18) + bytes(48)
    return [(t0 + 10_000, gptp), (t0 + 20_000, adp), (t0 + 30_000, crf)]


def captures():
    rnd = random.Random(5)
    t0 = 1_791_450_000_000_000_000
    recs = aaf_stream(400, 8, SID_8CH, rnd, 400_000, t0) + other_frames(t0)
    recs.sort(key=lambda r: r[0])
    A.write_pcap(os.path.join(HERE, "aaf-pass.pcap"), recs)

    rnd = random.Random(6)
    recs = aaf_stream(400, 2, SID_2CH, rnd, 400_000, t0, gap_at=200, tv0_at=(300, 301), bad_step_at=350)
    A.write_pcap(os.path.join(HERE, "aaf-fail.pcap"), recs)

    rnd = random.Random(7)
    recs = aaf_stream(400, 2, SID_2CH, rnd, lambda i: 300_000 + (i * 7919) % 600_000, t0)
    A.write_pcap(os.path.join(HERE, "latency-pass.pcap"), recs)
    rnd = random.Random(8)
    recs = aaf_stream(400, 2, SID_2CH, rnd, lambda i: 2_500_000 if i == 123 else 300_000 + (i * 7919) % 600_000, t0)
    A.write_pcap(os.path.join(HERE, "latency-fail.pcap"), recs)


def v12(outdir):
    """Known latencies, across a 32-bit wrap of the AVTP time, ns and us captures."""
    os.makedirs(outdir, exist_ok=True)
    wrap = 1 << 32
    t0 = 417_000 * wrap - 60_000_000  # 60 ms before a wrap of the low 32 bits
    known = []
    recs = []
    ramp = Ramp(2)
    for i in range(1000):
        lat = 150_000 + i * 1_013 + (i % 7) * 333_333  # 150 us .. ~3.1 ms
        if i == 999:
            lat = -5_000  # one early frame: reported as negative
        ingress = t0 + i * STEP
        payload = b"".join(struct.pack("!I", v) for v in ramp.chunk(i * SPF, SPF))
        fr = A.build_aaf_frame(DST, SRC, SID_2CH, i, ingress + PTO, payload, 2)
        recs.append((ingress + lat, fr))
        known.append((i % 256, lat))
    A.write_pcap(os.path.join(outdir, "known-ns.pcap"), recs, nanosecond=True)
    A.write_pcap(os.path.join(outdir, "known-us.pcap"), recs, nanosecond=False)
    with open(os.path.join(outdir, "known.csv"), "w") as f:
        f.write("index,seq,latency_ns\n")
        for i, (seq, lat) in enumerate(known):
            f.write(f"{i},{seq},{lat}\n")


def ramps():
    gen = os.path.join(KIT, "ramp-gen.py")
    for name, extra in (("ramp-pass.wav", []), ("ramp-fail.wav", ["--drop-frame", "1000"])):
        subprocess.run([sys.executable, "-I", gen, os.path.join(HERE, name), "--channels", "2",
                        "--frames", "4800", "--lead-silence", "64"] + extra,
                       check=True, stdout=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--v12", metavar="DIR", help="write only the V1.2 known-latency captures into DIR")
    a = ap.parse_args()
    if a.v12:
        v12(a.v12)
        return
    write("cyclictest-pass.txt", cyclictest([48, 52, 61, 39]))
    write("cyclictest-fail.txt", cyclictest([48, 137, 61, 39]))
    write("cyclictest-truncated.txt", cyclictest([48, 52, 61, 39], truncated=True))
    shaper_dir("pass")
    shaper_dir("fail-rrobin", rrobin=True)
    shaper_dir("fail-nooffload", offloaded=False)
    shaper_dir("fail-notmoving", move=(0, 1))
    prio_dir("pass")
    prio_dir("fail-layout", layout=PRIO_LAYOUT.replace(" 0 0 0 3 0 0 1 2 ", " 0 0 1 2 0 0 0 0 "))
    prio_dir("fail-nocbs", cbs=())
    prio_dir("fail-drops", drops={2: 3})
    prio_dir("fail-steer", flows=(1, 1, 4, 4))
    prio_dir("fail-napi", napi={0: 59, 1: 59, 2: 59, 3: 1, 4: 39, 5: 59})
    # a kernel with ethcap 0013: EtherType and PCP rules, the DSCP map off
    prio_dir("pass-ethertype", rules=prio_rules_ethertype(), dscp="N\n")
    prio_dir("fail-dscp", rules=prio_rules_ethertype(), dscp="Y\n")
    prio_dir("fail-etype-order", rules=prio_rules_ethertype(locs=(19, 20, 21, 22, 23, 18)), dscp="N\n")
    prio_dir("fail-etype-steer", rules=prio_rules_ethertype(flows=(2, 2, 5, 5, 5, 1)), dscp="N\n")
    usbnet_dir("pass")
    usbnet_dir("fail-unsteered", rps="0", woken=48)
    usbnet_dir("fail-woken", woken=48)
    usbnet_dir("fail-rps", rps="f")
    usbnet_dir("fail-notraffic", packets=2)
    captures()
    ramps()
    total = 0
    for root, _d, files in os.walk(HERE):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    print(f"make-samples: fixtures in {HERE}, {total} bytes")


if __name__ == "__main__":
    main()
