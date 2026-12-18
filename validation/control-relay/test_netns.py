#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# Usage: unshare -nm python3 test_netns.py --output NEW_DIRECTORY
# Requires root with network-namespace privileges, ip, tc and nft.
# Creates isolated virtual links, exercises policy, and writes JSON receipts.

"""Replay a generated Ethernet pcap through the installed relay in a NEW netns.
Run: sudo unshare -nm python3 test_netns.py --output /absolute/receipt-dir [--baseline]
Synthetic unicast addresses and protocol-defined multicast destinations occur in the fixture.
"""
import argparse
import json
import os
import re
from pathlib import Path
import socket
import struct
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "br2-external/board/bb-pocketbeagle2/rootfs-overlay"
MAGIC = b"CTLTEST!"


def run(*args, **kw):
    return subprocess.run(args, check=True, text=True, **kw)


def without_priority_tag(frame):
    """The frame as the relay must hand it to the USB host. An outer 802.1Q
    tag with VID 0 only carries a priority and names no VLAN (IEEE 802.1Q-2018
    9.6); usb0 is an untagged port, so that tag does not cross. Others stay."""
    if frame[12:14] == b"\x81\x00" and struct.unpack("!H", frame[14:16])[0] & 0x0fff == 0:
        return frame[:12] + frame[16:]
    return frame


def tagged_on_usb(frame, want):
    # What a USB host that reads the EtherType at offset 12 drops: la_avdecc's
    # pcap interface (Hive) compiles "ether proto 0x22f0" and checks it again.
    return frame[12:14] in (b"\x81\x00", b"\x88\xa8") and want[12:14] != frame[12:14]


def cases():
    result = []
    def add(name, etype, payload, expected, tags=(), dst=b"\x02\x00\x00\x00\x00\x12", vid=7):
        idx = len(result)
        frame = dst + b"\x02\x00\x00\x00\x00\x11"
        for tpid, pcp, *tag_vid in tags:
            frame += struct.pack("!HH", tpid, pcp << 13 | (tag_vid[0] if tag_vid else vid))
        frame += struct.pack("!H", etype) + payload
        frame = frame.ljust(80, b"\0") + MAGIC + struct.pack("!I", idx)
        result.append((name, frame, expected))
    for tagname, tags, tagok in [("plain", (), True),
            *[(f"q{p}", ((0x8100, p),), p not in (2, 3)) for p in range(8)],
            ("ad0", ((0x88a8, 0),), True),
            ("qq0", ((0x88a8, 0), (0x8100, 0)), True),
            ("qq-inner-A", ((0x88a8, 0), (0x8100, 3)), False),
            ("qq-outer-B", ((0x88a8, 2), (0x8100, 0)), False),
            ("three-tags", ((0x88a8, 0), (0x8100, 0), (0x8100, 0)), False)]:
        for name, etype in [("IPv4", 0x0800), ("ARP", 0x0806), ("IPv6", 0x86dd),
                            ("gPTP", 0x88f7), ("MSRP", 0x22ea), ("MVRP", 0x88f5),
                            ("MMRP", 0x88f6), ("LLDP", 0x88cc), ("unknown", 0x1234)]:
            add(f"{tagname}/{name}", etype, b"\0" * 32, tagok and etype in (0x800, 0x806, 0x86dd), tags)
        # Exhaustive: no masking of the subtype control/data bit is allowed.
        for subtype in range(256):
            add(f"{tagname}/AVTP-{subtype:02x}", 0x22f0, bytes([subtype]) + bytes(31),
                len(tags) <= 2 and subtype in (0xfa, 0xfb, 0xfc), tags)
    for subtype, name in [(0xfa, "ADP-multicast"), (0xfc, "ACMP-multicast"),
                          (0xfb, "AECP-unsolicited")]:
        add(name, 0x22f0, bytes([subtype]) + bytes(31), True,
            dst=bytes.fromhex("91e0f0010000"))
    # VID-zero ATDECC crosses at every PCP, untagged toward USB.
    for pcp in range(8):
        for name, etype, first, dst in [
                ("ADP", 0x22f0, 0xfa, bytes.fromhex("91e0f0010000")),
                ("ACMP", 0x22f0, 0xfc, bytes.fromhex("91e0f0010000")),
                ("AECP", 0x22f0, 0xfb, b"\x02\x00\x00\x00\x00\x12"),
                ("IPv4", 0x0800, 0x45, b"\x02\x00\x00\x00\x00\x12"),
                ("ARP", 0x0806, 0x00, b"\xff" * 6),
                ("IPv6", 0x86dd, 0x60, bytes.fromhex("3333000000fb"))]:
            add(f"priority-tag-{pcp}/{name}", etype, bytes([first]) + bytes(31),
                etype == 0x22f0 or pcp not in (2, 3),
                ((0x8100, pcp),), dst=dst, vid=0)
    # Only the outer tag can be a priority tag that USB drops; an inner one,
    # or one under a VLAN, is forwarded as it is.
    add("priority-tag-0+q0/ADP", 0x22f0, b"\xfa" + bytes(31), True,
        ((0x8100, 0, 0), (0x8100, 0, 7)), dst=bytes.fromhex("91e0f0010000"))
    add("q0+priority-tag-0/ADP", 0x22f0, b"\xfa" + bytes(31), True,
        ((0x8100, 0, 7), (0x8100, 0, 0)), dst=bytes.fromhex("91e0f0010000"))
    add("ad-vid0/ADP", 0x22f0, b"\xfa" + bytes(31), True, ((0x88a8, 0, 0),),
        dst=bytes.fromhex("91e0f0010000"))
    return result


