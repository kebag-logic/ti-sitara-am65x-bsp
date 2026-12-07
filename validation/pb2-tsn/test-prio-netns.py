#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""Host test of the traffic order (docs/traffic-priority.md), in a private
user, network and mount namespace: no root, no board, no real interface.

  unshare -rnm python3 -I test-prio-netns.py [--output DIR]
  (test-prio-netns.sh runs it so)

For the board's two layouts (class B off, and on at 10 Mbit/s), each on two
kernels (ethcap-patches up to 0008's destination rules, with the port's DSCP
map on, as the 7i kernel; and with 0013's EtherType and PCP rules, the DSCP map
off, and 0031's port priority 2 with an all-zero DSCP map: untagged non-IP
frames at priority 2, untagged IP at 0), it lays out a veth "eth0" as the board's: avb-shaper.sh's own
traffic-class layout (its "layout" step) as a software mqprio with a pfifo per
queue but the shared one (TX queue 0), which gets avb-shaper.sh's prio qdisc
and priomap with a pfifo per band, the stream VLAN with the board's egress-qos-map, then avb-prio.sh start
as S95avb runs it (ethtool faked: a veth has no classifier; the fake keeps the
rules, refuses the EtherType ones as a kernel without 0013 does, and refuses
a location past 23 as the driver does (32 classifier entries less the 8 PCP
ones); the kernel's parameter directory faked, so avb-prio.sh picks the rules
by it). Then
it sends one frame of each kind through eth0, at a socket priority a sender
might pick, and checks:

  - the TX queue each kind takes (the qdisc's per-queue counters), and on the
    shared queue the prio band (per-band counters);
  - the port FIFO priority it would leave the CPSW from: the driver's
    PN_TX_PRI_MAP, built as am65_cpsw_setup_mqprio builds it from the layout
    in strict priority (ethcap 0025: class c on FIFO c + 4), indexed by the TX
    DMA channel (RX_REMAP_VLAN=0); the levels, by (FIFO, band), must come
    out strictly class A > gPTP > MRP > ATDECC/MAAP > interactive > bulk,
    each level alone at its rank, class A on FIFO 7, the shaped one;
  - the RX flow the classifier would give it on the way in (classify(): the
    default PCP map of rx_flows=6 and the rules avb-prio.sh installed, the
    priority from the tag, the DSCP when the map is on, else the port's
    default); with 0013 AECP's unicast commands on ATDECC's flow, and class A
    on its own flow when the ALE compares the inner EtherType;
  - with 0031, the host queue each received frame takes (P0_TX_PRI_MAP
    0x00007600 by its receive priority): class A 7, the untagged control
    frames (gPTP, MRP, ATDECC, MAAP) 6, untagged IP 0;
  - DSCP-marked IP floods: IPv4 and IPv6 at each of the 64 DSCPs, untagged
    and every tagged PCP. With 0013 every flood frame lands on the best effort's
    flow 1, none on gPTP's (5), ATDECC's (4) or the streams' (2), whose frames
    keep their flows; on the 0008 kernel it prints which flows the flood
    reaches (the limitation 0013 removes);
  - that a filter after avb-prio.sh's (pref 49152, where the control relay's
    mirror sits) still sees every frame: the classification continues;
  - avb-prio.sh's programs are prio_bpf.py's;
  - stop removes the filters and the rules.

