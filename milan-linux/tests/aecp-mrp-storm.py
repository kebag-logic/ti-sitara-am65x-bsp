#!/usr/bin/env python3
# Usage: python3 aecp-mrp-storm.py --dut IFACE --peer IFACE --ctrld BINARY --dp BINARY --entity FILE --tmp DIRECTORY
#        [--seconds 12] [--mrp-rate 400] [--json OUT]
# Requires the isolated veth namespace prepared by its run-netns harness.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""aecp-mrp-storm.py - AECP and MRP loads at once: MRP keeps its bounds, and so does ATDECC (the traffic order).

milan-ctrld runs with SRP on the DUT end of a veth pair. The peer, on the other end, is at once:

  controllers  three la_avdecc-like controllers enumerating the entity without pause for SECONDS: 10 commands in
               flight each, one sent per ms, a 250 ms AEM timeout and one retry (as aecp-storm.py);
  MRP flood    a bridge port sending MRPDUs at RATE a second, alternately MSRP (the SR class A Domain and a Listener
               Ready for every stream it registered) and MVRP (VID 2), under the fabric's SRP bucket (32 at once,
               one per 2 ms), so a drop is the control plane's and not the bucket's;
  LeaveAll     every second an MSRP LeaveAll: the entity must declare its Domain again within JoinTime, at most
               240 ms (Milan v1.2 Table 4.3; IEEE 802.1Q-2018 10.7.11), plus T_ingress;
  Listener     a Listener Ready for each STREAM_OUTPUT in turn, added to the flood: its source must be licensed in
               the datapath block within T_svc, 20 ms (the firmware's own service bound, FR_NFR.md 3.4.1);
  ACMP         after each LeaveAll a GET_TX_STATE or a GET_RX_STATE, in turn, over the five sources and sinks: each
               answered SUCCESS within its timeout, 200 ms (IEEE 1722.1-2021 Table 8-1).

Checks: every AECP command answered on its first try, none missing, and their p99 under 50 ms (the bench's bound,
docs/traffic-priority.md); every LeaveAll answered within 241 ms; every Listener Ready licensed within 20 ms; every
ACMP read answered within 200 ms; the fabric dropped no SRP record (milan-ctrld's counters at exit). Exit 0 and
"aecp-mrp-storm: PASS" when all pass.

The default rate, 400 MRPDUs a second, stays under the SRP bucket's 500. Past the bucket (--mrp-rate 2000) the
bucket drops records, LeaveAlls among them, and the MRP checks fail whatever the loop's order: what this test grades
is the order, so its load is one the bucket passes whole.
"""
import argparse
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import srp  # noqa: E402

AVTP = 0x22F0
TIMEOUT_NS = 250_000_000
AECP_P99_MS = 50.0
LEAVEALL_MS = 241.0
LICENCE_MS = 20.0
ACMP_MS = 200.0                 # IEEE 1722.1-2021 Table 8-1: GET_TX_STATE's and GET_RX_STATE's timeout
GET_TX_STATE_CMD, GET_TX_STATE_RSP, GET_RX_STATE_CMD, GET_RX_STATE_RSP = 4, 5, 10, 11
READ_DESCRIPTOR, GET_STREAM_INFO, GET_COUNTERS, GET_AVB_INFO, REGISTER_UNSOL = 0x04, 0x0F, 0x29, 0x27, 0x24
D_ENTITY, D_CONFIGURATION, D_STREAM_INPUT, D_STREAM_OUTPUT, D_AVB_INTERFACE = 0, 1, 5, 6, 9


class Controllers:
    """aecp-storm.py's pipelined controllers, kept enumerating until told to stop."""

    def __init__(self, ifname, eid, mac, n=3, window=10, send_ms=1.0):
        self.s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(AVTP))
        self.s.bind((ifname, AVTP))
        self.s.setblocking(False)
        self.me = self.s.getsockname()[4]
        self.eid, self.mac, self.window, self.send_ns = eid, mac, window, int(send_ms * 1e6)
        self.ctls = [0x020053544F524D00 + k for k in range(n)]
        self.seq = {c: 0x1000 * (k + 1) for k, c in enumerate(self.ctls)}
        self.records = []

    def frame(self, ctl, seq, cmd, payload):
        body = struct.pack(">QQHH", self.eid, ctl, seq, cmd) + payload
        pdu = struct.pack(">BBH", 0xFB, 0x00, len(body) - 8) + body
        f = self.mac + self.me + struct.pack(">H", AVTP) + pdu
        return f + b"\0" * max(0, 60 - len(f))

    def commands(self, ctl):
        cmds = [(READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, D_ENTITY, 0)),
                (READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, D_CONFIGURATION, 0))]
        for t in (D_STREAM_INPUT, D_STREAM_OUTPUT):
            for i in range(5):
                cmds += [(READ_DESCRIPTOR, struct.pack(">HHHH", 0, 0, t, i)),
                         (GET_STREAM_INFO, struct.pack(">HH", t, i)), (GET_COUNTERS, struct.pack(">HH", t, i))]
        cmds += [(GET_AVB_INFO, struct.pack(">HH", D_AVB_INTERFACE, 0)), (REGISTER_UNSOL, b"")]
        return [(ctl, c, p) for c, p in cmds]

    def run(self, seconds):
        inflight, pending = {}, []
        end = time.monotonic_ns() + int(seconds * 1e9)
        next_send = time.monotonic_ns()
        while True:
            now = time.monotonic_ns()
            if now < end and not pending:
                for ctl in self.ctls:
                    pending += self.commands(ctl)
            elif now >= end:
                pending = []
                if not inflight:
                    return
            while True:
                try:
                    f = self.s.recv(2048)
                except BlockingIOError:
                    break
                t = time.monotonic_ns()
                a = f[18:] if f[12:14] == b"\x81\x00" else f[14:]
                if len(a) < 24 or a[0] != 0xFB or (a[1] & 0x0F) != 1:
                    continue
                tgt, ctl, sq = struct.unpack_from(">QQH", a, 4)
                r = inflight.pop((ctl, sq), None)
                if r is not None and tgt == self.eid:
                    r["latency_ms"] = (t - r["first_ns"]) / 1e6
                    r["status"] = a[2] >> 3
            now = time.monotonic_ns()
            for key, r in list(inflight.items()):
                if now - r["sent_ns"] >= TIMEOUT_NS:
                    if r["retries"] == 0:
                        r["retries"], r["sent_ns"] = 1, now
                        self.s.send(r["frame"])
                    else:
                        inflight.pop(key)
                        r["missing"] = True
            if pending and now >= next_send:
                for i, (ctl, cmd, payload) in enumerate(pending):
                    if sum(1 for (c, _s) in inflight if c == ctl) < self.window:
                        self.seq[ctl] = (self.seq[ctl] + 1) & 0xFFFF
                        f = self.frame(ctl, self.seq[ctl], cmd, payload)
                        r = {"cmd": cmd, "frame": f, "first_ns": now, "sent_ns": now, "retries": 0, "missing": False}
                        inflight[(ctl, self.seq[ctl])] = r
                        self.records.append(r)
                        self.s.send(f)
                        pending.pop(i)
                        next_send = now + self.send_ns
                        break
            time.sleep(0.0002)


