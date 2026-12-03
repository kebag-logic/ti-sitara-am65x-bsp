#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""aecp-storm.py - a controller-like AECP enumeration load on one entity, measured (IEEE 1722.1-2021 9.2.1).

Like a pipelined controller: up to WINDOW commands in flight per controller, one sent per SEND_MS,
a response due within 250 ms (Table 9.1's AEM command timeout), one retry, then the command is missing.
Each enumeration: READ_DESCRIPTOR of ENTITY and CONFIGURATION 0, then of every descriptor the
configuration counts, then the dynamic GETs the controller asks after (GET_STREAM_INFO, GET_COUNTERS, GET_AVB_INFO,
GET_AS_PATH, GET_CLOCK_SOURCE, GET_AUDIO_MAP), and REGISTER_UNSOLICITED_NOTIFICATION.

usage: sudo python3 -I aecp-storm.py IFACE EID MAC [--window 10] [--send-ms 1] [--rounds 1]
       [--controllers 1] [--dynamic-info] [--json OUT]
Prints a summary; --json writes every command's record (first send, answer, retries, status, latency).
"""
import argparse
import json
import socket
import struct
import sys
import time

AVTP = 0x22F0
TIMEOUT_NS = 250_000_000
READ_DESCRIPTOR, GET_STREAM_INFO, GET_CLOCK_SOURCE, GET_AVB_INFO, GET_AS_PATH, GET_COUNTERS = 0x04, 0x0F, 0x17, 0x27, 0x28, 0x29
GET_AUDIO_MAP, REGISTER_UNSOL, GET_DYNAMIC_INFO = 0x2B, 0x24, 0x4B
D_ENTITY, D_CONFIGURATION, D_STREAM_INPUT, D_STREAM_OUTPUT, D_AVB_INTERFACE, D_CLOCK_DOMAIN = 0, 1, 5, 6, 9, 0x24
D_STREAM_PORT_INPUT = 0x0E


class Storm:
    def __init__(self, ifname, eid, mac, window, send_ms, controllers):
        self.s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(AVTP))
        self.s.bind((ifname, AVTP))
        self.s.setblocking(False)
        self.me = self.s.getsockname()[4]
        self.eid, self.mac = eid, mac
        self.window, self.send_ns = window, int(send_ms * 1e6)
        self.ctls = [0x020053544F524D00 + k for k in range(controllers)]
        self.seq = {c: 0x1000 * (k + 1) for k, c in enumerate(self.ctls)}
        self.records = []

    def frame(self, ctl, seq, cmd, payload):
        body = struct.pack(">QQHH", self.eid, ctl, seq, cmd) + payload
        pdu = struct.pack(">BBH", 0xFB, 0x00, len(body) - 8) + body
        f = self.mac + self.me + struct.pack(">H", AVTP) + pdu
        return f + b"\0" * max(0, 60 - len(f))

    def drain(self, inflight, now):
        while True:
            try:
                f = self.s.recv(2048)
            except BlockingIOError:
                return
            t = time.monotonic_ns()
            p = 18 if f[12:14] == b"\x81\x00" else 14
            a = f[p:]
            if len(a) < 24 or a[0] != 0xFB or (a[1] & 0x0F) != 1:
                continue
            tgt, ctl, sq = struct.unpack_from(">QQH", a, 4)
            r = inflight.pop((ctl, sq), None)
            if r is None or tgt != self.eid:
                continue
            r["answered_ns"] = t
            r["status"] = a[2] >> 3
            r["latency_ms"] = (t - r["first_ns"]) / 1e6
            r["last_try_ms"] = (t - r["sent_ns"]) / 1e6
            r["payload"] = a[24:]

    def run(self, commands):
        """commands: list of (ctl, cmd, payload, name). Returns the records."""
        pending = list(commands)
        inflight = {}
        per_ctl = {c: 0 for c in self.ctls}
        next_send = time.monotonic_ns()
        out = []
        while pending or inflight:
            now = time.monotonic_ns()
            self.drain(inflight, now)
            now = time.monotonic_ns()
            # timeouts: one retry, then missing (la_avdecc)
            for key, r in list(inflight.items()):
                if now - r["sent_ns"] >= TIMEOUT_NS:
                    if r["retries"] == 0:
                        r["retries"] = 1
                        r["sent_ns"] = now
                        self.s.send(r["frame"])
                    else:
                        inflight.pop(key)
                        r["missing"] = True
            # free slots of each controller, at most one send per interval
            if pending and now >= next_send:
                for i, (ctl, cmd, payload, name) in enumerate(pending):
                    if per_ctl_inflight(inflight, ctl) < self.window:
                        self.seq[ctl] = (self.seq[ctl] + 1) & 0xFFFF
                        f = self.frame(ctl, self.seq[ctl], cmd, payload)
                        r = {"ctl": f"{ctl:016x}", "seq": self.seq[ctl], "cmd": cmd, "name": name, "frame": f,
                             "first_ns": now, "sent_ns": now, "retries": 0, "missing": False}
                        inflight[(ctl, self.seq[ctl])] = r
                        out.append(r)
                        self.s.send(f)
                        pending.pop(i)
                        next_send = now + self.send_ns
                        break
            time.sleep(0.0002)
        return out


def per_ctl_inflight(inflight, ctl):
    return sum(1 for (c, _s) in inflight if c == ctl)


def read_counts(st):
    """READ_DESCRIPTOR CONFIGURATION 0, W=1: the descriptor counts."""
    ctl = st.ctls[0]
    recs = st.run([(ctl, READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, D_CONFIGURATION, 0), "cfg")])
    r = recs[0]
    if r.get("status") != 0:
        sys.exit(f"no CONFIGURATION from the entity: {r}")
    c = r["payload"][4:]
    n, off = struct.unpack_from(">HH", c, 70)
    counts = {}
    for k in range(n):
        t, cnt = struct.unpack_from(">HH", c, off + 4 * k)
        counts[t] = cnt
    return counts


def enumeration(ctl, counts, dynamic_info, register=True):
    cmds = [(ctl, READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, D_ENTITY, 0), "read ENTITY"),
            (ctl, READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, D_CONFIGURATION, 0), "read CONFIGURATION")]
    for t in sorted(counts):
        for i in range(counts[t]):
            cmds.append((ctl, READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, t, i), f"read {t:#06x}/{i}"))
    if dynamic_info:
        cmds.append((ctl, GET_DYNAMIC_INFO, struct.pack(">HH", 0, 0), "GET_DYNAMIC_INFO"))
    for t, kind in ((D_STREAM_INPUT, "in"), (D_STREAM_OUTPUT, "out")):
        for i in range(counts.get(t, 0)):
            cmds.append((ctl, GET_STREAM_INFO, struct.pack(">HH", t, i), f"GET_STREAM_INFO {kind} {i}"))
            cmds.append((ctl, GET_COUNTERS, struct.pack(">HH", t, i), f"GET_COUNTERS {kind} {i}"))
    cmds += [(ctl, GET_COUNTERS, struct.pack(">HH", D_ENTITY, 0), "GET_COUNTERS entity"),
             (ctl, GET_COUNTERS, struct.pack(">HH", D_AVB_INTERFACE, 0), "GET_COUNTERS avb_if"),
             (ctl, GET_COUNTERS, struct.pack(">HH", D_CLOCK_DOMAIN, 0), "GET_COUNTERS clock"),
             (ctl, GET_AVB_INFO, struct.pack(">HH", D_AVB_INTERFACE, 0), "GET_AVB_INFO"),
             (ctl, GET_AS_PATH, struct.pack(">HH", 0, 0), "GET_AS_PATH"),
             (ctl, GET_CLOCK_SOURCE, struct.pack(">HH", D_CLOCK_DOMAIN, 0), "GET_CLOCK_SOURCE")]
    for i in range(counts.get(D_STREAM_PORT_INPUT, 0)):
        cmds.append((ctl, GET_AUDIO_MAP, struct.pack(">HHHH", D_STREAM_PORT_INPUT, i, 0, 0), f"GET_AUDIO_MAP in {i}"))
    if register:
        cmds.append((ctl, REGISTER_UNSOL, b"", "REGISTER_UNSOLICITED_NOTIFICATION"))
    return cmds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("iface")
    ap.add_argument("eid")
    ap.add_argument("mac")
    ap.add_argument("--window", type=int, default=10)
    ap.add_argument("--send-ms", type=float, default=1.0)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--controllers", type=int, default=1)
    ap.add_argument("--dynamic-info", action="store_true")
    ap.add_argument("--no-register", action="store_true", help="read-only: no REGISTER_UNSOLICITED_NOTIFICATION")
    ap.add_argument("--json")
    a = ap.parse_args()
    st = Storm(a.iface, int(a.eid, 16), bytes.fromhex(a.mac.replace(":", "")), a.window, a.send_ms, a.controllers)
    counts = read_counts(st)
    cmds = []
    for _ in range(a.rounds):
        for ctl in st.ctls:
            cmds += enumeration(ctl, counts, a.dynamic_info, not a.no_register)
    t0 = time.monotonic_ns()
    recs = st.run(cmds)
    dur = (time.monotonic_ns() - t0) / 1e9
    lat = sorted(r["latency_ms"] for r in recs if "latency_ms" in r)
    first_try = sorted(r["last_try_ms"] for r in recs if "latency_ms" in r and r["retries"] == 0)
    retried = [r for r in recs if r["retries"]]
    missing = [r for r in recs if r["missing"]]
    status = {}
    for r in recs:
        if "status" in r:
            status[r["status"]] = status.get(r["status"], 0) + 1
    q = lambda v, f: v[min(len(v) - 1, int(f * len(v)))] if v else None
    summary = {"commands": len(recs), "seconds": round(dur, 3), "window": a.window, "send_ms": a.send_ms,
               "controllers": a.controllers, "rounds": a.rounds, "answered": len(lat), "retried": len(retried),
               "missing": len(missing), "over_250ms_first_try": len(recs) - len(first_try) - len(missing),
               "status": status, "latency_ms": {"p50": q(lat, .5), "p99": q(lat, .99), "max": lat[-1] if lat else None},
               "retried_names": [r["name"] for r in retried][:40], "missing_names": [r["name"] for r in missing][:40]}
    print(json.dumps(summary))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump([{k: v for k, v in r.items() if k not in ("frame", "payload")} for r in recs], fh)
    return 1 if (retried or missing) else 0


if __name__ == "__main__":
    sys.exit(main())
