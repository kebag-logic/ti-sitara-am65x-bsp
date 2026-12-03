#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""acmp-stall.py - a controller's ACMP commands to a listener whose medium is
stalled (tests/run-netns-acmp-stall.sh), each response timed, and what the
listener holds read back.

  acmp-stall.py latency IFACE LISTENER_EID TALKER1 TALKER2 ROUNDS LIMIT_MS
      ROUNDS rounds of: BIND_RX sink 0 to TALKER1, GET_RX_STATE sink 0, BIND_RX
      sink 0 to TALKER2 (a rebind), UNBIND_RX sink 0, BIND_RX sinks 1 to 4 sent
      back to back, UNBIND_RX sinks 1 to 4 back to back, GET_TX_STATE source 0;
      then BIND_RX sink 0 to TALKER2/1 and sink 3 to TALKER1/2, the state left.
      Each latency runs from the command's send to the response's arrival, as
      the kernel stamped it (SO_TIMESTAMPNS). Exit 0 when every command had
      its response, every BIND_RX and UNBIND_RX SUCCESS, all within LIMIT_MS.
      The commands keep to the entity's ACMP ingress budget, a burst of
      MBX_CH_ACMP_RATE_BURST (16) then one per MBX_CH_ACMP_RATE_REFILL_MS
      (5 ms), past which the fabric drops a command by design (milan-fpga
      #917): each batch is followed by a pause of 6 ms a command.
  acmp-stall.py answer IFACE LISTENER_EID bind|unbind SINK TALKER UID SEQ PID KILL_AFTER_MS
      One command; on its response, KILL_AFTER_MS later, SIGKILL to PID.
      Prints "answer: <status> after <us> us, killed <us> us after it".
  acmp-stall.py rx-state IFACE LISTENER_EID SINK...
      GET_RX_STATE of each sink: "sink N bound TALKER/UID" or "sink N unbound".
  acmp-stall.py log-check FILE MODEL_ID SINKS
      The binding log (src/binding_log.h) slot by slot: each is zero, never
      written, or a whole record of its sink under MODEL_ID with a good CRC.

Talker and entity IDs in hex. Needs CAP_NET_RAW (unshare -rn gives it).
"""

from __future__ import annotations

import os
import signal
import socket
import struct
import sys
import time
import zlib

ADP_ACMP_MC = bytes.fromhex("91e0f0010000")
CONTROLLER = 0x0200C0FFEE0000B1
SO_TIMESTAMPNS = 35
PROBE_TX, TX_STATE, BIND_RX, UNBIND_RX, RX_STATE = 0, 4, 6, 8, 10
NAMES = {PROBE_TX: "PROBE_TX", TX_STATE: "GET_TX_STATE", BIND_RX: "BIND_RX", UNBIND_RX: "UNBIND_RX",
         RX_STATE: "GET_RX_STATE"}
# Milan v1.2 Table 5.33: GET_RX_STATE_RESPONSE's flags; a bound sink names its talker
LOG_SLOT, LOG_MAGIC, LOG_PAYLOAD = 64, 0x31474C42, 20
# the ACMP ingress refill (MBX_CH_ACMP_RATE_REFILL_MS, 5 ms) and a millisecond to spare, a command
PACE_S = 0.006


class Controller:
    def __init__(self, ifname: str) -> None:
        self.s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
        self.s.bind((ifname, 3))
        self.s.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
        self.s.settimeout(0.005)
        self.mac = self.s.getsockname()[4]
        self.seq = (os.getpid() * 97) & 0xFFFF

    def send(self, msg: int, talker: int, tuid: int, listener: int, luid: int) -> tuple[int, int]:
        """Send one command; its sequence_id and its send time (CLOCK_REALTIME ns)."""
        self.seq = (self.seq + 1) & 0xFFFF
        pdu = (struct.pack(">BBHQQQQHH", 0xFC, msg, 44, 0, CONTROLLER, talker, listener, tuid, luid)
               + b"\0" * 6 + struct.pack(">HHHHH", 0, self.seq, 0, 0, 0))
        frame = ADP_ACMP_MC + self.mac + struct.pack(">H", 0x22F0) + pdu
        t = time.time_ns()
        self.s.send(frame + b"\0" * max(0, 60 - len(frame)))
        return self.seq, t

    def collect(self, want: dict[int, int], seconds: float) -> dict[int, tuple[int, bytes]]:
        """Responses to the commands `want` names (sequence_id: message_type), each with its arrival time."""
        got: dict[int, tuple[int, bytes]] = {}
        end = time.monotonic() + seconds
        while len(got) < len(want) and time.monotonic() < end:
            try:
                d, anc, _flags, _addr = self.s.recvmsg(2048, 64)
            except socket.timeout:
                continue
            if len(d) < 70 or d[12:14] != b"\x22\xf0" or d[14] != 0xFC:
                continue
            seq = struct.unpack(">H", d[62:64])[0]
            if seq not in want or (d[15] & 0x0F) != want[seq] + 1 or seq in got:
                continue
            stamp = time.time_ns()
            for level, kind, data in anc:
                if level == socket.SOL_SOCKET and kind == SO_TIMESTAMPNS:
                    sec, ns = struct.unpack("qq", data[:16])
                    stamp = sec * 1_000_000_000 + ns
            got[seq] = (stamp, d)
        return got


def status_of(d: bytes) -> int:
    return d[16] >> 3


def binding_of(d: bytes) -> tuple[int, int, int]:
    """A GET_RX_STATE response's talker_entity_id, talker_unique_id and connection_count."""
    _stream, _controller, talker, _listener, tuid, _luid = struct.unpack(">QQQQHH", d[18:54])
    count = struct.unpack(">H", d[60:62])[0]
    return talker, tuid, count


def latency(a: list[str]) -> int:
    ifname, listener, t1, t2 = a[0], int(a[1], 16), int(a[2], 16), int(a[3], 16)
    rounds, limit_ms = int(a[4]), float(a[5])
    c = Controller(ifname)
    results: list[tuple[str, int | None, int | None]] = []

    def batch(cmds: list[tuple[int, int, int, int]]) -> None:
        sent = {}
        for msg, sink, talker, tuid in cmds:
            seq, t = c.send(msg, talker if msg in (BIND_RX, TX_STATE, PROBE_TX) else 0, tuid,
                            listener if msg not in (TX_STATE, PROBE_TX) else 0, sink)
            sent[seq] = (msg, sink, t)
        got = c.collect({seq: m for seq, (m, _s, _t) in sent.items()}, 3.0)
        time.sleep(PACE_S * len(cmds))
        for seq, (msg, sink, t) in sent.items():
            name = f"{NAMES[msg]} {'source' if msg == TX_STATE else 'sink'} {sink}"
            if seq in got:
                results.append((name, (got[seq][0] - t) // 1000, status_of(got[seq][1])))
            else:
                results.append((name, None, None))

    for _ in range(rounds):
        batch([(BIND_RX, 0, t1, 0)])
        batch([(RX_STATE, 0, 0, 0)])
        batch([(BIND_RX, 0, t2, 1)])
        batch([(UNBIND_RX, 0, 0, 0)])
        batch([(BIND_RX, k, t1, k - 1) for k in range(1, 5)])
        batch([(UNBIND_RX, k, 0, 0) for k in range(1, 5)])
        batch([(TX_STATE, 0, listener, 0)])
    batch([(BIND_RX, 0, t2, 1)])
    batch([(BIND_RX, 3, t1, 2)])

    late = [r for r in results if r[1] is None or r[1] > limit_ms * 1000]
    refused = [r for r in results if r[0].startswith(("BIND_RX", "UNBIND_RX")) and r[2] not in (0, None)]
    timed = sorted(r[1] for r in results if r[1] is not None)
    print(f"latency: {len(results)} commands, {len(timed)} answered; median {timed[len(timed) // 2] if timed else '-'} us,"
          f" worst {timed[-1] if timed else '-'} us; limit {limit_ms:g} ms")
    for name, us, st in results:
        if (name, us, st) in late or (name, us, st) in refused:
            print(f"  {name}: {'no response in 3 s' if us is None else f'{us} us, status {st}'}")
    return 0 if not late and not refused else 1


def answer(a: list[str]) -> int:
    ifname, listener, kind, sink = a[0], int(a[1], 16), a[2], int(a[3])
    talker, tuid, seq, pid, after_ms = int(a[4], 16), int(a[5]), int(a[6], 0), int(a[7]), float(a[8])
    c = Controller(ifname)
    c.seq = (seq - 1) & 0xFFFF
    msg = BIND_RX if kind == "bind" else UNBIND_RX
    seq, t = c.send(msg, talker if kind == "bind" else 0, tuid if kind == "bind" else 0, listener, sink)
    got = c.collect({seq: msg}, 3.0)
    if seq not in got:
        os.kill(pid, signal.SIGKILL)
        print(f"answer: no {kind} response in 3 s")
        return 1
    arrived = got[seq][0]
    # the kill at its offset from the response's arrival, the kernel's stamp
    while time.time_ns() < arrived + int(after_ms * 1e6):
        time.sleep(min(0.0005, max(0.0, (arrived + int(after_ms * 1e6) - time.time_ns()) / 1e9)))
    os.kill(pid, signal.SIGKILL)
    killed = time.time_ns()
    print(f"answer: {kind} status {status_of(got[seq][1])} after {(arrived - t) // 1000} us,"
          f" killed {(killed - arrived) // 1000} us after it")
    return 0 if status_of(got[seq][1]) == 0 else 1


def rx_state(a: list[str]) -> int:
    ifname, listener = a[0], int(a[1], 16)
    c = Controller(ifname)
    ok = True
    for sink in (int(x) for x in a[2:]):
        seq, _t = c.send(RX_STATE, 0, 0, listener, sink)
        got = c.collect({seq: RX_STATE}, 1.0)
        if seq not in got or status_of(got[seq][1]) != 0:
            print(f"sink {sink} none")
            ok = False
            continue
        talker, tuid, _count = binding_of(got[seq][1])
        print(f"sink {sink} bound {talker:016x}/{tuid}" if talker != 0 else f"sink {sink} unbound")
    return 0 if ok else 1


def log_check(a: list[str]) -> int:
    path, model, sinks = a[0], int(a[1], 16), int(a[2])
    data = open(path, "rb").read()
    bad = []
    if len(data) != sinks * 2 * LOG_SLOT:
        bad.append(f"size {len(data)}, not {sinks * 2 * LOG_SLOT}")
    records = 0
    for k in range(min(len(data) // LOG_SLOT, sinks * 2)):
        slot = data[k * LOG_SLOT:(k + 1) * LOG_SLOT]
        if slot == bytes(LOG_SLOT):
            continue
        magic, _seq, mid, sink, plen = struct.unpack("<IIQHH", slot[:20])
        crc = struct.unpack("<I", slot[20 + LOG_PAYLOAD:24 + LOG_PAYLOAD])[0]
        whole = (magic == LOG_MAGIC and mid == model and sink == k // 2 and plen == LOG_PAYLOAD
                 and crc == zlib.crc32(slot[:20 + LOG_PAYLOAD]) and slot[24 + LOG_PAYLOAD:] == bytes(LOG_SLOT - 44))
        if not whole:
            bad.append(f"slot {k} (sink {k // 2}) torn or foreign")
        records += 1
    print(f"log-check: {records} records, {'every one whole' if not bad else '; '.join(bad)}")
    return 0 if not bad else 1


def main() -> int:
    modes = {"latency": latency, "answer": answer, "rx-state": rx_state, "log-check": log_check}
    if len(sys.argv) < 3 or sys.argv[1] not in modes:
        print(__doc__)
        return 2
    return modes[sys.argv[1]](sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