class Bridge:
    """The bridge port's MRP side: the flood, its LeaveAll probes and its Listener Ready registrations."""

    def __init__(self, mrp, mac, rate):
        self.mrp, self.mac, self.period = mrp, mac, 1.0 / rate
        self.ready = 0                   # streams 0 .. ready - 1 declared Listener Ready
        self.first_with = {}             # stream -> the monotonic time of the first MRPDU carrying its Ready
        self.sent = {srp.MSRP: 0, srp.MVRP: 0}
        self.leaveall = []               # (sent, answered or None)
        self.stop = False
        self.lock = threading.Lock()

    def msrpdu(self, leave_all=False):
        domain = srp.msrp_message(srp.DOMAIN, 4, srp.vector(struct.pack(">BBH", 6, 3, 2), [srp.JOIN_IN],
                                                             leave_all=leave_all))
        n = self.ready
        if n == 0:
            return srp.msrpdu(domain)
        listener = srp.msrp_message(srp.LISTENER, 8, srp.vector(struct.pack(">Q", self.mac << 16),
                                                                 [srp.JOIN_IN] * n, [srp.READY] * n))
        return srp.msrpdu(domain, listener)

    def flood(self):
        nxt, k = time.monotonic(), 0
        while not self.stop:
            now = time.monotonic()
            if now < nxt:
                time.sleep(nxt - now)
                continue
            nxt = max(nxt + self.period, now)      # late: no catch-up burst past the bucket
            with self.lock:
                if k % 2 == 0:
                    n = self.ready
                    self.mrp.send(srp.MSRP, self.msrpdu())
                    t = time.monotonic()
                    for s in range(n):
                        self.first_with.setdefault(s, t)
                    self.sent[srp.MSRP] += 1
                else:
                    self.mrp.send(srp.MVRP, srp.mvrpdu(srp.vector(struct.pack(">H", 2), [srp.JOIN_IN])))
                    self.sent[srp.MVRP] += 1
            k += 1

    def probe_leaveall(self):
        with self.lock:
            t = time.monotonic()
            self.mrp.send(srp.MSRP, self.msrpdu(leave_all=True))
            self.sent[srp.MSRP] += 1
        hit = self.mrp.wait(srp.MSRP, lambda v: v["attr"] == srp.DOMAIN and srp.declared(v), 1.0, t)
        answered = None
        if hit is not None:
            with self.mrp.lock:
                times = [ft for ft, e, f in self.mrp.frames if e == srp.MSRP and ft >= t and any(
                    v["attr"] == srp.DOMAIN and srp.declared(v) for v in srp.parse_msrp(f))]
            answered = times[0] if times else None
        self.leaveall.append((t, answered))


