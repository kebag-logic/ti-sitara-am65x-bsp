#!/usr/bin/env python3
# usage: bridge_msrp.py --log bridged.log
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""msrp-bridged between an end station (es0, on its internal port) and two neighbours (n1 and n2, on its
external ports, which a Linux bridge joins): tests/run-netns-bridge.sh. Each participant sends its
declarations again every 0.3 s. The checks, in order:

the bridge declares its SR class A Domain on es0
the bridge declares its SR class A Domain on n1
the bridge declares its SR class A Domain on n2
a neighbour's Domain is not propagated
at the SRP domain boundary es0 gets Talker Failed, code 8, the Bridge Identifier
at the SRP domain boundary n2 gets Talker Failed, code 8, the Bridge Identifier
in the domain es0 gets Talker Advertise, the port's latency added
in the domain n2 gets Talker Advertise, the port's latency added
no Talker is declared back on its own port
no MSRPDU of a neighbour is forwarded
another group address is forwarded between the external ports, not to the internal port
a Listener Ready is declared on the Talker's port only
its port's entry forwards
Ready and Asking Failed merge into Ready Failed
two Ready merge into Ready
the internal port's entry forwards
a registered Talker Failed reaches es0 with its FailureInformation
a registered Talker Failed reaches n2 with its FailureInformation
its Listeners are declared as Asking Failed
and its ports' entries filter
the Talker's Leave withdraws the Talker and Listener declarations
a Talker registered after its Listeners gets their Listener Ready
the end station's Talker is declared on n1
the end station's Talker is declared on n2
"""

import argparse
import os
import socket
import struct
import sys
import threading
import time
from collections.abc import Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import peer
import srp

BRIDGE_ID = bytes.fromhex("8000020000000010")
# the bridge port facing each peer
BRIDGE_MAC = {"es0": "020000000100", "n1": "020000000101", "n2": "020000000102"}
PEER_MAC = {"es0": "020000000200", "n1": "020000000201", "n2": "020000000202"}
LATENCY = {"es0": 30000, "n1": 100000, "n2": 250000}
PORT_NAME = {"es0": "int0", "n1": "ext1", "n2": "ext2"}
STREAM, STREAM_DA = 0x0200000000AA0001, 0x91E0F000FE01
STREAM3, STREAM3_DA = 0x0200000000AA0003, 0x91E0F000FE03
UPSTREAM_FAILURE = bytes.fromhex("8000020000000077") + b"\x01"
ASKING_FAILED, READY, READY_FAILED = 1, 2, 3
# Domain FirstValue: class_id, priority, vid
CLASS_A, CLASS_B = bytes([6, 3, 0, 2]), bytes([5, 2, 0, 2])
OTHER = 0x88B5  # a local experimental EtherType


class Peer:
    """One peer on one interface: it declares, withdraws and watches the daemon's MSRP frames."""

    def __init__(self, ifname: str) -> None:
        self.ifname = ifname
        self.mrp = srp.Mrp(ifname, bytes.fromhex(BRIDGE_MAC[ifname]))
        self.declarations: dict[str, bytes] = {}
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            with self.lock:
                if self.declarations:
                    self.mrp.send(srp.MSRP, srp.msrpdu(*self.declarations.values()))
            time.sleep(0.3)

    def declare(self, key: str, attr: int, length: int, first: bytes,
                decl: int | None = None) -> None:
        msg = srp.msrp_message(attr, length,
                               srp.vector(first, [srp.JOIN_IN], None if decl is None else [decl]))
        with self.lock:
            self.declarations[key] = msg
            self.mrp.send(srp.MSRP, srp.msrpdu(msg))

    def withdraw(self, key: str, attr: int, length: int, first: bytes,
                 decl: int | None = None) -> None:
        msg = srp.msrp_message(attr, length,
                               srp.vector(first, [srp.LV], None if decl is None else [decl]))
        with self.lock:
            self.declarations.pop(key, None)
            self.mrp.send(srp.MSRP, srp.msrpdu(msg))

    def saw(self, pred: Callable[[dict], bool], since: float, timeout: float = 3.0) -> dict | None:
        return self.mrp.wait(srp.MSRP, pred, timeout, since)

    def never(self, pred: Callable[[dict], bool], since: float, window: float = 1.5) -> bool:
        time.sleep(window)
        return not any(pred(v) for v in self.mrp.values(srp.MSRP, since))


