#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""xdp_hooks.py - where each frame class goes with the AF_XDP steering program attached.

run-netns-xdp.sh makes a veth pair with eight queues each way. The DUT side
carries the steering program and its AF_XDP socket (test_xdp_steer hold, the
real xsk_rx_open). The peer side sends each class onto a chosen receive queue:
a tc filter on its egress sets the queue mapping by source MAC. Each class is
counted at three places on the DUT:

  ctrld      an AF_PACKET socket with milan-ctrld's own prefilter (softfab.c),
             which runs before tc ingress
  relay      the control relay's committed prefilter at tc ingress
             (etc/avb/control-relay.bpf), which admits what the relay mirrors
  xsk        the AF_XDP socket on the AVB queue

ADP, AECP and ACMP must reach ctrld and the relay on every queue, and never
the socket. AAF and CRF must reach the same socket on the AVB queue only,
and the stack on other queues.

Usage (as root in the namespace): xdp_hooks.py --helper test_xdp_steer
       --relay-bpf control-relay.bpf --dut xs0 --peer xs1 [--queue 2]
"""

from __future__ import annotations

import argparse
import ctypes
import json
import socket
import struct
import subprocess
import time

ETH_P_ALL = 3
SO_ATTACH_FILTER = 26
SO_RCVBUFFORCE = 33
QUEUES = tuple(range(8))
ADP_ACMP = bytes.fromhex("91e0f0010000")
STREAM = bytes.fromhex("91e0f0009c09")

# milan-ctrld's receive prefilter, instruction for instruction (src/softfab.c
# prefilter): AVTP control subtypes 0xF0 and up, MSRP and MVRP.
CTRLD_FILTER = [(0x28, 0, 0, 12), (0x15, 2, 0, 0x22F0), (0x15, 3, 0, 0x22EA), (0x15, 2, 3, 0x88F5),
                (0x30, 0, 0, 14), (0x35, 0, 1, 0xF0), (0x06, 0, 0, 0xFFFF), (0x06, 0, 0, 0)]


class Gate:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, what: str, ok: bool, detail: str = "") -> None:
        print(f"[{'PASS' if ok else 'FAIL'}] {what}{': ' + detail if detail else ''}")
        self.failed += not ok


def frame(src: int, dst: bytes, subtype: int, pcp: int | None) -> bytes:
    """An AVTP frame whose second AVTP byte marks it as sent tagged: the
    kernel moves a tag out of the data before the taps see it."""
    tag = b"" if pcp is None else struct.pack("!HH", 0x8100, pcp << 13 | 2)
    payload = bytes([subtype, pcp is not None]) + bytes(62)
    return dst + bytes.fromhex(f"0200000000{src:02x}") + tag + b"\x22\xf0" + payload


def classes(dut_mac: bytes) -> dict[str, tuple[bytes, int, int | None]]:
    return {"ADP": (ADP_ACMP, 0xFA, None), "AECP": (dut_mac, 0xFB, None), "ACMP": (ADP_ACMP, 0xFC, None),
            "AAF tagged PCP 3": (STREAM, 0x02, 3), "AAF untagged": (STREAM, 0x02, None),
            "CRF tagged PCP 3": (STREAM, 0x04, 3)}


def classify(f: bytes) -> tuple[int, int, bool] | None:
    """(source's last byte, subtype, sent tagged) of an AVTP frame, else None."""
    o = 16 if f[12:14] == b"\x81\x00" else 12
    if len(f) < o + 4 or f[o:o + 2] != b"\x22\xf0":
        return None
    return f[11], f[o + 2], f[o + 3] == 1


def tap(ifname: str, program: list[tuple[int, int, int, int]] | None) -> socket.socket:
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ALL))
    if program is not None:
        insns = b"".join(struct.pack("HBBI", *i) for i in program)
        buf = ctypes.create_string_buffer(insns, len(insns))
        s.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER, struct.pack("HL", len(program), ctypes.addressof(buf)))
    s.setsockopt(socket.SOL_SOCKET, SO_RCVBUFFORCE, 16 << 20)
    s.bind((ifname, 0))
    s.setblocking(False)
    return s