def probe_acmp(wire, eid, k):
    """ACMP read k under the storm, GET_TX_STATE and GET_RX_STATE in turn: (name, ms or None, status or None)."""
    rx, uid, seq = k % 2 == 1, (k // 2) % 5, 0x7400 + k
    cmd, rsp = (GET_RX_STATE_CMD, GET_RX_STATE_RSP) if rx else (GET_TX_STATE_CMD, GET_TX_STATE_RSP)
    pdu = (peer.acmpdu(cmd, controller=peer.CONTROLLER, listener=eid, luid=uid, seq=seq) if rx else
           peer.acmpdu(cmd, controller=peer.CONTROLLER, talker=eid, tuid=uid, seq=seq))
    t = time.monotonic()
    wire.send(peer.ADP_ACMP_MC, pdu)
    r = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, rsp)(f) and peer.parse_acmp(f[14:])["seq"] == seq, 1.0, t)
    name = f"{'GET_RX_STATE sink' if rx else 'GET_TX_STATE source'} {uid}"
    if r is None:
        return name, None, None
    return name, (r[0] - t) * 1e3, peer.parse_acmp(r[1][14:])["status"]


def licensed(dp_bin, shm, n):
    return "licensed:1" in peer.milan_dp(dp_bin, shm).get(f"source{n}", "")


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--dp", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    ap.add_argument("--seconds", type=float, default=12.0)
    ap.add_argument("--mrp-rate", type=float, default=400.0)
    ap.add_argument("--json")
    a = ap.parse_args()
    g = peer.Grader()
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    mac = peer.mac_int(dut_mac)
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    shm = f"/milan-dp-amstorm-{os.getpid()}"
    gptp_name = f"flexptpd-amstorm-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)  # noqa: F841 (kept alive for the run)
    wire = peer.Wire(a.peer, dut_mac)
    mrp = srp.Mrp(a.peer, dut_mac)
    log_path = os.path.join(a.tmp, "ctrld-amstorm.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm,
                             "-m", f"/milan-media-amstorm-{os.getpid()}", "-N", "none"], stdout=log, stderr=log)
    summary = {}
    try:
        dp = {}
        for _ in range(200):
            dp = peer.milan_dp(a.dp, shm)
            if dp.get("maap_valid") == "1":
                break
            time.sleep(0.05)
        if not g.check("SRP attached and a MAAP range", dp.get("srp") == "1" and dp.get("maap_valid") == "1",
                       f"{dp.get('srp')}/{dp.get('maap_valid')}"):
            return 1
        # every STREAM_OUTPUT probed, so each has a Talker for a Listener Ready to license
        tp = time.monotonic()
        for n in range(5):
            wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                    listener=peer.LISTENER_PEER, tuid=n, luid=0, seq=0x7300 + n))
        want = {(mac << 16) | n for n in range(5)}
        end, got = time.monotonic() + 5.0, set()
        while time.monotonic() < end and got != want:
            got |= {v["stream_id"] for v in mrp.values(srp.MSRP, tp)
                    if v["attr"] == srp.TALKER_ADVERTISE and srp.declared(v)}
            time.sleep(0.05)
        g.check("MSRP: the five Talkers declared before the storm", got == want, str(len(got)))

        br = Bridge(mrp, mac, a.mrp_rate)
        ctl = Controllers(a.peer, eid, dut_mac)
        threads = [threading.Thread(target=br.flood, daemon=True),
                   threading.Thread(target=ctl.run, args=(a.seconds,), daemon=True)]
        t_start = time.monotonic()
        for t in threads:
            t.start()
        licence = {}
        acmp = []
        k = 0
        while time.monotonic() - t_start < a.seconds - 1.0:
            time.sleep(0.5)
            br.probe_leaveall()
            acmp.append(probe_acmp(wire, eid, len(acmp)))
            if k < 5 and time.monotonic() - t_start > 1.0 + 2.0 * k:
                with br.lock:
                    br.ready = k + 1
                until = time.monotonic() + 1.0
                while time.monotonic() < until and not licensed(a.dp, shm, k):
                    time.sleep(0.001)
                seen = time.monotonic()
                first = br.first_with.get(k)
                licence[k] = (seen - first) * 1e3 if first is not None and licensed(a.dp, shm, k) else None
                k += 1
        threads[1].join(timeout=a.seconds + 5.0)
        br.stop = True
        threads[0].join(timeout=2.0)
        time.sleep(0.2)
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        wire.stop = True
        mrp.stop = True

    recs = ctl.records
    lat = sorted(r["latency_ms"] for r in recs if "latency_ms" in r)
    retried = [r for r in recs if r["retries"]]
    missing = [r for r in recs if r["missing"]]
    q = lambda v, f: v[min(len(v) - 1, int(f * len(v)))] if v else None
    la = [((ans - t) * 1e3 if ans is not None else None) for t, ans in br.leaveall]
    la_ok = [x for x in la if x is not None]
    text = open(log_path).read()
    drops = re.findall(r"ingress rate drops: .* srp (\d+) \| rx drops: .* srp (\d+)", text)
    mrp_rx = re.findall(r"fabric rx (\d+) \(MRP (\d+)\)", text)
    summary = {"seconds": a.seconds, "mrp_rate": a.mrp_rate, "mrpdus_sent": br.sent,
               "aecp": {"commands": len(recs), "answered": len(lat), "retried": len(retried), "missing": len(missing),
                        "p50_ms": q(lat, .5), "p99_ms": q(lat, .99), "max_ms": lat[-1] if lat else None},
               "leaveall_ms": {"n": len(la), "answered": len(la_ok), "p50": q(sorted(la_ok), .5),
                               "max": max(la_ok) if la_ok else None},
               "licence_ms": licence,
               "acmp_ms": {"n": len(acmp), "answered": sum(1 for _n, ms, _s in acmp if ms is not None),
                           "max": max((ms for _n, ms, _s in acmp if ms is not None), default=None),
                           "status": sorted({s for _n, _ms, s in acmp if s is not None})},
               "srp_drops": {"rate": int(drops[-1][0]), "ring": int(drops[-1][1])} if drops
               else None, "fabric_mrp_frames": int(mrp_rx[-1][1]) if mrp_rx else None}
    print(json.dumps(summary))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(summary, fh, indent=1)

    g.check(f"AECP under the MRP flood: {len(recs)} commands, every one answered on its first try (250 ms), none "
            "missing", recs and not retried and not missing, f"{len(retried)} retried, {len(missing)} missing")
    g.check(f"AECP p99 under {AECP_P99_MS:.0f} ms", lat and q(lat, .99) < AECP_P99_MS,
            f"p50 {q(lat, .5)}, p99 {q(lat, .99)}, max {lat[-1] if lat else None} ms")
    g.check(f"MRP: every LeaveAll answered by a Domain declaration within {LEAVEALL_MS:.0f} ms (JoinTime, Milan v1.2 "
            "Table 4.3)", la and len(la_ok) == len(la) and max(la_ok) <= LEAVEALL_MS, str([round(x, 1) if x else x
                                                                                       for x in la]))
    g.check(f"MRP: every Listener Ready licenses its source within {LICENCE_MS:.0f} ms (T_svc)",
            len(licence) == 5 and all(v is not None and v <= LICENCE_MS for v in licence.values()),
            str({s: (round(v, 1) if v is not None else None) for s, v in licence.items()}))
    late = [(n, ms, s) for n, ms, s in acmp if ms is None or ms > ACMP_MS or s != 0]
    g.check(f"ACMP under the storm: {len(acmp)} GET_TX_STATE/GET_RX_STATE, every one answered SUCCESS within "
            f"{ACMP_MS:.0f} ms (IEEE 1722.1-2021 Table 8-1)", acmp and not late,
            f"max {summary['acmp_ms']['max']} ms" + (f", late or failed: {late}" if late else ""))
    g.check("MRP: the fabric dropped no SRP record (bucket and ring)", bool(drops) and drops[-1] == ("0", "0"),
            str(drops[-1] if drops else "no counters in the log"))
    sent = br.sent[srp.MSRP] + br.sent[srp.MVRP]
    g.check("MRP: every MRPDU sent reached the control plane", bool(mrp_rx) and int(mrp_rx[-1][1]) >= sent,
            f"{mrp_rx[-1][1] if mrp_rx else None} of {sent}")
    print(f"aecp-mrp-storm: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