It also prints the FIFO the earlier layout gave class A (FIFO 0), as a
receipt of why the layout changed. Exit 0 = pass, 1 = fail.
"""

import argparse
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SBIN = ROOT / "br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin"
ENV = ROOT / "br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env"
sys.path.insert(0, str(HERE))
import prio_bpf  # noqa: E402

PEER = bytes.fromhex("020000000002")
NEAREST = bytes.fromhex("0180c200000e")
MVRP_DA = bytes.fromhex("0180c2000021")
MMRP_DA = bytes.fromhex("0180c2000020")
ADP_DA = bytes.fromhex("91e0f0010000")
MAAP_DA = bytes.fromhex("91e0f000ff00")
STREAM_DA = bytes.fromhex("91e0f000fe01")
SO_PRIORITY = 12
COPIES = 3
# the classifier's default map with rx_flows=6 (cpsw_ale_classifier_setup_default): classifier entries 0-7
DEFAULT_FLOW = {0: 1, 1: 0, 2: 2, 3: 2, 4: 3, 5: 3, 6: 4, 7: 5}
# AM62x: 32 classifier entries; rule location L is entry 31 - L (ethcap 0008), the highest matching entry wins
NUM_POLICERS = 32
KERNELS = {"0008": {"dscp_map": True, "kind": "dst", "fallback": DEFAULT_FLOW, "port_pri": 0},
           "0013": {"dscp_map": False, "kind": "ethertype", "fallback": dict.fromkeys(range(8), 1), "port_pri": 2}}
# ethcap 0031 (strict priority): header priority 3 (class A) to host queue 7, 2 (the port's, untagged non-IP) to 6
P0_TX_PRI_MAP = 0x00007600

FAKE_ETHTOOL = r"""#!/bin/sh
# ethtool -N IF flow-type ether {dst MAC | [proto TYPE] [vlan TCI m 0x1fff]} action FLOW loc LOC
#   | -N IF delete LOC | -n IF
# A kernel with ethcap 0008 only (FAKE_KERNEL=0008) refuses the EtherType and PCP rules, as the driver does
R=__RULES__
touch "$R"
case "$1" in
-N)
	if [ "$3" = delete ]; then
		grep -q "^$4 " "$R" || exit 1
		grep -v "^$4 " "$R" > "$R.new"; cat "$R.new" > "$R"; exit 0
	fi
	[ "$3 $4" = "flow-type ether" ] || exit 2
	shift 4
	dst=- proto=- pcp=- flow= loc=
	while [ $# -gt 0 ]; do
		case "$1" in
		dst) dst=$2; shift 2 ;;
		proto) proto=$2; shift 2 ;;
		vlan) [ "$3 $4" = "m 0x1fff" ] || exit 2; pcp=$(($2 >> 13)); shift 4 ;;
		action) flow=$2; shift 2 ;;
		loc) loc=$2; shift 2 ;;
		*) exit 2 ;;
		esac
	done
	[ -n "$flow" ] && [ -n "$loc" ] || exit 2
	if [ "$proto$pcp" != -- ]; then
		[ "$dst" = - ] || exit 1
		[ "${FAKE_KERNEL:-0013}" != 0008 ] || { echo "rmgr: Cannot insert RX class rule: Operation not supported" >&2; exit 1; }
	fi
	# am65_cpsw_steer_max: 32 classifier entries less the 8 PCP ones, locations 0-23
	[ "$loc" -lt 24 ] || { echo "rmgr: Cannot insert RX class rule: No space left on device" >&2; exit 1; }
	grep -q "^$loc " "$R" && exit 1
	echo "$loc $dst $proto $pcp $flow" >> "$R" ;;