class Sniffer:
    """One raw socket per interface: it stores every arriving frame and can send one."""

    def __init__(self, ifname: str) -> None:
        self.ifname = ifname
        self.sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(peer.ETH_P_ALL))
        self.sock.bind((ifname, peer.ETH_P_ALL))
        self.seen: list[tuple[float, bytes]] = []
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        self.sock.settimeout(0.1)
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except (socket.timeout, OSError):
                continue
            if addr[2] == socket.PACKET_OUTGOING:
                continue
            with self.lock:
                self.seen.append((time.monotonic(), data))

    def frames(self, since: float) -> list[bytes]:
        with self.lock:
            return [f for t, f in self.seen if t >= since]

    def send(self, frame: bytes) -> None:
        self.sock.send(frame)


def talker(attr: int, stream: int) -> Callable[[dict], bool]:
    def pred(v: dict) -> bool:
        return v["attr"] == attr and v.get("stream_id") == stream and srp.declared(v)
    return pred


def listener(stream: int, decl: int) -> Callable[[dict], bool]:
    def pred(v: dict) -> bool:
        return (v["attr"] == srp.LISTENER and v.get("stream_id") == stream
                and srp.declared(v) and v["decl"] == decl)
    return pred


def any_listener(stream: int) -> Callable[[dict], bool]:
    def pred(v: dict) -> bool:
        return v["attr"] == srp.LISTENER and v.get("stream_id") == stream
    return pred


def left(attr: int, stream: int) -> Callable[[dict], bool]:
    def pred(v: dict) -> bool:
        return v["attr"] == attr and v.get("stream_id") == stream and v["event"] == srp.LV
    return pred


def domain(class_id: int) -> Callable[[dict], bool]:
    def pred(v: dict) -> bool:
        return v["attr"] == srp.DOMAIN and v.get("class_id") == class_id and srp.declared(v)
    return pred


def is_other(frame: bytes, payload: bytes) -> bool:
    return struct.unpack_from(">H", frame, 12)[0] == OTHER and frame[14:].startswith(payload)


def entry(name: str, state: str) -> str:
    """The daemon's line for STREAM's entry on the port facing a participant."""
    return f"entry port={PORT_NAME[name]} stream={STREAM:016x} da=91:e0:f0:00:fe:01 vid=2 {state}"


def log_lines(path: str) -> list[str]:
    try:
        with open(path) as fh:
            return fh.read().splitlines()
    except OSError:
        return []