def write_pcap(path, frames):
    with path.open("wb") as f:
        f.write(struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1))
        for i, (_, frame, _) in enumerate(frames):
            f.write(struct.pack("<IIII", i // 100, i % 100 * 10000, len(frame), len(frame)))
            f.write(frame)


def read_pcap(path):
    with path.open("rb") as f:
        assert len(f.read(24)) == 24
        while hdr := f.read(16):
            _, _, n, orig = struct.unpack("<IIII", hdr)
            assert n == orig
            yield f.read(n)


def sock(ifname):
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    s.bind((ifname, 0))
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    s.setsockopt(263, 8, 1)  # PACKET_AUXDATA reconstructs stripped VLAN tags
    s.setblocking(False)
    return s


def drain_frames(s):
    found = []
    while True:
        try:
            frame, ancillary, _, _ = s.recvmsg(65535, 1024)
            for level, kind, value in ancillary:
                if level == 263 and kind == 8 and len(value) >= 20:
                    status, _, _, _, _, tci, tpid = struct.unpack("=IIIHHHH", value[:20])
                    if status & 16:
                        frame = frame[:12] + struct.pack("!HH", tpid if status & 64 else 0x8100, tci) + frame[12:]
        except BlockingIOError:
            return found
        p = frame.find(MAGIC)
        if p >= 0 and len(frame) >= p + len(MAGIC) + 4:
            found.append((struct.unpack("!I", frame[p + len(MAGIC):p + len(MAGIC) + 4])[0], frame))


def drain(s):
    return [idx for idx, _ in drain_frames(s)]


def add_port(a, b, ntx):
    run("ip", "link", "add", a, "numtxqueues", ntx, "numrxqueues", "8", "type", "veth", "peer", "name", b)
    for dev in (a, b):
        run("ip", "link", "set", dev, "up")
        Path(f"/proc/sys/net/ipv6/conf/{dev}/disable_ipv6").write_text("1\n")


def setup_namespace(args):
    assert os.geteuid() == 0, "needs a disposable root network namespace"
    # Refuse the initial namespace, even if its interfaces happen to be empty.
    assert os.readlink("/proc/self/ns/net") != os.readlink("/proc/1/ns/net"), "use unshare -nm"
    assert os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt"), "use unshare -nm"
    run("mount", "-t", "sysfs", "sysfs", "/sys")
    args.output.mkdir(parents=True, exist_ok=True)
    Path("/proc/sys/net/ipv4/ip_forward").write_text("0\n")
    Path("/proc/sys/net/ipv6/conf/all/forwarding").write_text("0\n")
    fixture = cases()
    write_pcap(args.output / "classes.pcap", fixture)
    (args.output / "classes.json").write_text(json.dumps([(n, ok) for n, _, ok in fixture], indent=2) + "\n")
    for a, b, ntx in [("eth0", "wire", "4"), ("usb0", "host", "8")]:
        add_port(a, b, ntx)
    # The board's strict-priority egress layout (avb-shaper.sh, docs/traffic-priority.md):
    # DMA3 AAF+CRF (104:), 2 gPTP (103:), 1 MRP (102:), 0 shared, with the prio
    # qdisc in front of it: band 0 ATDECC/MAAP (111:), 1 interactive (112:), 2 bulk (113:).
    run("tc", "qdisc", "add", "dev", "eth0", "root", "handle", "100:", "mqprio",
        "num_tc", "4", "map", "0", "0", "0", "3", "1", "0", "0", "2", *(["0"] * 8),
        "queues", "1@0", "1@1", "1@2", "1@3", "hw", "0")
    for i in range(2, 5):
        run("tc", "qdisc", "replace", "dev", "eth0", "parent", f"100:{i}",
            "handle", f"{100+i}:", "pfifo", "limit", "64")
    run("tc", "qdisc", "replace", "dev", "eth0", "parent", "100:1", "handle", "10:", "prio", "bands", "3",
        "priomap", *"2 1 2 2 2 2 0 2 2 2 2 2 2 2 2 2".split())
    for i in range(1, 4):
        run("tc", "qdisc", "replace", "dev", "eth0", "parent", f"10:{i}",
            "handle", f"{110+i}:", "pfifo", "limit", "64")
    run("sh", str(OVERLAY / "usr/sbin/usb-net-priority.sh"), "usb0",
        env=dict(os.environ, USB_NET_RULES_DIR=str(OVERLAY / "etc/avb")))
    check_usb_socket_priorities({name: frame for name, frame, _ in fixture})
    qdisc_before = subprocess.check_output(["tc", "qdisc", "show", "dev", "eth0"], text=True)
    Path("/sys/class/net/usb0/queues/rx-0/rps_cpus").write_text("1\n")
    env = None
    if not args.baseline:
        env = dict(os.environ, CONTROL_RELAY_RULES=str(args.rules.resolve()),
                   CONTROL_RELAY_BPF=str(args.bpf.resolve()),
                   CONTROL_RELAY_STATE=str(args.output / "state"),
                   CONTROL_RELAY_LOGGER=str(fake_logger(args.output)))
        run("sh", str(OVERLAY / "usr/sbin/control-relay.sh"), "start", env=env)
        # Directly measure the CPU at all four virtual receive hooks. A copy
        # outside CPU 0 is dropped here and fails the end-to-end replay.
        for dev in ("cr-e", "cr-u", "cr-eth", "cr-usb"):
            if dev in ("cr-eth", "cr-usb"):
                run("tc", "qdisc", "add", "dev", dev, "clsact")
            run("tc", "filter", "add", "dev", dev, "ingress", "pref", "1", "protocol", "all",
                "bpf", "bytecode", "4,32 0 0 4294963236,21 0 1 0,6 0 0 0,6 0 0 1",
                "action", "gact", "drop")
    names = ("wire", "host", "eth0") if args.baseline else ("wire", "host", "eth0", "cr-e", "cr-u", "cr-eth", "cr-usb")
    endpoints = {n: sock(n) for n in names}
    # Same receive policy as milan-linux softfab.c.
    endpoints["eth0"].setsockopt(263, 23, 1)  # PACKET_IGNORE_OUTGOING
    paths = [("wire", "host"), ("host", "wire")]
    if not args.baseline:
        paths += [("cr-e", "cr-u"), ("cr-u", "cr-e")]
    return fixture, endpoints, paths, qdisc_before, env


def replay_fixture(args, fixture, endpoints, paths, failures):
    for src, dst in paths:
        received = []
        captured = []
        for s in endpoints.values():
            drain(s)
        for frame in read_pcap(args.output / "classes.pcap"):
            endpoints[src].send(frame)
            time.sleep(.0025)  # below packet/byte budgets, including scheduler bursts
            captured += drain_frames(endpoints[dst])
        time.sleep(.1)
        captured += drain_frames(endpoints[dst])
        received = [idx for idx, _ in captured]
        for idx, frame in captured:
            want = fixture[idx][1]
            if (src, dst) == ("wire", "host"):
                want = without_priority_tag(want)
            if frame != want and tagged_on_usb(frame, want):
                failures.append(f"{src}->{dst} {fixture[idx][0]} keeps its priority tag: a USB host "
                                "that reads the EtherType at offset 12 drops it, as la_avdecc "
                                "(Hive) does with 'ether proto 0x22f0'")
            elif frame != want:
                failures.append(f"{src}->{dst} altered bytes in {fixture[idx][0]}")
        counts = {i: received.count(i) for i in set(received)}
        for i, (name, _, ok) in enumerate(fixture):
            if counts.get(i, 0) != int(ok):
                failures.append(f"{src}->{dst} {name}: expected {int(ok)}, got {counts.get(i, 0)}")
        if src in ("wire", "host") and not args.baseline:
            for dev in ("cr-eth", "cr-usb"):
                forbidden = [i for i in drain(endpoints[dev]) if not fixture[i][2]]
                if forbidden:
                    failures.append(f"forbidden frame entered bridge on {dev}: {forbidden[:8]}")
        print(f"{src}->{dst}: {len(fixture)} classes, {len(received)} forwarded", flush=True)


def check_local_delivery(fixture, endpoints, failures):
    # Local ATDECC now has its own usb0 socket (usb_control.c). The relay
    # must not inject a duplicate command into the eth0 AF_PACKET socket.
    # Unmarked legacy local frames still use the relay; the daemon marks
    # its own frames and sends its USB copy directly.
    for name in ("q0/AVTP-fb", "plain/AVTP-fb"):
        for s in endpoints.values():
            drain(s)
        idx = next(i for i, (n, _, _) in enumerate(fixture) if n == name)
        frame = fixture[idx][1]
        endpoints["host"].send(frame)
        time.sleep(.05)
        got = drain(endpoints["eth0"])
        if got:
            failures.append(f"duplicate local AF_PACKET request {name}: got {got}")
    for s in endpoints.values():
        drain(s)
    endpoints["eth0"].send(frame)
    time.sleep(.05)
    got = drain(endpoints["host"])
    if got != [idx]:
        failures.append(f"local AF_PACKET notification: expected one {idx}, got {got}")
    # No physical master or root-qdisc change is allowed.
    for dev in ("eth0", "usb0"):
        if Path(f"/sys/class/net/{dev}/master").exists():
            failures.append(f"{dev} was enslaved")
    return frame


def checksum(data):
    data += b"\0" * (len(data) % 2)
    s = sum(struct.unpack(f"!{len(data) // 2}H", data))
    s = (s >> 16) + (s & 0xffff)
    return ~(s + (s >> 16)) & 0xffff


def check_local_ip_once(endpoints, failures):
    # The USB host's IPv4 to this board's usb0 address reaches its stack once,
    # on usb0, so one echo request gets one reply. The local eth0 copy is for
    # the AF_PACKET entity's AVDECC only. rp_filter 0, as on the board.
    mac = {d: bytes.fromhex(Path(f"/sys/class/net/{d}/address").read_text().strip().replace(":", ""))
           for d in ("usb0", "host")}
    for conf in ("all", "default", "eth0", "usb0"):
        Path(f"/proc/sys/net/ipv4/conf/{conf}/rp_filter").write_text("0\n")
    run("ip", "addr", "add", "192.0.2.2/24", "dev", "usb0")
    run("ip", "neigh", "replace", "192.0.2.1", "lladdr", mac["host"].hex(":"), "dev", "usb0",
        "nud", "permanent")
    icmp = struct.pack("!BBHHH", 8, 0, 0, 0x4352, 1) + MAGIC + struct.pack("!I", 0xffffffff)
    icmp = icmp[:2] + struct.pack("!H", checksum(icmp)) + icmp[4:]
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(icmp), 1, 0, 64, 1, 0,
                     socket.inet_aton("192.0.2.1"), socket.inet_aton("192.0.2.2"))
    ip = ip[:10] + struct.pack("!H", checksum(ip)) + ip[12:]
    for s in endpoints.values():
        drain(s)
    endpoints["host"].send(mac["usb0"] + mac["host"] + b"\x08\x00" + ip + icmp)
    time.sleep(.2)
    replies = [f for _, f in drain_frames(endpoints["host"])
               if f[12:14] == b"\x08\x00" and f[23] == 1 and f[34] == 0]
    if len(replies) != 1:
        failures.append(f"IPv4 echo from USB to the board: expected one reply, got {len(replies)}")
    run("ip", "addr", "del", "192.0.2.2/24", "dev", "usb0")


def check_board_addressed(endpoints, failures):
    # A frame addressed to the board itself, to its usb0 or its eth0 address,
    # is for the board's own stack, which receives it on its arrival port.
    # The relay copies it neither way: the USB host's ssh to the board must
    # not leave on eth0, nor a wire peer's unicast to the board reach the USB
    # host. A unicast to any other station still crosses, once, each way.
    mac = {d: bytes.fromhex(Path(f"/sys/class/net/{d}/address").read_text().strip().replace(":", ""))
           for d in ("usb0", "eth0", "host", "wire")}
    remote = bytes.fromhex("020000000099")
    cases = [("host", "wire", mac["usb0"], 0xb0a40001, 0), ("host", "wire", mac["eth0"], 0xb0a40002, 0),
             ("wire", "host", mac["eth0"], 0xb0a40003, 0), ("wire", "host", mac["usb0"], 0xb0a40004, 0),
             ("host", "wire", remote, 0xb0a40005, 1), ("wire", "host", remote, 0xb0a40006, 1)]
    for src, dst, to, tag, want in cases:
        for s in endpoints.values():
            drain(s)
        payload = bytes(20) + MAGIC + struct.pack("!I", tag)
        endpoints[src].send(to + mac[src] + b"\x08\x00" + payload + bytes(max(0, 46 - len(payload))))
        time.sleep(.1)
        got = drain(endpoints[dst]).count(tag)
        if got != want:
            failures.append(f"IPv4 {src} -> {to.hex(':')} seen {got} times on {dst}, expected {want}")


def check_flood_limits(endpoints, frame, failures):
    # Unpaced burst traffic must be policed before mirroring.
    # The offered-load assertion requires more than 2000 sent packets.
    for s in endpoints.values():
        drain(s)
    flood_start = time.monotonic()
    sent = 0
    seen = []
    while time.monotonic() - flood_start < 1:
        for _ in range(50):
            endpoints["host"].send(frame)
            sent += 1
        seen += drain(endpoints["wire"])
        time.sleep(.0005)
    time.sleep(.05)
    seen += drain(endpoints["wire"])
    duration = time.monotonic() - flood_start
    if len(seen) > 1000 * duration + 40 or sent <= 2000 or not seen:
        failures.append(f"packet flood: sent {sent}, received {len(seen)}, duration {duration}")
    print(f"flood: sent {sent}, forwarded {len(seen)}, seconds {duration:.3f}", flush=True)
    for s in endpoints.values():
        drain(s)
    large = frame.ljust(1514, b"\0")
    start_bytes = time.monotonic()
    received_large = []
    while time.monotonic() - start_bytes < 1:
        for _ in range(10):
            endpoints["host"].send(large)
        received_large += drain(endpoints["wire"])
        time.sleep(.005)
    time.sleep(.05)
    received_large += drain(endpoints["wire"])
    elapsed_bytes = time.monotonic() - start_bytes
    if not received_large or len(received_large) * 1514 > 250000 * elapsed_bytes + 16384:
        failures.append(f"byte budget: forwarded {len(received_large)} full-size frames in {elapsed_bytes}")
    print(f"byte flood: forwarded {len(received_large)} full-size frames in {elapsed_bytes:.3f}s", flush=True)


LOAD = 0x7f000000  # budget-test frame numbers: the kind in bits 16-23


def load_frame(dst, src, etype, first, kind, seq, size, tags=()):
    frame = dst + src + b"".join(struct.pack("!HH", tpid, tci) for tpid, tci in tags)
    frame += struct.pack("!H", etype) + bytes([first])
    return frame.ljust(size - 12, b"\0") + MAGIC + struct.pack("!I", LOAD | kind << 16 | seq)


def check_avdecc_budget(endpoints, failures, seconds=3.0):
    # A busy AVB network: IP multicast over the whole relay budget, and stream,
    # gPTP and MSRP multicast the relay never copies. No AVDECC frame may be
    # lost to them; IP keeps within the share it has.
    remotes = [bytes.fromhex(f"020000000a0{i}") for i in range(1, 4)]
    adp = bytes.fromhex("91e0f0010000")
    host = b"\x02\x00\x00\x00\x00\x11"
    ip = [(bytes.fromhex("01005e0000fb"), 0x0800, 0x45), (bytes.fromhex("3333000000fb"), 0x86dd, 0x60)]
    other = [(bytes.fromhex("91e0f000fe01"), 0x22f0, 0x02, ((0x8100, 3 << 13 | 2),)),
             (bytes.fromhex("0180c200000e"), 0x88f7, 0x10, ()),
             (bytes.fromhex("0180c200000e"), 0x22ea, 0x00, ())]
    for src, dst, control in [
            ("wire", "host", lambda seq, i: load_frame(adp, remotes[i], 0x22f0, 0xfa, 0, seq, 82)),
            ("host", "wire", lambda seq, i: load_frame(remotes[i], host, 0x22f0, 0xfb, 0, seq, 92)),
            ("cr-e", "cr-u", lambda seq, i: load_frame(adp, remotes[i], 0x22f0, 0xfa, 0, seq, 82))]:
        time.sleep(1.1)  # every budget full again
        for s in endpoints.values():
            drain(s)
        sent = {0: 0, 1: 0, 2: 0}
        got = []
        start = time.monotonic()
        tick = 0
        # The load comes from the sending side's own stations: a source address
        # seen on both sides would move in the bridge's table.
        sources = [host] if src == "host" else remotes
        while time.monotonic() - start < seconds:
            for n in range(15):  # 3000 IP frames/s of 200 bytes: 4.8 Mbit/s
                mac, etype, first = ip[n % 2]
                endpoints[src].send(load_frame(mac, sources[n % len(sources)], etype, first, 1, sent[1], 200))
                sent[1] += 1
            for n in range(10):  # 2000 frames/s the relay must not even count
                mac, etype, first, tags = other[n % 3]
                endpoints[src].send(load_frame(mac, sources[n % len(sources)], etype, first, 2, sent[2], 300, tags))
                sent[2] += 1
            if tick % 20 == 0:  # each of three entities every 100 ms
                for i in range(3):
                    endpoints[src].send(control(sent[0], i))
                    sent[0] += 1
            got += drain_frames(endpoints[dst])
            tick += 1
            time.sleep(max(0, start + tick * .005 - time.monotonic()))
        time.sleep(.2)
        got += drain_frames(endpoints[dst])
        elapsed = time.monotonic() - start
        kinds = {0: [], 1: [], 2: []}
        for idx, frame in got:
            if idx & 0xff000000 == LOAD:
                kinds[idx >> 16 & 0xff].append(idx & 0xffff)
        missing = sorted(set(range(sent[0])) - set(kinds[0]))
        print(f"{src}->{dst} under load: AVDECC {len(kinds[0])}/{sent[0]}, IP {len(kinds[1])}/{sent[1]}, "
              f"other {len(kinds[2])}/{sent[2]} in {elapsed:.3f} s", flush=True)
        if missing or len(kinds[0]) != sent[0]:
            failures.append(f"{src}->{dst}: {len(missing)} of {sent[0]} AVDECC frames lost under "
                            f"{sent[1]} IP and {sent[2]} other multicast frames: IP spent their budget")
        if not kinds[1] or len(kinds[1]) > 500 * elapsed + 16 + 16:
            failures.append(f"{src}->{dst}: IP forwarded {len(kinds[1])} in {elapsed:.3f} s, "
                            "outside its 500/s share of the budget")
        if kinds[2]:
            failures.append(f"{src}->{dst}: {len(kinds[2])} stream/gPTP/MSRP frames forwarded")
    time.sleep(.2)
    for s in endpoints.values():
        drain(s)


def qdisc_packets(dev):
    return {q["handle"]: q.get("packets", 0)
            for q in json.loads(subprocess.check_output(["tc", "-s", "-j", "qdisc", "show", "dev", dev]))}


def check_relay_priority(fixture, endpoints, failures, n=20):
    # The traffic order on the relay (docs/traffic-priority.md): relayed ATDECC
    # in eth0's shared queue's ATDECC band (111:) and usb0's first band (511:);
    # the relay's other copies in the shared queue's bulk band (113:) and usb0's
    # second band (512:). Locally sourced IP also uses this band.
    frames = {name: frame for name, frame, _ in fixture}
    for src, dev, kinds in [
            ("host", "eth0", [("plain/AVTP-fa", "111:"), ("plain/IPv4", "113:"),
                *[(f"q{pcp}/AVTP-fb", "111:") for pcp in range(8)],
                *[(f"q{pcp}/IPv4", "113:") for pcp in (0,1,4,5,6,7)],
                ("qq0/AVTP-fa", "111:"), ("ad0/AVTP-fc", "111:")]),
            ("wire", "usb0", [("plain/AVTP-fa", "511:"), ("plain/IPv4", "512:"),
                ("q7/AVTP-fb", "511:"), ("qq0/AVTP-fa", "511:")])]:
        for name, handle in kinds:
            time.sleep(.2)
            before = qdisc_packets(dev)
            for _ in range(n):
                endpoints[src].send(frames[name])
                time.sleep(.005)
            time.sleep(.1)
            after = qdisc_packets(dev)
            moved = {h: after[h] - before.get(h, 0) for h in after if after[h] != before.get(h, 0)}
            for h in ("100:", "10:", "51:", "ffff:"):  # the roots, the shared queue's prio and clsact count every frame
                moved.pop(h, None)
            print(f"{src}->{dev} relayed {name}: {moved}", flush=True)
            if moved != {handle: n}:
                failures.append(f"{src}->{dev} relayed {name}: queues moved {moved}, want {handle} +{n}")
            for s in endpoints.values():
                drain(s)
    check_usb_socket_priorities(frames)
    for s in endpoints.values():
        drain(s)


def check_usb_socket_priorities(frames):
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    s.bind(("usb0", 0))
    for name, priority, expected in [("plain/IPv4", 6, "512:"), ("plain/IPv4", 0x510001, "512:"),
                                     ("q2/AVTP-fb", 0, "511:"), ("qq-inner-A/AVTP-fc", 0, "511:"),
                                     ("plain/AVTP-fa", 0x510002, "511:")]:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_PRIORITY, priority)
        before = qdisc_packets("usb0")
        s.send(frames[name])
        time.sleep(.05)
        after = qdisc_packets("usb0")
        moved = {h: after[h] - before.get(h, 0) for h in after
                 if after[h] != before.get(h, 0) and h not in ("51:", "ffff:")}
        print(f"usb0 local {name} at priority {priority:#x}: {moved}", flush=True)
        if moved != {expected: 1}:
            raise AssertionError(f"usb0 {name} at {priority:#x}: {moved}, want {expected} +1")
    s.close()