-n) cat "$R" ;;
*) exit 2 ;;
esac
"""


def run(*args, env=None, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True, env=env)


def frame(dst, etype, payload, tag=None):
    f = dst + PEER[:5] + b"\x01"
    if tag is not None:
        f += struct.pack("!HH", 0x8100, tag[0] << 13 | tag[1])
    return (f + struct.pack("!H", etype) + payload).ljust(64, b"\0")


def ipv4_udp(dscp=0):
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, dscp << 2, 28, 0, 0, 64, 17, 0, bytes([192, 0, 2, 1]),
                     bytes([192, 0, 2, 2]))
    return ip + struct.pack("!HHHH", 5201, 5201, 8, 0)


def ipv6_udp(dscp=0):
    # version 6, traffic class dscp << 2, flow label 0
    return struct.pack("!IHBB", 6 << 28 | dscp << 22, 8, 17, 64) + bytes(32) + struct.pack("!HHHH", 5201, 5201, 8, 0)


# (name, level, frame, socket priority, interface)
def cases(class_b):
    avtp = lambda st: bytes([st]) + bytes(31)  # noqa: E731
    c = [
        ("gPTP Sync", "netctl", frame(NEAREST, 0x88F7, bytes(44)), 0, "eth0"),
        ("gPTP Pdelay_Req, socket priority 3", "netctl", frame(NEAREST, 0x88F7, b"\x02" + bytes(53)), 3, "eth0"),
        ("MSRP", "mrp", frame(NEAREST, 0x22EA, bytes(40)), 0, "eth0"),
        ("MVRP", "mrp", frame(MVRP_DA, 0x88F5, bytes(40)), 0, "eth0"),
        ("MMRP", "mrp", frame(MMRP_DA, 0x88F6, bytes(40)), 0, "eth0"),
        ("ADP", "avdecc", frame(ADP_DA, 0x22F0, avtp(0xFA)), 0, "eth0"),
        ("AECP response (unicast)", "avdecc", frame(PEER, 0x22F0, avtp(0xFB)), 0, "eth0"),
        ("ACMP", "avdecc", frame(ADP_DA, 0x22F0, avtp(0xFC)), 0, "eth0"),
        ("MAAP", "avdecc", frame(MAAP_DA, 0x22F0, avtp(0xFE)), 0, "eth0"),
        ("ADP, socket priority 7", "avdecc", frame(ADP_DA, 0x22F0, avtp(0xFA)), 7, "eth0"),
        ("AVTP subtype 0xFD (not ATDECC)", "be", frame(ADP_DA, 0x22F0, avtp(0xFD)), 0, "eth0"),
        ("AAF untagged", "be", frame(STREAM_DA, 0x22F0, avtp(0x02)), 0, "eth0"),
        ("IPv4/UDP (iperf)", "be", frame(PEER, 0x0800, ipv4_udp()), 0, "eth0"),
        ("IPv4/UDP, socket priority 6 (IP TOS low delay)", "be", frame(PEER, 0x0800, ipv4_udp()), 6, "eth0"),
        ("IPv4/UDP, socket priority 7", "be", frame(PEER, 0x0800, ipv4_udp()), 7, "eth0"),
        ("IPv4/UDP, socket priority 3 (class A's)", "be", frame(PEER, 0x0800, ipv4_udp()), 3, "eth0"),
        ("ARP", "be", frame(b"\xff" * 6, 0x0806, bytes(28)), 0, "eth0"),
        ("IPv6", "be", frame(PEER, 0x86DD, bytes(40)), 0, "eth0"),
        ("LLDP", "be", frame(NEAREST, 0x88CC, bytes(30)), 0, "eth0"),
        ("priority-tagged ADP (PCP 0, VID 0)", "avdecc", frame(ADP_DA, 0x22F0, avtp(0xFA), (0, 0)), 0, "eth0"),
        ("tagged PCP 0 on the stream VLAN, socket priority 7", "be",
         frame(STREAM_DA, 0x22F0, avtp(0x02) + bytes(48)), 7, "eth0.2"),
        ("tagged PCP 0 in the frame, socket priority 6", "be",
         frame(PEER, 0x0800, ipv4_udp(), (0, 7)), 6, "eth0"),
        ("class A AAF, tag in the frame (AF_XDP's way)", "a",
         frame(STREAM_DA, 0x22F0, avtp(0x02) + bytes(48), (3, 2)), 3, "eth0"),
        ("class A AAF on the stream VLAN (packet socket's way)", "a",
         frame(STREAM_DA, 0x22F0, avtp(0x02) + bytes(48)), 3, "eth0.2"),
    ]
    for pcp in (0, 1, 4, 5, 6, 7):
        for subtype in (0xfa, 0xfb, 0xfc, 0xfe):
            c.append((f"tagged control {subtype:02x} PCP{pcp}", "avdecc",
                      frame(PEER, 0x22f0, avtp(subtype), (pcp, 0)), 7, "eth0"))
        for etype, level in ((0x88f7, "netctl"), (0x22ea, "mrp"), (0x88f5, "mrp"), (0x88f6, "mrp"), (0x0800, "be")):
            c.append((f"tagged EtherType {etype:04x} PCP{pcp}", level,
                      frame(PEER, etype, bytes(48), (pcp, 7)), 7, "eth0"))
    crf = frame(STREAM_DA, 0x22F0, avtp(0x04) + bytes(48), (3, 2))
    c.append(("class A CRF", "a", crf, 3, "eth0"))
    for proto, port, label in ((6, 22, "SSH"), (17, 123, "NTP"), (1, 0, "ICMP")):
        data = bytearray(ipv4_udp())
        data[9] = proto
        data[20:24] = struct.pack("!HH", port, port)
        c.append((label, "interactive", frame(PEER, 0x0800, data), 7, "eth0"))
    for proto, port, label in ((6, 22, "SSH6"), (17, 123, "NTP6"), (58, 0, "ICMP6")):
        data = bytearray(ipv6_udp())
        data[6] = proto
        data[40:44] = struct.pack("!HH", port, port)
        c.append((label, "interactive", frame(PEER, 0x86DD, data), 7, "eth0"))
    if class_b:
        c.append(("class B AAF on the stream VLAN", "b", frame(STREAM_DA, 0x22F0, avtp(0x02) + bytes(48)), 2, "eth0.2"))
    return c


def layout(b_mbit, tmp):
    env_file = tmp / f"avb-b{b_mbit}.env"
    env_file.write_text(f". {ENV}\nAVB_CLASS_B_MBIT={b_mbit}\n")
    out = run("sh", str(SBIN / "avb-shaper.sh"), "layout", env=dict(os.environ, AVB_ENV=str(env_file))).stdout.strip()
    ntc, pmap, queues, _, _ = out.split("|")
    pmap = [int(x) for x in pmap.split()]
    q = []
    for tc, item in enumerate(queues.split()):
        count, offset = (int(x) for x in item.split("@"))
        q.append((tc, offset, count))
    return int(ntc), pmap, q, env_file


def tx_pri_map(queues, strict=True):
    # am65_cpsw_setup_mqprio: nibble i = the FIFO of queue i's class, for the
    # queues of each class; strict priority (am65_cpsw_tc_fifo) adds 4
    nib = [0] * 8
    for tc, offset, count in queues:
        for i in range(offset, offset + count):
            nib[i] = tc + 4 if strict else tc
    return nib


def shaper_value(name):
    # a NAME="value" or NAME=value line of avb-shaper.sh
    for line in (SBIN / "avb-shaper.sh").read_text().splitlines():
        if line.startswith(name + "="):
            v = line.split("=", 1)[1].strip('"')
            return v.split(":-", 1)[1].rstrip("}") if v.startswith("${") else v
    raise RuntimeError(f"avb-shaper.sh sets no {name}")


def queue_of_tc(queues):
    return {tc: offset for tc, offset, _ in queues}


def queue_counts():
    out = json.loads(run("tc", "-s", "-j", "qdisc", "show", "dev", "eth0").stdout)
    counts = {}
    for q in out:
        parent = q.get("parent", "")
        if q.get("kind") == "pfifo" and parent.startswith("100:"):
            counts[int(parent[4:], 16) - 1] = q.get("packets", 0)
        if q.get("kind") == "pfifo" and parent.startswith("10:"):
            counts["band", int(parent[3:], 16) - 1] = q.get("packets", 0)
        if q.get("kind") == "prio" and parent.startswith("100:"):
            counts[int(parent[4:], 16) - 1] = q.get("packets", 0)
    return counts


def filter_packets(pref):
    out = json.loads(run("tc", "-s", "-j", "filter", "show", "dev", "eth0", "egress").stdout)
    for f in out:
        if f.get("pref") == pref and "options" in f:
            for a in f["options"].get("actions", []):
                return a.get("stats", {}).get("packets", 0)
    return None


def dscp_priority(dscp):
    # am65_cpsw_port_enable_dscp_map (am65-cpsw-nuss.c): RFC 8325's DSCP -> priority; any other DSCP 0
    return {56: 7, 48: 7, 46: 6, 44: 6, 40: 5, 34: 4, 36: 4, 38: 4, 32: 4, 26: 4, 28: 4, 30: 4, 24: 4,
            18: 3, 20: 3, 22: 3, 8: 1, 1: 1}.get(dscp, 0)


def rx_priority(fr, dscp_map, port_pri=0):
    """A received frame's priority (AM62x TRM 12.3.1.4.6.2): the tag's PCP; else, with DSCP on, an IP frame's DSCP
    through the port's map (RFC 8325's with dscp_map, all zero with ethcap 0031's port priority); else the port's
    priority."""
    etype = struct.unpack("!H", fr[12:14])[0]
    if etype == 0x8100:
        return struct.unpack("!H", fr[14:16])[0] >> 13
    if etype == 0x0800 and (dscp_map or port_pri):
        return dscp_priority(fr[15] >> 2) if dscp_map else 0
    if etype == 0x86DD and (dscp_map or port_pri):
        return dscp_priority((fr[14] & 0x0F) << 2 | fr[15] >> 6) if dscp_map else 0
    return port_pri


def classify(fr, rules, dscp_map, inner_etype=True, default_map=DEFAULT_FLOW, port_pri=0):
    """The RX flow the CPSW gives a frame (AM62x TRM 12.3.1.4.6.1.12), by its rx_priority(). A classifier entry
    matches when every field it enables does; the highest-numbered match wins: a rule at location L is entry 31 - L,
    above the default map's entries 0-7, which go by priority alone. inner_etype: the EtherType a tagged frame
    matches is the one after its tag (else its 0x8100)."""
    etype = struct.unpack("!H", fr[12:14])[0]
    pri = rx_priority(fr, dscp_map, port_pri)
    seen = struct.unpack("!H", fr[16:18])[0] if etype == 0x8100 and inner_etype else etype
    best = None
    for loc, dst, proto, pcp, flow in rules:
        if dst is not None and bytes.fromhex(dst.replace(":", "")) != fr[:6]:
            continue
        if proto is not None and proto != seen:
            continue
        if pcp is not None and pcp != pri:
            continue
        if best is None or NUM_POLICERS - 1 - loc > best[0]:
            best = (NUM_POLICERS - 1 - loc, flow)
    return best[1] if best else default_map[pri]


def read_rules(path):
    """The fake ethtool's rules: (location, destination, EtherType, PCP, flow), None where the rule has none."""
    out = []
    for line in path.read_text().splitlines():
        loc, dst, proto, pcp, flow = line.split()
        out.append((int(loc), None if dst == "-" else dst, None if proto == "-" else int(proto, 16),
                    None if pcp == "-" else int(pcp), int(flow)))
    return out


