#!/usr/bin/env python3
# Usage: run through run-netns-medialock.sh; python3 medialock.py --help lists direct inputs.
# Requires isolated virtual links and the built control/media daemons.
# Output: MEDIA_LOCKED assertions, logs and a nonzero failure exit.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""medialock.py - an AAF input's MEDIA_LOCKED as a controller sees it: GET_COUNTERS and the unsolicited
GET_COUNTERS a registered controller (Hive) is sent, whatever the USB host does.

MEDIA_LOCKED counts each time the input's stream gets synchronized on the media clock, wherever the media clock
comes from, and MEDIA_UNLOCKED each time it stops, so MEDIA_LOCKED is MEDIA_UNLOCKED + 1 while synchronized
and MEDIA_UNLOCKED otherwise (Milan v1.2 Table 5.6; IEEE 1722.1-2021 7.4.42.2.4, Table 7-157). A change of a
counter is notified to each registered controller by an unsolicited GET_COUNTERS, at most one a second for the
descriptor (Milan v1.2 5.4.5.2, Table 5.22). GET_STREAM_INFO has no lock flag (Milan v1.2 Tables 5.8 to 5.10;
IEEE 1722.1-2021 Table 7-145): the counters are all a controller has.

milan-ctrld and milan-mediad (its talker, its AAF listener and its CRF receive path) run on the DUT side of a
veth pair, inside the namespace run-netns-medialock.sh makes, on a simulated USB host 2 % slow (-S -20000): the
gadget's pitch reaches 0.5 % up, so neither the playout's servo nor the talker's can lock to that host. That is
the board's state on the Windows loop (milan-dp 19:46: playout and talkers not locked, the streams bit-exact).
This side plays counters.py's talker, on time, its AAF stream bound to STREAM_INPUT 0 and its CRF stream to
STREAM_INPUT 1, and a second controller registered for unsolicited notifications:

  bound         INTERNAL: STREAM_INPUT 0 locked once (1/0) though the playout's servo is not, and an
                unsolicited GET_COUNTERS says so; 2 s more, nothing moves
  2 s gap       both inputs interrupted: an unsolicited GET_COUNTERS with MEDIA_LOCKED = MEDIA_UNLOCKED during
                the gap, one with MEDIA_LOCKED = MEDIA_UNLOCKED + 1 after: 2/1
  CRF source    CLOCK_SOURCE 1: STREAM_INPUT 0, not the source, locked; through the CRF's holdover too (its
                stream still lands on the media clock), and after
  AAF source    CLOCK_SOURCE 2, STREAM_INPUT 0 itself: locked once the timeline follows it; its stream stopped
                2 s, it unlocks (a notification says so) and locks again once the timeline follows its new run
  unbind        INTERNAL again; UNBIND_RX STREAM_INPUT 0: no longer locked (MEDIA_LOCKED = MEDIA_UNLOCKED), the
                counters kept; BIND_RX: zero, then locked once (1/0)
  stop/start    STOP_STREAMING on both inputs: FRAMES_RX held though the talker sends, MEDIA_UNLOCKED one more;
                START_STREAMING: locked again, the counters kept; BIND_RX with STREAMING_WAIT: nothing received
                until START_STREAMING

Every reading checks MEDIA_LOCKED = MEDIA_UNLOCKED or MEDIA_UNLOCKED + 1.