def check_queue_preservation(args, fixture, endpoints, qdisc_before, failures):
    # Egress priority spoofing via VLAN PCP 7 must still use TC0. The relay's
    # copies use the shared queue 0, bulk's band and, ATDECC's, ATDECC's band;
    # only local traffic may touch the gPTP/MRP and class A queues.
    counts = qdisc_packets("eth0")
    if counts.get("113:", 0) == 0 or counts.get("111:", 0) == 0 or any(counts.get(h, 0) for h in ("102:", "103:", "104:", "112:")):
        failures.append(f"forwarded queue counts must use the shared queue's ATDECC and bulk bands only: {counts}")
    for priority, handle in ((3, "104:"), (7, "103:"), (6, "111:")):
        endpoints["eth0"].setsockopt(socket.SOL_SOCKET, socket.SO_PRIORITY, priority)
        stream = fixture[0][1][:12] + bytes.fromhex("22f002") + fixture[0][1][15:]
        endpoints["eth0"].send(stream)
        time.sleep(.02)
        if qdisc_packets("eth0").get(handle, 0) != counts.get(handle, 0) + 1:
            failures.append(f"local priority {priority} did not retain its class queue")
        if drain(endpoints["host"]):
            failures.append("local AVTP stream escaped to USB")
    endpoints["eth0"].setsockopt(socket.SOL_SOCKET, socket.SO_PRIORITY, 0)
    with (args.output / "rules.txt").open("w") as f:
        run("nft", "list", "table", "bridge", "control_relay", stdout=f)
        for dev in ("eth0", "usb0", "cr-e", "cr-u", "cr-eth", "cr-usb"):
            for direction in ("ingress", "egress"):
                run("tc", "-s", "filter", "show", "dev", dev, direction, stdout=f)
        run("tc", "-s", "qdisc", "show", "dev", "eth0", stdout=f)
    # Compare root/children only: adding clsact is the intentional change.
    after = subprocess.check_output(["tc", "qdisc", "show", "dev", "eth0"], text=True)
    if qdisc_before != "".join(line + "\n" for line in after.splitlines() if "clsact" not in line):
        failures.append("root mqprio/children changed")