def dscp_flood(rules, dscp_map, inner_etype=True, default_map=DEFAULT_FLOW, port_pri=0):
    """{RX flow: count} of a DSCP-marked IP flood: IPv4 and IPv6 at each of the 64 DSCPs, untagged and every tagged PCP."""
    flows = {}
    for dscp in range(64):
        for tag in [None] + [(pcp, 7) for pcp in range(8)]:
            for fr in (frame(PEER, 0x0800, ipv4_udp(dscp), tag), frame(PEER, 0x86DD, ipv6_udp(dscp), tag)):
                f = classify(fr, rules, dscp_map, inner_etype, default_map, port_pri)
                flows[f] = flows.get(f, 0) + 1
    return dict(sorted(flows.items()))


def variant(b_mbit, kernel, tmp, failures, receipt):
    ntc, pmap, queues, env_file = layout(b_mbit, tmp)
    nib = tx_pri_map(queues)
    nq = max(o + c for _, o, c in queues)
    k = KERNELS[kernel]
    rules_file = tmp / f"rules-b{b_mbit}-{kernel}"
    fake = tmp / f"ethtool-{kernel}"
    fake.write_text(FAKE_ETHTOOL.replace("__RULES__", str(rules_file)))
    fake.chmod(0o755)
    # the kernel's parameters: ethcap 0013 adds dscp_map, which avb-prio.sh picks its rules by
    params = tmp / f"params-{kernel}"
    if kernel == "0013":
        params.mkdir(exist_ok=True)
        (params / "dscp_map").write_text("N\n")
    name = f"class B {'on' if b_mbit else 'off'}, kernel to ethcap {kernel}"
    print(f"== {name}: num_tc {ntc}, queues {queues}, PN_TX_PRI_MAP nibbles {nib}")

    run("ip", "link", "add", "eth0", "numtxqueues", str(nq), "type", "veth", "peer", "name", "wire")
    for d in ("eth0", "wire"):
        run("ip", "link", "set", d, "up")
    run("tc", "qdisc", "add", "dev", "eth0", "root", "handle", "100:", "mqprio", "num_tc", str(ntc),
        "map", *[str(x) for x in pmap], "queues", *[f"{c}@{o}" for _, o, c in queues], "hw", "0")
    shared = int(shaper_value("SHARED_QUEUE"))
    priomap = shaper_value("BE_PRIOMAP").split()
    for q in range(nq):
        if q == shared:
            run("tc", "qdisc", "replace", "dev", "eth0", "parent", f"100:{q + 1:x}", "handle", "10:",
                "prio", "bands", "3", "priomap", *priomap)
            for band in range(3):
                run("tc", "qdisc", "replace", "dev", "eth0", "parent", f"10:{band + 1}", "handle",
                    f"{band + 0x11:x}:", "pfifo", "limit", "1000")
            continue
        run("tc", "qdisc", "replace", "dev", "eth0", "parent", f"100:{q + 1:x}", "handle", f"{q + 1:x}0:",
            "pfifo", "limit", "1000")
    run("ip", "link", "add", "link", "eth0", "name", "eth0.2", "type", "vlan", "id", "2",
        "egress-qos-map", "3:3", "2:2")
    run("ip", "link", "set", "eth0.2", "up")
    time.sleep(0.2)
    env = dict(os.environ, AVB_ENV=str(env_file), AVB_ETHTOOL=str(fake), AVB_CPSW_PARAMS=str(params),
               FAKE_KERNEL=kernel)
    r = run("sh", str(SBIN / "avb-prio.sh"), "start", env=env, check=False)
    print(r.stdout, end="")
    if r.returncode != 0:
        raise RuntimeError(f"{name}: avb-prio.sh start exit {r.returncode}: {r.stderr.strip()}")
    # where the control relay's mirror sits: it must still see every frame
    run("tc", "filter", "add", "dev", "eth0", "egress", "pref", "49152", "protocol", "all", "matchall",
        "action", "gact", "pass")
    rules = read_rules(rules_file)
    # the kind avb-prio.sh picked by the kernel: eight EtherType/PCP rules with 0013, four destination ones without
    want_kind = (8, "ethertype") if k["kind"] == "ethertype" else (4, "dst")
    got_kind = (len(rules), "dst" if rules and all(x[1] for x in rules) else
                "ethertype" if rules and all(x[2] is not None and x[1] is None for x in rules) else "mixed")
    if got_kind != want_kind:
        failures.append(f"{name}: avb-prio.sh installed {got_kind[0]} rules of kind {got_kind[1]}, want {want_kind}")

    tc_of = {"be": 0, "avdecc": pmap[6], "netctl": pmap[7], "mrp": pmap[4], "interactive": pmap[1], "a": pmap[3]}
    if b_mbit:
        tc_of["b"] = pmap[2]
    qtc = queue_of_tc(queues)
    fifo_rank = {}
    socks = {}
    sent = 0
    rows = []
    for cname, level, fr, prio, ifname in cases(b_mbit > 0):
        if ifname not in socks:
            s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
            s.bind((ifname, 0))
            socks[ifname] = s
        s = socks[ifname]
        s.setsockopt(socket.SOL_SOCKET, SO_PRIORITY, prio)
        before = queue_counts()
        for _ in range(COPIES):
            s.send(fr)
            sent += 1
        time.sleep(0.02)
        after = queue_counts()
        moved = {q: after.get(q, 0) - before.get(q, 0) for q in range(nq) if after.get(q, 0) != before.get(q, 0)}
        bands = {b: after.get(("band", b), 0) - before.get(("band", b), 0) for b in range(3)
                 if after.get(("band", b), 0) != before.get(("band", b), 0)}
        want_q = qtc[tc_of[level]]
        tagged = ifname != "eth0" or fr[12:14] == b"\x81\x00"
        if ifname != "eth0":
            pcp = {3: 3, 2: 2}.get(prio, 0)
        elif tagged:
            pcp = struct.unpack("!H", fr[14:16])[0] >> 13
        else:
            pcp = None
        got_q = next(iter(moved)) if len(moved) == 1 else None
        fifo = nib[got_q] if got_q is not None else None  # Q8 RX_REMAP_VLAN=0
        band = 0
        if got_q == shared:
            band = next(iter(bands)) if len(bands) == 1 and bands[next(iter(bands))] == COPIES else None
            if band is None:
                failures.append(f"{name}: {cname}: shared queue bands moved {bands}, want one band +{COPIES}")
        wire = fr if ifname == "eth0" else fr[:12] + struct.pack("!HH", 0x8100, pcp << 13 | 2) + fr[12:]
        flow = classify(wire, rules, k["dscp_map"], default_map=k["fallback"], port_pri=k["port_pri"])
        flow_outer = classify(wire, rules, k["dscp_map"], inner_etype=False, default_map=k["fallback"],
                              port_pri=k["port_pri"])
        host_q = (P0_TX_PRI_MAP >> 4 * rx_priority(wire, k["dscp_map"], k["port_pri"])) & 7
        ok = moved == {want_q: COPIES}
        if not ok:
            failures.append(f"{name}: {cname}: queues moved {moved}, want queue {want_q} +{COPIES}")
        fifo_rank.setdefault(level, set()).add((fifo, band))
        rows.append({"case": cname, "level": level, "socket_priority": prio, "via": ifname,
                     "tx_queue": got_q, "want_tx_queue": want_q, "port_fifo": fifo, "band": band, "rx_flow": flow, "host_queue": host_q,
                     "rx_flow_outer_etype": flow_outer, "ok": ok})
        print(f"  {'ok  ' if ok else 'FAIL'} {cname:52s} prio {prio} -> queue {got_q} (want {want_q}),"
              f" FIFO {fifo}{f' band {band}' if got_q == shared else ''}, RX flow {flow}")

    # the levels, by the FIFO they leave from and their band in front of the
    # shared ring: strictly ordered, class A on its shaped FIFO 7
    order = ["a", "b", "netctl", "avdecc", "be"] if b_mbit else ["a", "netctl", "mrp", "avdecc", "interactive", "be"]
    fifos = []
    for lv in order:
        f = fifo_rank.get(lv, set())
        if len(f) != 1:
            failures.append(f"{name}: level {lv} leaves from (FIFO, band)s {sorted(f, key=str)}, want one")
            fifos.append(None)
        else:
            fifos.append(next(iter(f)))
    ranks = [None if f is None or None in f else (f[0], -f[1]) for f in fifos]
    if None in ranks or ranks != sorted(ranks, reverse=True) or len(set(ranks)) != len(ranks):
        failures.append(f"{name}: (FIFO, band) by level {dict(zip(order, fifos))} are not strictly in the order")
    if fifos and (fifos[0] is None or fifos[0][0] != 7):
        failures.append(f"{name}: class A leaves from {fifos[0]}, not the highest (shaped) FIFO 7")
    print(f"  (FIFO, band) by level: {dict(zip(order, fifos))}")

    # receive side: gPTP/MRP and ATDECC off the best effort's flow 1, the streams on theirs
    want_flow = {"gPTP Sync": 5, "MSRP": 6, "MVRP": 6, "MMRP": 6, "ADP": 4, "ACMP": 4, "MAAP": 4,
                 "IPv4/UDP (iperf)": 1, "class A AAF, tag in the frame (AF_XDP's way)": 2,
                 "class A AAF on the stream VLAN (packet socket's way)": 2, "class B AAF on the stream VLAN": 2}
    if kernel == "0013":
        # AECP by its EtherType; LLDP no longer with gPTP, by the destination they share
        want_flow.update({"AECP response (unicast)": 4, "LLDP": 1, "ARP": 1, "IPv6": 1})
    else:
        want_flow.update({"AECP response (unicast)": 1, "LLDP": 5})
    for row in rows:
        w = want_flow.get(row["case"])
        if w is not None and row["rx_flow"] != w:
            failures.append(f"{name}: {row['case']} on RX flow {row['rx_flow']}, want {w}")
    # toward the host (0031): class A, then the untagged control frames, then untagged IP
    if kernel == "0013":
        want_host = {"gPTP Sync": 6, "MSRP": 6, "MVRP": 6, "MMRP": 6, "ADP": 6, "ACMP": 6, "MAAP": 6,
                     "AECP response (unicast)": 6, "IPv4/UDP (iperf)": 0,
                     "class A AAF, tag in the frame (AF_XDP's way)": 7,
                     "class A AAF on the stream VLAN (packet socket's way)": 7}
        for row in rows:
            w = want_host.get(row["case"])
            if w is not None and row["host_queue"] != w:
                failures.append(f"{name}: {row['case']} to host queue {row['host_queue']}, want {w}")
        print(f"  toward the host: {dict((r['case'], r['host_queue']) for r in rows if r['case'] in want_host)}")
        # The alternate outer-EtherType model is diagnostic, not an accepted
        # fallback: class A must match the inner EtherType on the board.

    # DSCP-marked IP floods: with 0013 all on the best effort's flow; the frames above keep their flows (checked)
    flood = dscp_flood(rules, k["dscp_map"], default_map=k["fallback"], port_pri=k["port_pri"])
    flood_outer = dscp_flood(rules, k["dscp_map"], inner_etype=False, default_map=k["fallback"],
                             port_pri=k["port_pri"])
    total = sum(flood.values())
    if kernel == "0013":
        forced_dscp = dscp_flood(rules, True, default_map=k["fallback"], port_pri=k["port_pri"])
        if set(forced_dscp) - {1, 7}:
            failures.append(f"{name}: forcing DSCP mapping admits IP to protected flows: {forced_dscp}")
        if flood != {1: total - 128, 7: 128} or flood_outer != {1: total}:
            failures.append(f"{name}: a DSCP-marked IP flood reaches RX flows {flood} (outer EtherType: "
                            f"{flood_outer}), want all {total} frames on flow 1")
        else:
            print(f"  DSCP flood: {total} frames (128 IP/PCP1 on interactive flow 7); remaining (IPv4, IPv6 x 64 DSCPs, untagged and all eight PCPs) on RX flow 1; gPTP/MRP "
                  "stay on 5/6, ATDECC on 4, class A on 2")
    else:
        print(f"  DSCP flood, the DSCP map on (the limitation 0013 removes): {total} frames reach RX flows {flood}")

    seen = filter_packets(49152)
    if seen != sent:
        failures.append(f"{name}: the filter at pref 49152 saw {seen} of {sent} frames")
    else:
        print(f"  pref 49152 (the relay's mirror) saw all {sent} frames: the classification continues")

    r = run("sh", str(SBIN / "avb-prio.sh"), "stop", env=env, check=False)
    left = run("tc", "filter", "show", "dev", "eth0", "egress").stdout
    if r.returncode != 0 or any(f"pref {p} " in left for p in (48001, 48002, 48003, 48004, 48005, 48006, 48007)) or rules_file.read_text():
        failures.append(f"{name}: stop left filters or rules: exit {r.returncode}, {left!r}, {rules_file.read_text()!r}")
    else:
        print("  stop: filters and rules removed")
    for s in socks.values():
        s.close()
    run("ip", "link", "del", "eth0")
    receipt[name] = {"num_tc": ntc, "map": pmap, "queues": queues, "pn_tx_pri_map": nib, "dscp_map": k["dscp_map"],
                     "rules": rules, "fifo_by_level": dict(zip(order, fifos)), "cases": rows,
                     "dscp_flood_rx_flows": flood}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    links = run("ip", "-o", "link", "show").stdout.split("\n")
    # a user namespace of its own (not the initial identity map), so its mount
    # of sysfs below can only land in a mount namespace that namespace owns
    initial_userns = Path("/proc/self/uid_map").read_text().split() == ["0", "0", "4294967295"]
    if os.geteuid() != 0 or initial_userns or [x for x in links if x.strip() and ": lo:" not in x]:
        print("run in network and mount namespaces of its own: unshare -rnm python3 -I test-prio-netns.py",
              file=sys.stderr)
        return 2
    # this namespace's interfaces in /sys/class/net, where the scripts look
    run("mount", "-t", "sysfs", "sysfs", "/sys")
    failures = []
    receipt = {}
    # the programs avb-prio.sh carries are prio_bpf.py's
    text = (SBIN / "avb-prio.sh").read_text()
    for var, prog in (("BPF_UNTAGGED", "UNTAGGED"), ("BPF_TAGGED_NOT_SR", "TAGGED_NOT_SR"),
                      ("BPF_NETCTL", "NETCTL"), ("BPF_MRP", "MRP"), ("BPF_AVDECC", "AVDECC")):
        if f'{var}="{prio_bpf.PROGRAMS[prog]}"' not in text:
            failures.append(f"avb-prio.sh {var} is not prio_bpf.py {prog}")
    relay = (SBIN / "control-relay.sh").read_text()
    for prog in ("RELAY_AVDECC", "UNMARKED"):
        if f'"{prio_bpf.PROGRAMS[prog]}"' not in relay:
            failures.append(f"control-relay.sh does not carry prio_bpf.py {prog}")
    # the earlier layout: class A on queue 1 of 2; its PCP 3 frames index nibble 3
    old = tx_pri_map([(0, 0, 1), (1, 1, 1)], strict=False)
    print(f"the earlier layout: 2 classes, queues 1@0 1@1: nibbles {old}: class A (PCP 3) left from FIFO {old[3]},"
          f" its cbs on FIFO 1")
    receipt["earlier_layout_class_a_fifo"] = old[3]
    run("ip", "link", "set", "lo", "up")
    # no IPv6 of the kernel's own (router solicitations, reports) among the counted frames
    for conf in ("all", "default"):
        Path(f"/proc/sys/net/ipv6/conf/{conf}/disable_ipv6").write_text("1\n")
    with tempfile.TemporaryDirectory() as t:
        for kernel in ("0013",):
            for b in (0,):
                variant(b, kernel, Path(t), failures, receipt)
    receipt["failures"] = failures
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "prio-netns.json").write_text(json.dumps(receipt, indent=1) + "\n")
    for f in failures:
        print("FAIL", f)
    print("RESULT:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