usage (inside the namespace): medialock.py --dut veth0 --peer veth1 --build DIR --entity FILE --tmp DIR
"""

from __future__ import annotations

import argparse
import os
import signal
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import counters  # noqa: E402

aecp, peer = counters.aecp, counters.peer

HOST_PPM = -20000               # the simulated USB host: beyond the gadget's pitch range (audio_sim.c)
SETTLE_S = 1.5                  # a CLOCK_SOURCE taken, or a new run followed (clock.py's)
NOTE_S = 1.2                    # an unsolicited GET_COUNTERS: one a second at most, and the 100 ms poll
STOP_S = 0.5                    # a STOP_STREAMING taken: milan-ctrld's loop, then the inputs' 10 ms reads
LOCKED, UNLOCKED, INTERRUPTED = 0, 1, 2     # STREAM_INPUT quadlets (Milan v1.2 Table 5.16)
FRAMES_RX = 11
STREAMING_WAIT = 0x0008         # the ACMPDU's flags: bind stopped


def lock(c, k: int) -> tuple:
    """STREAM_INPUT k's MEDIA_LOCKED, MEDIA_UNLOCKED and STREAM_INTERRUPTED, or () without a SUCCESS."""
    v, q = aecp.counters(c, aecp.D_STREAM_INPUT, k)
    return tuple(q[:3]) if v == 0xF3F else ()


def note_of(f: bytes, k: int) -> tuple | None:
    """An unsolicited GET_COUNTERS of STREAM_INPUT k to CONTROLLER_B: its MEDIA_LOCKED and MEDIA_UNLOCKED."""
    if not aecp.is_aecp(f):
        return None
    q = aecp.parse_aecp(f[14:])
    p = q["payload"]
    if (q["msg"] != aecp.AEM_RSP or not q["unsolicited"] or q["cmd"] != aecp.GET_COUNTERS
            or q["controller"] != aecp.CONTROLLER_B or len(p) < 16
            or (aecp.u16(p, 0), aecp.u16(p, 2)) != (aecp.D_STREAM_INPUT, k)):
        return None
    return aecp.u32(p, 8 + 4 * LOCKED), aecp.u32(p, 8 + 4 * UNLOCKED)


def notes(wire, k: int, since: float) -> list:
    """Each unsolicited GET_COUNTERS of STREAM_INPUT k since `since`: (MEDIA_LOCKED, MEDIA_UNLOCKED)."""
    return [n for _, f in wire.all(lambda f: note_of(f, k) is not None, since) for n in (note_of(f, k),)]


def noted(wire, k: int, want, since: float, timeout: float):
    """The first unsolicited GET_COUNTERS of STREAM_INPUT k since `since` whose (L, U) want() accepts."""
    r = wire.wait(lambda f: (lambda n: n is not None and want(n))(note_of(f, k)), timeout, since)
    return note_of(r[1], k) if r else None


def invariant(x: tuple) -> bool:
    return len(x) >= 2 and x[0] in (x[1], x[1] + 1)


def set_source(c, source: int) -> int | None:
    r, _ = c.command(aecp.SET_CLOCK_SOURCE, struct.pack(">HHHH", aecp.D_CLOCK_DOMAIN, 0, source, 0))
    return r["status"] if r is not None else None


def streaming(c, cmd: int, k: int) -> int | None:
    """START_STREAMING or STOP_STREAMING on STREAM_INPUT k: its status."""
    r, _ = c.command(cmd, struct.pack(">HH", aecp.D_STREAM_INPUT, k))
    return r["status"] if r is not None else None


def quads(c, k: int) -> list:
    """STREAM_INPUT k's first 12 counter quadlets, or [] without a SUCCESS."""
    return aecp.counters(c, aecp.D_STREAM_INPUT, k)[1]