def fake_logger(out):
    path = out / "logger"
    path.write_text(f'#!/bin/sh\necho "$*" >> "{out / "relay.log"}"\n')
    path.chmod(0o755)
    return path


def crosses(src, dst, frame, idx, wait=0.5):
    """Whether one frame sent on src reaches dst, on new sockets: usb0 may be
    another device since the last look."""
    tx, rx = sock(src), sock(dst)
    try:
        drain_frames(rx)
        tx.send(frame)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if any(i == idx for i, _ in drain_frames(rx)):
                return True
            time.sleep(0.02)
        return False
    finally:
        tx.close()
        rx.close()


def usb0():
    net = Path("/sys/class/net/usb0")
    return int((net / "ifindex").read_text()), int((net / "flags").read_text(), 16) & 1


def eth0_half():
    """What a usb0 return must leave as it is: eth0's filters, their counters,
    eth0's promiscuous mode and the devices of the relay's eth0 half."""
    filters = {d: subprocess.check_output(["tc", "filter", "show", "dev", "eth0", d], text=True)
               for d in ("ingress", "egress")}
    counted = "".join(subprocess.check_output(["tc", "-s", "filter", "show", "dev", "eth0", d], text=True)
                      for d in ("ingress", "egress"))
    sent = [int(n) for n in re.findall(r"Sent \d+ bytes (\d+) pkt", counted)]
    link = json.loads(subprocess.check_output(["ip", "-d", "-j", "link", "show", "dev", "eth0"], text=True))[0]
    devices = {dev: int(Path(f"/sys/class/net/{dev}/ifindex").read_text()) for dev in ("cr-br", "cr-eth", "cr-e")}
    return dict(filters=filters, sent=sent, promiscuity=link["promiscuity"],
                promisc="PROMISC" in link["flags"], devices=devices)