def log_has(path: str, line: str, mark: int, timeout: float = 3.0) -> bool:
    """The daemon printed `line` after the first `mark` lines of its log."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if line in log_lines(path)[mark:]:
            return True
        time.sleep(0.1)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="Test the MSRP bridge daemon msrp-bridged.")
    ap.add_argument("--log", required=True, help="the daemon's stdout log")
    args = ap.parse_args()
    g = peer.Grader()
    names = ("es0", "n1", "n2")
    peers = {name: Peer(name) for name in names}
    sniffers = {name: Sniffer(name) for name in names}

    # 1. the bridge declares its SR class A Domain on every port
    for name in names:
        v = peers[name].saw(domain(6), 0.0)
        g.check(f"the bridge declares its SR class A Domain on {name}",
                v is not None and v["priority"] == 3 and v["vid"] == 2,
                "missing" if v is None else f"priority={v['priority']} vid={v['vid']}")

    # 2. a neighbour's Domain is not propagated
    t0 = time.monotonic()
    peers["n1"].declare("domain-b", srp.DOMAIN, 4, CLASS_B)
    ok = peers["es0"].never(domain(5), t0) and peers["n2"].never(domain(5), t0)
    g.check("a neighbour's Domain is not propagated", ok, "SR class B of n1, looked for on es0 and n2")

    # 3. at the SRP domain boundary: Talker Failed, code 8, the Bridge Identifier
    t0 = time.monotonic()
    peers["n1"].declare("talker", srp.TALKER_ADVERTISE, 25,
                        srp.talker_value(srp.TALKER_ADVERTISE, STREAM, STREAM_DA, 1000))
    for name in ("es0", "n2"):
        v = peers[name].saw(talker(srp.TALKER_FAILED, STREAM), t0)
        ok = (v is not None and v["failure"] == BRIDGE_ID + b"\x08"
              and v["latency"] == 1000 + LATENCY[name])
        g.check(f"at the SRP domain boundary {name} gets Talker Failed, code 8, the Bridge Identifier",
                ok, "missing" if v is None
                else f"failure={v['failure'].hex()} latency={v['latency']}")

    # 4. in the domain: Talker Advertise with the port's latency added
    t0 = time.monotonic()
    for name in names:
        peers[name].declare("domain-a", srp.DOMAIN, 4, CLASS_A)
    for name in ("es0", "n2"):
        v = peers[name].saw(talker(srp.TALKER_ADVERTISE, STREAM), t0)
        ok = (v is not None and v["da"] == STREAM_DA and v["vid"] == 2
              and v["max_frame"] == 217 and v["interval"] == 1 and v["prio_rank"] == 0x70
              and v["latency"] == 1000 + LATENCY[name])
        g.check(f"in the domain {name} gets Talker Advertise, the port's latency added",
                ok, "missing" if v is None else
                f"da={v['da']:012x} vid={v['vid']} max_frame={v['max_frame']} "
                f"interval={v['interval']} prio_rank={v['prio_rank']:#x} latency={v['latency']}")
    back = [v for v in peers["n1"].mrp.values(srp.MSRP, 0.0)
            if v["attr"] in (srp.TALKER_ADVERTISE, srp.TALKER_FAILED)]
    g.check("no Talker is declared back on its own port", not back, f"{len(back)} Talker values seen by n1")

    # 5. forwarding
    t0 = time.monotonic()
    src = bytes.fromhex(PEER_MAC["n1"])
    leak = [name for name in ("es0", "n2") for f in sniffers[name].frames(0.0)
            if struct.unpack_from(">H", f, 12)[0] == srp.MSRP and f[6:12] == src]
    g.check("no MSRPDU of a neighbour is forwarded", not leak, f"{len(leak)} MSRPDUs of n1 seen on es0 and n2")
    frame = (bytes.fromhex("91e0f000fe01") + src + struct.pack(">H", OTHER)
             + b"embedded-bridge" + bytes(46))
    sniffers["n1"].send(frame)
    end = time.monotonic() + 2.0
    got: list[bytes] = []
    while time.monotonic() < end and not got:
        got = [f for f in sniffers["n2"].frames(t0) if is_other(f, b"embedded-bridge")]
        if not got:
            time.sleep(0.05)
    leak2 = [f for f in sniffers["es0"].frames(t0) if is_other(f, b"embedded-bridge")]
    g.check("another group address is forwarded between the external ports, not to the internal port",
            bool(got) and not leak2, f"EtherType {OTHER:#06x} from n1: n2 saw {len(got)}, es0 saw {len(leak2)}")

    # 6. a Listener Ready is declared on the Talker's port only
    t0 = time.monotonic()
    mark = len(log_lines(args.log))
    peers["n2"].declare("listener", srp.LISTENER, 8, struct.pack(">Q", STREAM), READY)
    on_n1 = peers["n1"].saw(listener(STREAM, READY), t0) is not None
    off_es0 = peers["es0"].never(any_listener(STREAM), t0)
    off_n2 = peers["n2"].never(any_listener(STREAM), t0, window=0.0)
    g.check("a Listener Ready is declared on the Talker's port only", on_n1 and off_es0 and off_n2,
            f"n1 {'saw' if on_n1 else 'missed'} it, es0 saw {'none' if off_es0 else 'one'}, "
            f"n2 saw {'none' if off_n2 else 'one'}")
    g.check("its port's entry forwards", log_has(args.log, entry("n2", "forwarding"), mark), entry("n2", "forwarding"))

    # 7. Ready and Asking Failed merge into Ready Failed
    t0 = time.monotonic()
    peers["es0"].declare("listener", srp.LISTENER, 8, struct.pack(">Q", STREAM), ASKING_FAILED)
    ok = peers["n1"].saw(listener(STREAM, READY_FAILED), t0) is not None
    g.check("Ready and Asking Failed merge into Ready Failed", ok, "Ready from n2, Asking Failed from es0, seen by n1")

    # 8. two Ready merge into Ready
    t0 = time.monotonic()
    mark = len(log_lines(args.log))
    peers["es0"].declare("listener", srp.LISTENER, 8, struct.pack(">Q", STREAM), READY)
    ok = peers["n1"].saw(listener(STREAM, READY), t0) is not None
    g.check("two Ready merge into Ready", ok, "Ready from n2 and from es0, seen by n1")
    g.check("the internal port's entry forwards", log_has(args.log, entry("es0", "forwarding"), mark),
            entry("es0", "forwarding"))

    # 9. a registered Talker Failed reaches the others with its FailureInformation
    t0 = time.monotonic()
    mark = len(log_lines(args.log))
    failed_first = srp.talker_value(srp.TALKER_FAILED, STREAM, STREAM_DA, 1000,
                                    failure=UPSTREAM_FAILURE)
    peers["n1"].withdraw("talker", srp.TALKER_ADVERTISE, 25,
                         srp.talker_value(srp.TALKER_ADVERTISE, STREAM, STREAM_DA, 1000))
    peers["n1"].declare("talker", srp.TALKER_FAILED, 34, failed_first)
    for name in ("es0", "n2"):
        v = peers[name].saw(talker(srp.TALKER_FAILED, STREAM), t0)
        ok = (v is not None and v["failure"] == UPSTREAM_FAILURE
              and v["latency"] == 1000 + LATENCY[name])
        g.check(f"a registered Talker Failed reaches {name} with its FailureInformation", ok,
                "missing" if v is None
                else f"failure={v['failure'].hex()} latency={v['latency']}")
    ok = peers["n1"].saw(listener(STREAM, ASKING_FAILED), t0) is not None
    g.check("its Listeners are declared as Asking Failed", ok, "two Ready, seen by n1")
    g.check("and its ports' entries filter", log_has(args.log, entry("n2", "filtering"), mark) and
            log_has(args.log, entry("es0", "filtering"), mark), entry("n2", "filtering"))

    # 10. the Talker's Leave withdraws the Talker and Listener declarations
    t0 = time.monotonic()
    peers["n1"].withdraw("talker", srp.TALKER_FAILED, 34, failed_first)
    gone = {name: peers[name].saw(left(srp.TALKER_FAILED, STREAM), t0, timeout=4.0) is not None
            for name in ("es0", "n2")}
    gone["n1"] = peers["n1"].saw(left(srp.LISTENER, STREAM), t0, timeout=4.0) is not None
    g.check("the Talker's Leave withdraws the Talker and Listener declarations", all(gone.values()),
            "Leave for the Talker on " + ", ".join(n for n in ("es0", "n2") if gone[n])
            + ("; for the Listener on n1" if gone["n1"] else "; none for the Listener on n1"))

    # 11. a Talker registered after its Listeners gets their Listener Ready
    t0 = time.monotonic()
    peers["n1"].declare("talker", srp.TALKER_ADVERTISE, 25,
                        srp.talker_value(srp.TALKER_ADVERTISE, STREAM, STREAM_DA, 1000))
    ok = peers["n1"].saw(listener(STREAM, READY), t0) is not None
    g.check("a Talker registered after its Listeners gets their Listener Ready", ok,
            "Listeners of es0 and n2 registered first, seen by n1")

    # 12. the end station's Talker is declared on the external ports
    t0 = time.monotonic()
    peers["es0"].declare("talker3", srp.TALKER_ADVERTISE, 25,
                         srp.talker_value(srp.TALKER_ADVERTISE, STREAM3, STREAM3_DA, 0))
    for name in ("n1", "n2"):
        v = peers[name].saw(talker(srp.TALKER_ADVERTISE, STREAM3), t0)
        ok = v is not None and v["latency"] == LATENCY[name]
        g.check(f"the end station's Talker is declared on {name}", ok,
                "missing" if v is None else f"latency={v['latency']}")

    print(f"bridge-msrp: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