def drain(s: socket.socket) -> dict[tuple[int, int, bool], int]:
    seen: dict[tuple[int, int, bool], int] = {}
    while True:
        try:
            f, addr = s.recvfrom(4096)
        except BlockingIOError:
            return seen
        if addr[2] == socket.PACKET_OUTGOING:
            continue
        k = classify(f)
        if k is not None:
            seen[k] = seen.get(k, 0) + 1


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def relay_admitted(ifname: str) -> int:
    for f in json.loads(sh("tc", "-s", "-j", "filter", "show", "dev", ifname, "ingress")):
        for a in f.get("options", {}).get("actions", []):
            return int(a["stats"]["packets"])
    return -1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--helper", required=True)
    ap.add_argument("--relay-bpf", required=True)
    ap.add_argument("--dut", required=True)
    ap.add_argument("--peer", required=True)
    ap.add_argument("--queue", type=int, default=2)
    ap.add_argument("--frames", type=int, default=20)
    a = ap.parse_args()
    g = Gate()

    sh(a.helper, "tso-off", a.peer)
    sh("tc", "qdisc", "add", "dev", a.peer, "clsact")
    for q in QUEUES:
        sh("tc", "filter", "add", "dev", a.peer, "egress", "pref", str(10 + q), "protocol", "all", "flower",
           "src_mac", f"02:00:00:00:00:{0x10 + q:02x}", "action", "skbedit", "queue_mapping", str(q))
    sh("tc", "qdisc", "add", "dev", a.dut, "clsact")
    with open(a.relay_bpf, encoding="ascii") as f:
        sh("tc", "filter", "add", "dev", a.dut, "ingress", "pref", "49152", "protocol", "all", "bpf", "bytecode",
           f.read().strip(), "action", "gact", "pass")
    dut_mac = bytes.fromhex(json.loads(sh("ip", "-j", "link", "show", a.dut))[0]["address"].replace(":", ""))

    ctrld, stack = tap(a.dut, CTRLD_FILTER), tap(a.dut, None)
    hold = subprocess.Popen([a.helper, "hold", a.dut, str(a.queue), "4000"], stdout=subprocess.PIPE, text=True)
    ready = hold.stdout.readline().split()
    g.check("the AF_XDP socket opens on the AVB queue, the program attached", ready[:1] == ["ready"],
            " ".join(ready))
    tx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    tx.bind((a.peer, 0))
    cls = classes(dut_mac)
    for _ in range(a.frames):
        for q in QUEUES:
            for dst, subtype, pcp in cls.values():
                tx.send(frame(0x10 + q, dst, subtype, pcp))
        time.sleep(0.005)               # within the socket ring and the taps' buffers
    out = hold.communicate(timeout=30)[0]
    time.sleep(0.2)
    xsk: dict[tuple[int, int, bool], int] = {}
    for line in out.splitlines():
        if line.startswith("xsk "):
            f = dict(kv.split("=") for kv in line.split()[1:])
            xsk[(int(f["src"]), int(f["subtype"]), f["tagged"] == "1")] = int(f["frames"])
    seen_ctrld, seen_stack = drain(ctrld), drain(stack)

    n = a.frames
    for name, (_, subtype, pcp) in cls.items():
        tagged = pcp is not None
        for q in QUEUES:
            key = (0x10 + q, subtype, tagged)
            on_avb = q == a.queue
            if subtype >= 0xF0:
                g.check(f"{name} on queue {q}: milan-ctrld's socket receives every frame, the AF_XDP socket none",
                        seen_ctrld.get(key, 0) == n and xsk.get(key, 0) == 0,
                        f"ctrld {seen_ctrld.get(key, 0)}/{n}, xsk {xsk.get(key, 0)}")
            elif subtype < 0x80:
                want_xsk = n if on_avb else 0
                g.check(f"{name} on queue {q}: {'the AF_XDP socket' if on_avb else 'the stack'} receives every "
                        f"frame", xsk.get(key, 0) == want_xsk and seen_stack.get(key, 0) == n - want_xsk,
                        f"xsk {xsk.get(key, 0)}, stack {seen_stack.get(key, 0)} of {n}")
            else:
                g.check(f"{name} on queue {q}: the stack receives every frame (its packet socket), the AF_XDP "
                        f"socket none", seen_stack.get(key, 0) == n and xsk.get(key, 0) == 0,
                        f"stack {seen_stack.get(key, 0)}/{n}, xsk {xsk.get(key, 0)}")
    control = 3 * len(QUEUES) * n
    admitted = relay_admitted(a.dut)
    g.check("the control relay's prefilter admits every ADP, AECP and ACMP frame, on every queue, and nothing else",
            admitted == control, f"{admitted} admitted, {control} sent")
    print(f"xdp_hooks: {'PASS' if g.failed == 0 else 'FAIL'} ({g.failed} failed)")
    return 0 if g.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