def stop_start(g, c, wire, eid: int, a, view) -> None:
    """STOP_STREAMING and START_STREAMING on both bound, locked inputs, then BIND_RX with STREAMING_WAIT. A stopped
    input discards the AVTPDUs it receives (Milan v1.2 5.3.8.7, 5.4.2.20), so FRAMES_RX holds and it reads
    MEDIA_UNLOCKED; START_STREAMING locks it again (5.4.2.19). Neither zeroes the counters: only a binding does
    (5.3.8.10). The talker sends throughout."""
    before = {k: quads(c, k) for k in (0, 1)}
    g.check("before STOP_STREAMING: STREAM_INPUT 0 and 1 locked, FRAMES_RX counting",
            all(len(q) == 12 and q[LOCKED] == q[UNLOCKED] + 1 and q[FRAMES_RX] > 0 for q in before.values()),
            str(before))
    t = time.monotonic()
    for k in (0, 1):
        s = streaming(c, aecp.STOP_STREAMING, k)
        g.check(f"STOP_STREAMING STREAM_INPUT {k} (bound, started): SUCCESS", s == aecp.SUCCESS, str(s))
    time.sleep(STOP_S)
    first = {k: quads(c, k) for k in (0, 1)}
    time.sleep(0.3)
    second = {k: quads(c, k) for k in (0, 1)}
    for k in (0, 1):
        b, x, y = before[k], first[k], second[k]
        if not g.check(f"STOP_STREAMING: GET_COUNTERS STREAM_INPUT {k} twice, 300 ms apart: SUCCESS",
                       len(b) == len(x) == len(y) == 12, f"{b} {x} {y}"):
            continue
        g.check(f"stopped: STREAM_INPUT {k} discards the AVTPDUs it receives (Milan v1.2 5.3.8.7): FRAMES_RX held "
                f"across 300 ms, the talker still sending", x[FRAMES_RX] == y[FRAMES_RX],
                f"{b[FRAMES_RX]} -> {x[FRAMES_RX]} -> {y[FRAMES_RX]}")
        g.check(f"stopped: STREAM_INPUT {k} no longer locked, MEDIA_UNLOCKED one more, the counters kept",
                y[:2] == [b[LOCKED], b[UNLOCKED] + 1], f"{b[:2]} -> {y[:2]}")
    n = noted(wire, 0, lambda n: n == (before[0][LOCKED], before[0][UNLOCKED] + 1), t, NOTE_S)
    g.check("STOP_STREAMING: an unsolicited GET_COUNTERS STREAM_INPUT 0 says so", n is not None,
            str(notes(wire, 0, t)))
    v = view()
    g.check("STOP_STREAMING: milan-dp sinks 0 and 1 still bound, not started",
            all("bound:1" in v.get(f"sink{k}", "") and "started:0" in v.get(f"sink{k}", "") for k in (0, 1)),
            f"{v.get('sink0')} | {v.get('sink1')}")

    for k in (0, 1):
        s = streaming(c, aecp.START_STREAMING, k)
        g.check(f"START_STREAMING STREAM_INPUT {k} (bound, stopped): SUCCESS", s == aecp.SUCCESS, str(s))
    time.sleep(SETTLE_S)
    for k in (0, 1):
        b, y, z = before[k], second[k], quads(c, k)
        g.check(f"started again: STREAM_INPUT {k} locked again, one more MEDIA_LOCKED, FRAMES_RX counting on from "
                f"where it stopped (not zeroed)", len(y) == len(z) == 12 and z[:2] == [b[LOCKED] + 1, b[UNLOCKED] + 1]
                and z[FRAMES_RX] > y[FRAMES_RX], f"{y[:2]} {y[FRAMES_RX] if y else ''} -> {z[:2]} "
                f"{z[FRAMES_RX] if z else ''}")
    v = view()
    g.check("START_STREAMING: milan-dp sinks 0 and 1 started",
            all("bound:1" in v.get(f"sink{k}", "") and "started:1" in v.get(f"sink{k}", "") for k in (0, 1)),
            f"{v.get('sink0')} | {v.get('sink1')}")

    # BIND_RX with STREAMING_WAIT: bound, and stopped until START_STREAMING (Milan v1.2 5.5.3.5.3, 5.3.8.7)
    aecp.unbind(g, wire, eid, 0, 0)
    time.sleep(0.5)
    aecp.bind(g, c, wire, eid, a, 0, 0, aecp.TALKER_STREAM_AAF, flags=STREAMING_WAIT)
    time.sleep(SETTLE_S)
    q = quads(c, 0)
    g.check("BIND_RX STREAM_INPUT 0 with STREAMING_WAIT: counted from zero and nothing received while stopped: "
            "FRAMES_RX 0, MEDIA_LOCKED 0", len(q) == 12 and q[:2] == [0, 0] and q[FRAMES_RX] == 0, str(q))
    s = streaming(c, aecp.START_STREAMING, 0)
    g.check("START_STREAMING STREAM_INPUT 0 after STREAMING_WAIT: SUCCESS", s == aecp.SUCCESS, str(s))
    time.sleep(SETTLE_S)
    q = quads(c, 0)
    g.check("STREAMING_WAIT then START_STREAMING: STREAM_INPUT 0 locked once (1/0), FRAMES_RX counting",
            len(q) == 12 and q[:2] == [1, 0] and q[FRAMES_RX] > 0, str(q))


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--build", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    probe = peer.socket.socket(peer.socket.AF_PACKET, peer.socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    a.dp = os.path.join(a.build, "milan-dp")
    a.shm, a.media = f"/milan-dp-lock-{os.getpid()}", f"/milan-media-lock-{os.getpid()}"
    gptp_name = f"flexptpd-lock-{os.getpid()}"
    ptp = aecp.Flexptpd(gptp_name, eid)
    wire = peer.Wire(a.peer, dut_mac)
    wire.control_only()
    c = aecp.Controller(wire, dut_mac, eid, (peer.CONTROLLER, aecp.CONTROLLER_B))
    logs = [open(os.path.join(a.tmp, n), "w") for n in ("ctrld-lock.log", "mediad-lock.log")]
    ctrld = subprocess.Popen([os.path.join(a.build, "milan-ctrld"), "-i", a.dut, "-e", a.entity, "-g", gptp_name,
                              "-d", a.shm, "-m", a.media, "-N", "none", "-n", "-v"], stdout=logs[0], stderr=logs[0])
    mediad = None
    talker = None
    aaf = counters.Stream(aecp.TALKER_STREAM_AAF, peer.PEER_STREAM_DMAC + 0)
    crf = counters.Stream(aecp.TALKER_STREAM_CRF, peer.PEER_STREAM_DMAC + 1)

    def view() -> dict:
        return peer.milan_dp(a.dp, a.shm, a.media)

    try:
        r = wire.wait(lambda f: peer.is_sub(peer.SUB_ADP, peer.ADP_AVAILABLE)(f), 7.0)
        g.check("ADP: ENTITY_AVAILABLE", r is not None)
        mediad = subprocess.Popen([os.path.join(a.build, "milan-mediad"), "-i", a.dut, "-r", "talker,listener,crf",
                                   "-S", str(HOST_PPM), "-P", "0", "-o", str(counters.PTO_NS), "-e", str(counters.EARLY_NS), "-Q", "20000000",
                                   "-T", str(counters.INTERRUPT_NS), "-d", a.shm, "-m", a.media],
                                  stdout=logs[1], stderr=logs[1])
        r, _ = c.command(aecp.REGISTER_UNSOL, b"\0" * 4, controller=aecp.CONTROLLER_B)
        g.check("REGISTER_UNSOLICITED_NOTIFICATION from a second controller: SUCCESS",
                r is not None and r["status"] == aecp.SUCCESS, str(r and r["status"]))
        time.sleep(1.0)
        g.check("STREAM_INPUT 0 before any binding: 0/0", lock(c, 0) == (0, 0, 0), str(lock(c, 0)))

        # -- bound, INTERNAL, the USB host not settled: the board's case ------------------------------------
        talker = counters.Talker(a.peer, aaf, crf)
        t_bind = time.monotonic()
        aecp.bind(g, c, wire, eid, a, 0, 0, aecp.TALKER_STREAM_AAF)
        aecp.bind(g, c, wire, eid, a, 1, 1, aecp.TALKER_STREAM_CRF)
        time.sleep(3.0)
        v = view()
        board = {k: v.get(k) for k in ("clock_source", "clock_locked", "playout_locked", "talker_locked",
                                        "listener_active", "listener_jumps")}
        g.check("the board's case: INTERNAL and locked, the playout's servo and the talker's not locked to the USB "
                "host (2 % slow), the input playing without a jump",
                board == {"clock_source": "0", "clock_locked": "1", "playout_locked": "0", "talker_locked": "0",
                          "listener_active": "1", "listener_jumps": "0"}, str(board))
        x0, x1 = lock(c, 0), lock(c, 1)
        g.check("bound 3 s, INTERNAL, on time: GET_COUNTERS STREAM_INPUT 0 MEDIA_LOCKED 1, MEDIA_UNLOCKED 0 (Milan "
                "v1.2 Table 5.6: synchronized on the media clock, whatever the USB host)", x0[:2] == (1, 0), str(x0))
        g.check("bound 3 s: GET_COUNTERS STREAM_INPUT 1 (CRF) MEDIA_LOCKED 1, MEDIA_UNLOCKED 0", x1[:2] == (1, 0),
                str(x1))
        g.check("bound 3 s: milan-dp listener_locked 1, listener_media_locked 1, listener_media_unlocked 0",
                (v.get("listener_locked"), v.get("listener_media_locked"), v.get("listener_media_unlocked"))
                == ("1", "1", "0"),
                f"{v.get('listener_locked')} {v.get('listener_media_locked')} {v.get('listener_media_unlocked')}")
        n = noted(wire, 0, lambda n: n == (1, 0), t_bind, 0.1)
        g.check("bound 3 s: an unsolicited GET_COUNTERS STREAM_INPUT 0 to the registered controller with "
                "MEDIA_LOCKED 1, MEDIA_UNLOCKED 0 (Milan v1.2 5.4.5.2, Table 5.22): what Hive shows",
                n is not None, str(sorted(set(notes(wire, 0, t_bind)))))
        n = noted(wire, 1, lambda n: n == (1, 0), t_bind, 0.1)
        g.check("bound 3 s: one of STREAM_INPUT 1 (CRF) with 1/0", n is not None,
                str(sorted(set(notes(wire, 1, t_bind)))))
        t = time.monotonic()
        time.sleep(2.0)
        seen = notes(wire, 0, t)
        g.check("2 s more: STREAM_INPUT 0 still 1/0, each unsolicited GET_COUNTERS meanwhile 1/0 (FRAMES_RX moves)",
                lock(c, 0)[:2] == (1, 0) and len(seen) >= 1 and set(seen) == {(1, 0)}, f"{lock(c, 0)} {seen}")

        # -- 2 s gap: unlocked, notified, then locked again ------------------------------------------------
        t = time.monotonic()
        talker.fault([(talker, "drop_until", lambda: counters.tai_ns() + 2_000_000_000)])
        n = noted(wire, 0, lambda n: n[0] == n[1] and n[1] >= 1, t, 2.0)
        g.check("2 s gap: during it, an unsolicited GET_COUNTERS STREAM_INPUT 0 with MEDIA_LOCKED = MEDIA_UNLOCKED "
                "(no longer locked)", n == (1, 1), f"{n}, all {notes(wire, 0, t)}")
        n = noted(wire, 1, lambda n: n[0] == n[1] and n[1] >= 1, t, 0.5)
        g.check("2 s gap: one of STREAM_INPUT 1 (CRF) with MEDIA_LOCKED = MEDIA_UNLOCKED", n == (1, 1),
                f"{n}, all {notes(wire, 1, t)}")
        time.sleep(max(0.0, t + 2.0 - time.monotonic()) + 1.5)
        x0 = lock(c, 0)
        g.check("after the gap: STREAM_INPUT 0 2/1, STREAM_INTERRUPTED 1: one transition each way, counted once",
                x0 == (2, 1, 1), str(x0))
        n = noted(wire, 0, lambda n: n == (2, 1), t, NOTE_S)
        g.check("after the gap: an unsolicited GET_COUNTERS STREAM_INPUT 0 with 2/1 (locked again)", n is not None,
                str(notes(wire, 0, t)))
        g.check("after the gap: STREAM_INPUT 1 (CRF) 2/1", lock(c, 1)[:2] == (2, 1), str(lock(c, 1)))

        # -- CLOCK_SOURCE 1, the CRF input: STREAM_INPUT 0 is not the source ---------------------------------
        g.check("SET_CLOCK_SOURCE 1 (the CRF input): SUCCESS", set_source(c, 1) == aecp.SUCCESS)
        time.sleep(SETTLE_S)
        v, x0 = view(), lock(c, 0)
        g.check("CRF source: followed and locked; STREAM_INPUT 0, not the source, locked (MEDIA_LOCKED = "
                "MEDIA_UNLOCKED + 1)", (v.get("clock_source"), v.get("clock_locked")) == ("1", "1")
                and len(x0) == 3 and x0[0] == x0[1] + 1,
                f"clock {v.get('clock_source')} {v.get('clock_locked')}, {x0}")
        before = x0
        t = time.monotonic()
        talker.fault([(crf, "skip", 500)])          # 1 s without CRF PDUs
        time.sleep(0.7)
        v, x0 = view(), lock(c, 0)
        g.check("CRF holdover (0.7 s without it): the clock not locked, STREAM_INPUT 0 still locked, no "
                "MEDIA_UNLOCKED: its stream still lands on the board's media clock",
                v.get("clock_locked") == "0" and x0[:2] == before[:2], f"clock_locked {v.get('clock_locked')}, "
                f"{before} -> {x0}")
        time.sleep(0.3 + SETTLE_S)
        v, x0 = view(), lock(c, 0)
        g.check("the CRF back: followed and locked, STREAM_INPUT 0 locked",
                (v.get("clock_source"), v.get("clock_locked")) == ("1", "1") and len(x0) == 3
                and x0[0] == x0[1] + 1, f"clock {v.get('clock_source')} {v.get('clock_locked')}, {x0}")
        g.check("CRF source: each unsolicited GET_COUNTERS STREAM_INPUT 0 locked (MEDIA_LOCKED = MEDIA_UNLOCKED + 1)",
                all(n[0] == n[1] + 1 for n in notes(wire, 0, t)), str(notes(wire, 0, t)))

        # -- CLOCK_SOURCE 2, STREAM_INPUT 0 itself -----------------------------------------------------------
        g.check("SET_CLOCK_SOURCE 2 (STREAM_INPUT 0): SUCCESS", set_source(c, 2) == aecp.SUCCESS)
        time.sleep(SETTLE_S)
        v, x0 = view(), lock(c, 0)
        g.check("AAF source: the timeline follows STREAM_INPUT 0, locked; STREAM_INPUT 0 locked",
                (v.get("clock_source"), v.get("clock_locked")) == ("2", "1") and len(x0) == 3
                and x0[0] == x0[1] + 1, f"clock {v.get('clock_source')} {v.get('clock_locked')}, {x0}")
        before = x0
        t = time.monotonic()
        talker.fault([(talker, "drop_until", lambda: counters.tai_ns() + 2_000_000_000)])
        n = noted(wire, 0, lambda n: n[0] == n[1] and n[1] > before[1], t, 2.0)
        g.check("AAF source, its stream stopped 2 s: an unsolicited GET_COUNTERS STREAM_INPUT 0 with MEDIA_LOCKED = "
                "MEDIA_UNLOCKED, one more", n == (before[0], before[1] + 1), f"{n}, all {notes(wire, 0, t)}")
        time.sleep(max(0.0, t + 2.0 - time.monotonic()) + SETTLE_S + 0.5)
        v, x0 = view(), lock(c, 0)
        g.check("AAF source, its stream back: the timeline follows its new run, STREAM_INPUT 0 locked again",
                (v.get("clock_source"), v.get("clock_locked")) == ("2", "1") and len(x0) == 3
                and x0[0] == x0[1] + 1 and x0[0] > before[0], f"clock {v.get('clock_source')} "
                f"{v.get('clock_locked')}, {before} -> {x0}")
        n = noted(wire, 0, lambda n: n == x0[:2], t, NOTE_S)
        g.check("AAF source, back: an unsolicited GET_COUNTERS STREAM_INPUT 0 says so", n is not None,
                str(notes(wire, 0, t)))

        # -- INTERNAL again; unbind and bind ---------------------------------------------------------------
        g.check("SET_CLOCK_SOURCE 0 (INTERNAL): SUCCESS", set_source(c, 0) == aecp.SUCCESS)
        time.sleep(SETTLE_S)
        x0 = lock(c, 0)
        g.check("INTERNAL again: STREAM_INPUT 0 locked", len(x0) == 3 and x0[0] == x0[1] + 1, str(x0))
        before = x0
        t = time.monotonic()
        aecp.unbind(g, wire, eid, 0, 0)
        time.sleep(0.5)
        x0 = lock(c, 0)
        g.check("UNBIND_RX STREAM_INPUT 0: no longer locked, MEDIA_UNLOCKED one more, the counters kept",
                x0[:2] == (before[0], before[1] + 1), f"{before} -> {x0}")
        n = noted(wire, 0, lambda n: n == (before[0], before[1] + 1), t, NOTE_S)
        g.check("UNBIND_RX: an unsolicited GET_COUNTERS STREAM_INPUT 0 says so", n is not None,
                str(notes(wire, 0, t)))
        t = time.monotonic()
        aecp.bind(g, c, wire, eid, a, 0, 0, aecp.TALKER_STREAM_AAF)
        time.sleep(1.5)
        x0 = lock(c, 0)
        g.check("BIND_RX STREAM_INPUT 0 again: counted from zero (Milan v1.2 5.3.8.10), locked once: 1/0",
                x0 == (1, 0, 0), str(x0))
        n = noted(wire, 0, lambda n: n == (1, 0), t, NOTE_S)
        g.check("BIND_RX again: an unsolicited GET_COUNTERS STREAM_INPUT 0 with 1/0", n is not None,
                str(notes(wire, 0, t)))
        stop_start(g, c, wire, eid, a, view)
        everything = notes(wire, 0, 0.0) + notes(wire, 1, 0.0)
        g.check("every unsolicited GET_COUNTERS of STREAM_INPUT 0 and 1: MEDIA_LOCKED = MEDIA_UNLOCKED (+1)",
                bool(everything) and all(invariant(n) for n in everything),
                str([n for n in everything if not invariant(n)][:8]))
        v = view()
        g.check("throughout: the playout's servo never locked to the USB host (the case under test held)",
                v.get("playout_locked") == "0", str(v.get("playout_locked")))
        c.command(aecp.DEREGISTER_UNSOL, b"", controller=aecp.CONTROLLER_B)
    finally:
        if talker is not None:
            talker.close()
        for p in (mediad, ctrld):
            if p is not None and p.poll() is None:
                p.send_signal(signal.SIGTERM)
                try:
                    wait_exit(p, 5)
                except subprocess.TimeoutExpired:
                    p.kill()
        c.stop = True
        wire.stop = True
        ptp.close()
        for name in (a.shm, a.media):
            try:
                os.unlink("/dev/shm" + name)
            except OSError:
                pass
        for f in logs:
            f.close()
    print(f"medialock: {'PASS' if g.failed == 0 else 'FAIL'} ({g.failed} failed)")
    if g.failed:
        for n in ("ctrld-lock.log", "mediad-lock.log"):
            print(f"--- {n} ---")
            print(open(os.path.join(a.tmp, n)).read()[-4000:])
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