class Monitors:
    """tc monitor and ip monitor link while usb0 drops and returns: every
    filter and link change the relay makes, eth0's included if it made one."""

    def __init__(self, out, name):
        self.paths = [out / f"{name}.tc-monitor", out / f"{name}.link-monitor"]
        self.procs = [subprocess.Popen(cmd, stdout=path.open("w"), stderr=subprocess.STDOUT)
                      for cmd, path in zip((["tc", "monitor"], ["ip", "-o", "monitor", "link"]), self.paths)]
        time.sleep(0.3)

    def stop(self):
        time.sleep(0.3)
        for proc in self.procs:
            proc.terminate()
            proc.wait(timeout=5)
        return [path.read_text().splitlines() for path in self.paths]


def check_eth0_untouched(before, monitors, when, failures):
    """eth0's filters and promiscuous mode untouched: no tc or link event names
    eth0, the same filters, counters that only grew, the same promiscuity and
    the same eth0-half devices. The monitors saw usb0's half made again."""
    tc_lines, link_lines = monitors.stop()
    if not any("dev usb0" in line for line in tc_lines):
        failures.append(f"usb0 returned, {when}: tc monitor saw no usb0 filter change; it proves nothing")
    touched = [line for line in tc_lines if re.search(r"\bdev eth0\b", line)]
    touched += [line for line in link_lines if re.search(r"^(Deleted )?\d+: eth0[:@]", line)]
    if touched:
        failures.append(f"usb0 returned, {when}: eth0 changed: {touched[:4]}")
    after = eth0_half()
    for key in ("filters", "promiscuity", "promisc", "devices"):
        if after[key] != before[key]:
            failures.append(f"usb0 returned, {when}: eth0 {key} {before[key]} became {after[key]}")
    if len(after["sent"]) != len(before["sent"]) or any(a < b for a, b in zip(after["sent"], before["sent"])):
        failures.append(f"usb0 returned, {when}: eth0 filter counters {before['sent']} became {after['sent']}")
    if not before["promisc"]:
        failures.append("the relay did not set eth0 promiscuous")


def check_usb_return(args, fixture, failures):
    """usb0 drops and comes back, the same device or another one, as the USB
    host goes away and returns or the gadget is set up again: the relay's
    watcher attaches the relay to it again by itself, both ways, and never
    changes usb0. The first carrier, as the host first connects, attaches
    nothing again. Only the relay's usb0 half is attached again: eth0's
    filters and promiscuous mode are never touched (check_eth0_untouched)."""
    idx = next(i for i, (name, _, _) in enumerate(fixture) if name == "ADP-multicast")
    adp = fixture[idx][1]
    ipv4 = next(i for i, (name, _, _) in enumerate(fixture) if name == "plain/IPv4")
    log = args.output / "relay.log"
    state = args.output / "state"

    def lines():
        return log.read_text().splitlines() if log.exists() else []

    def saved(name):
        return (state / name).read_text().strip() if (state / name).exists() else None

    def both_ways(when):
        for src, dst in (("wire", "host"), ("host", "wire")):
            if not crosses(src, dst, adp, idx):
                failures.append(f"usb0 returned, {when}: ADP {src} -> {dst} not relayed")
            if not crosses(src, dst, fixture[ipv4][1], ipv4):
                failures.append(f"usb0 returned, {when}: IPv4 {src} -> {dst} not relayed")

    def attached_again(n, when, seconds=5.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and len(lines()) < n:
            time.sleep(0.1)
        got = lines()
        if len(got) != n or "attached to it again" not in got[-1]:
            failures.append(f"usb0 returned, {when}: the watcher's log {got}, want {n} lines, the last one attached")

    both_ways("before")
    # the USB host goes away and comes back: usb0 the same device, its carrier off, then on
    before = usb0()
    eth0_before = eth0_half()
    monitors = Monitors(args.output, "same-device")
    run("ip", "link", "set", "host", "down")
    time.sleep(2.5)
    run("ip", "link", "set", "host", "up")
    attached_again(1, "the same device")
    check_eth0_untouched(eth0_before, monitors, "the same device", failures)
    both_ways("the same device")
    if usb0() != before:
        failures.append(f"the watcher changed usb0: ifindex and IFF_UP {before}, now {usb0()}")
    # the gadget set up again: a new usb0, as tdm8-uac2.sh gadget-up makes it
    eth0_before = eth0_half()
    monitors = Monitors(args.output, "another-device")
    run("ip", "link", "del", "usb0")
    time.sleep(1.5)
    add_port("usb0", "host", "8")
    run("sh", str(OVERLAY / "usr/sbin/usb-net-priority.sh"), "usb0",
        env=dict(os.environ, USB_NET_RULES_DIR=str(OVERLAY / "etc/avb")))
    Path("/sys/class/net/usb0/queues/rx-0/rps_cpus").write_text("1\n")
    attached_again(2, "another device")
    check_eth0_untouched(eth0_before, monitors, "another device", failures)
    both_ways("another device")
    if saved("usb0.ifindex") != str(usb0()[0]):
        failures.append("the relay not recorded on the new usb0")
    check_requirement_on_return(args, fixture, adp, idx, both_ways, lines, failures)
    check_partial_eth0_on_return(both_ways, lines, failures)
    check_eth0_down_on_return(args, both_ways, lines, failures)
    # stop ends the watcher; a relay started before the host connects is not
    # attached again at the host's first carrier
    pid = saved("watch.pid")
    if pid is None:
        failures.append("no watcher recorded (watch.pid)")
    env = dict(os.environ, CONTROL_RELAY_RULES=str(args.rules.resolve()), CONTROL_RELAY_BPF=str(args.bpf.resolve()),
               CONTROL_RELAY_STATE=str(state), CONTROL_RELAY_LOGGER=str(args.output / "logger"))
    run("sh", str(OVERLAY / "usr/sbin/control-relay.sh"), "stop", env=env)
    if pid is not None and Path(f"/proc/{pid}").exists():
        failures.append(f"stop left the watcher {pid} running")
    run("ip", "link", "set", "host", "down")
    attached = len(lines())
    run("sh", str(OVERLAY / "usr/sbin/control-relay.sh"), "start", env=env)
    time.sleep(1.5)
    run("ip", "link", "set", "host", "up")
    time.sleep(3)
    if len(lines()) != attached:
        failures.append(f"the host's first carrier attached the relay again: {lines()[attached:]}")
    both_ways("first connected after the start")
    print(f"usb0 returned: {len(lines())} attachments by the watcher; {lines()}", flush=True)


def bounce_host(lines, settle=0.0):
    """The USB host goes away and comes back; the watcher's log lines from then."""
    n = len(lines())
    run("ip", "link", "set", "host", "down")
    time.sleep(2.5)
    run("ip", "link", "set", "host", "up")
    time.sleep(settle)
    return n


def wait_attached(lines, n, seconds=6.0):
    """Whether the watcher logged "the relay attached to it again" after line n."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if any("the relay attached to it again" in line for line in lines()[n:]):
            return True
        time.sleep(0.1)
    return False


def check_requirement_on_return(args, fixture, adp, idx, both_ways, lines, failures):
    """IP forwarding on while usb0 returns: the watcher's re-attach checks the
    start's requirements too. It fails and logs it, nothing crosses to the
    host, and it attaches the usb0 half once forwarding is off again, with
    eth0 untouched all along."""
    eth0_before = eth0_half()
    monitors = Monitors(args.output, "forwarding-on")
    Path("/proc/sys/net/ipv4/ip_forward").write_text("1\n")
    try:
        n = bounce_host(lines, settle=3.0)
        got = lines()[n:]
        if not any("the relay not attached" in line for line in got) or wait_attached(lines, n, 0.1):
            failures.append(f"usb0 returned with IP forwarding on: the watcher's log {got}, want a failure only")
        if crosses("wire", "host", adp, idx):
            failures.append("usb0 returned with IP forwarding on: ADP relayed to the USB host")
    finally:
        Path("/proc/sys/net/ipv4/ip_forward").write_text("0\n")
    if not wait_attached(lines, n):
        failures.append(f"IP forwarding off again: the watcher did not attach the relay: {lines()[n:]}")
    check_eth0_untouched(eth0_before, monitors, "IP forwarding on, then off", failures)
    both_ways("IP forwarding off again")


def check_partial_eth0_on_return(both_ways, lines, failures):
    """A part of the eth0 half missing or down when usb0 returns (eth0's shared
    mirror, cr-e's redirect to eth0, the nft forward chain's rules, a relay
    device down): the watcher restarts the whole relay. Both classes cross
    both ways again, and frames to the board's own MACs cross neither way."""
    for what, cmd in [("eth0's ingress mirror pref 49153", ("tc", "filter", "del", "dev", "eth0", "ingress", "pref", "49153")),
                      ("eth0's egress mirror pref 49152", ("tc", "filter", "del", "dev", "eth0", "egress", "pref", "49152")),
                      ("cr-e's redirect to eth0", ("tc", "filter", "del", "dev", "cr-e", "ingress", "pref", "49153")),
                      ("the nft forward chain flushed", ("nft", "flush", "chain", "bridge", "control_relay", "forward")),
                      ("cr-e down", ("ip", "link", "set", "cr-e", "down")),
                      ("cr-br down", ("ip", "link", "set", "cr-br", "down"))]:
        run(*cmd)
        n = bounce_host(lines)
        if not wait_attached(lines, n):
            failures.append(f"{what}, usb0 returned: not attached again: {lines()[n:]}")
        both_ways(what)
        for direction in ("ingress", "egress"):
            for pref in ("49152", "49153"):
                listing = subprocess.check_output(["tc", "filter", "show", "dev", "eth0", direction, "pref", pref], text=True)
                if "Egress Mirror to device cr-e" not in listing:
                    failures.append(f"{what}, usb0 returned: eth0's {direction} mirror {pref} not made again")
        fresh = {name: sock(name) for name in ("host", "wire")}
        try:
            board = []
            check_board_addressed(fresh, board)
            failures.extend(f"{what}, usb0 returned: {f}" for f in board)
        finally:
            for s in fresh.values():
                s.close()


def check_eth0_down_on_return(args, both_ways, lines, failures):
    """eth0 without a carrier (no Ethernet cable) when usb0 returns: the eth0
    half is whole, so only the usb0 half is attached again and eth0 is left
    alone. USB-only operation does not need eth0's carrier."""
    run("ip", "link", "set", "wire", "down")
    try:
        eth0_before = eth0_half()
        monitors = Monitors(args.output, "eth0-no-carrier")
        n = bounce_host(lines)
        if not wait_attached(lines, n):
            failures.append(f"eth0 without carrier, usb0 returned: not attached again: {lines()[n:]}")
        check_eth0_untouched(eth0_before, monitors, "eth0 without carrier", failures)
    finally:
        run("ip", "link", "set", "wire", "up")
    time.sleep(1)
    both_ways("eth0's carrier back")


def check_cleanup(args, env, failures):
    run("sh", str(OVERLAY / "usr/sbin/control-relay.sh"), "stop", env=env)
    run("sh", str(OVERLAY / "usr/sbin/control-relay.sh"), "stop", env=env)
    if Path("/sys/class/net/cr-br").exists():
        failures.append("stop left the private bridge")
    invalid = args.output / "invalid.nft"
    invalid.write_text("this is not an nft ruleset\n")
    failed = subprocess.run(["sh", str(OVERLAY / "usr/sbin/control-relay.sh"), "start"],
                            env=dict(env, CONTROL_RELAY_RULES=str(invalid.resolve())),
                            capture_output=True, text=True)
    if failed.returncode == 0 or Path("/sys/class/net/cr-br").exists():
        failures.append("invalid policy did not fail closed")
    if (args.output / "state/owned").read_text().strip() != "0":
        failures.append("failed startup did not relinquish ownership")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--rules", type=Path, default=OVERLAY / "etc/avb/control-relay.nft")
    ap.add_argument("--bpf", type=Path, default=OVERLAY / "etc/avb/control-relay.bpf")
    args = ap.parse_args()
    fixture, endpoints, paths, qdisc_before, env = setup_namespace(args)
    failures = []
    start = time.monotonic()
    replay_fixture(args, fixture, endpoints, paths, failures)
    if not args.baseline:
        frame = check_local_delivery(fixture, endpoints, failures)
        check_local_ip_once(endpoints, failures)
        check_board_addressed(endpoints, failures)
        check_flood_limits(endpoints, frame, failures)
        check_avdecc_budget(endpoints, failures)
        check_relay_priority(fixture, endpoints, failures)
        check_queue_preservation(args, fixture, endpoints, qdisc_before, failures)
        check_usb_return(args, fixture, failures)
        check_cleanup(args, env, failures)
    result = dict(cases=len(fixture) * len(paths), failures=failures, seconds=time.monotonic() - start)
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({**result, "failures": failures[:20]}, indent=2))
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
