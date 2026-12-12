#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""clock.py - the board's media clock follows CLOCK_SOURCE (Milan v1.2 5.3.11.1, 7.2.2; IEEE 1722.1-2021 7.2.9,
7.4.23).

milan-ctrld and milan-mediad (its talker with the CRF output, an AAF listener and the CRF input, on a simulated USB
host) run on the DUT end of a veth pair, inside the namespace run-netns-clock.sh makes. This side plays a talker
whose media clock runs 100 ppm slow (counters.py's, slow_ppm): an AAF stream of 24 frames every 500 050 ns and a
CRF stream of 96 events every 2 000 200 ns, bound to the DUT's AAF input 0 and its CRF input. A controller sets
CLOCK_DOMAIN 0's CLOCK_SOURCE (SET_CLOCK_SOURCE) and reads the DUT's PDUs off the wire:

  internal   CLOCK_SOURCE 0: the DUT's AAF timestamps step by exactly 125 000 ns and its CRF output's by
             2 000 000 ns; its listener's playout, on gPTP's own 48 kHz, jumps on the slow stream, and each
             jump unlocks the AAF input (MEDIA_UNLOCKED) until it is on the media clock again
  CRF        CLOCK_SOURCE 1: the DUT's AAF stamps step by 125 012.5 ns (six frames of the slow clock) and its CRF
             output's by 2 000 200 ns; mr toggled; the media block's clock is source 1, locked, -100 ppm; the
             CLOCK_DOMAIN, locked on INTERNAL, stays locked across the switch (no LOCKED, no UNLOCKED); the listener lands on its frames, no jump, the AAF input locked
             throughout; the talker's level servo and
             the playout's servo bring the USB host's two pitches down toward the slow clock
  holdover   1 s without CRF PDUs: the CLOCK_DOMAIN unlocks and the clock holds over, stamps still 125 012.5 ns
             apart, the talker not started over; lost for MEDIA_CLOCK_LOSS_NS, the holdover is a media clock
             restart; the CRF back: locked again, its new run another restart, mr toggled twice
  AAF        CLOCK_SOURCE 2, the AAF input 0: the same 125 012.5 ns steps, locked, no jump, the input locked
             throughout
  AAF held   the AAF input 0, the clock source, disconnected 2 s: the CLOCK_DOMAIN held locked (no LOCKED, no
             UNLOCKED), no restart; disconnected 7 s: UNLOCKED once the 5.5 s holdover expires, LOCKED at the
             reconnect (Milan v1.2 5.3.11.2, Annex B.1)
  internal   CLOCK_SOURCE 0 again: exactly 125 000 ns, mr toggled

usage (inside the namespace): clock.py --dut veth0 --peer veth1 --build DIR --entity FILE --tmp DIR
"""

from __future__ import annotations

import argparse
import os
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

SLOW_PPM = 100
SLOT_NS, CRF_NS = 125_000, 2_000_000
SLOW_SLOT_NS = SLOT_NS * (1_000_000 + SLOW_PPM) / 1_000_000      # 125 012.5
SLOW_CRF_NS = CRF_NS * (1_000_000 + SLOW_PPM) / 1_000_000        # 2 000 200
SLOW_RATE_PPB = -99_990         # the slow clock against gPTP: 1 / (1 + 100e-6) - 1
SETTLE_S = 1.5                  # a CLOCK_SOURCE taken: the main loop's 100 ms, a run of 200 ms, margin
AAF_SUBTYPE, CRF_SUBTYPE = 0x02, 0x04
MEDIA_RESET_QUADLET = 2         # STREAM_OUTPUT's (media.h MILAN_SO_MEDIA_RESET)


def capture(ifname: str, dut_mac: bytes, secs: float) -> tuple[list, list]:
    """The DUT's AAF and CRF PDUs for secs, each (stream_id, sequence_num, mr, timestamp)."""
    aaf, crf = [], []
    for pdu in peer.avtpdus(ifname, dut_mac, secs):
        head = (struct.unpack_from(">Q", pdu, 4)[0], pdu[2], (pdu[1] >> 3) & 1)
        if pdu[0] == AAF_SUBTYPE:
            aaf.append(head + (struct.unpack_from(">I", pdu, 12)[0],))
        elif pdu[0] == CRF_SUBTYPE and len(pdu) >= 28:
            crf.append(head + (struct.unpack_from(">Q", pdu, 20)[0],))
    return aaf, crf


def steps(pdus: list, wrap: int) -> list:
    """Each stream's timestamp steps between PDUs whose sequence numbers follow each other."""
    last, out = {}, []
    for sid, seq, _, ts in pdus:
        if sid in last and (seq - last[sid][0]) & 0xFF == 1:
            out.append((ts - last[sid][1]) % wrap)
        last[sid] = (seq, ts)
    return out


def mean(xs: list) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def mr_of(pdus: list) -> set:
    return {mr for _, _, mr, _ in pdus}


def set_source(c, source: int) -> int | None:
    r, _ = c.command(aecp.SET_CLOCK_SOURCE, struct.pack(">HHHH", aecp.D_CLOCK_DOMAIN, 0, source, 0))
    return r["status"] if r is not None else None


def media_resets(c) -> int | None:
    """STREAM_OUTPUT 0's MEDIA_RESET (Milan v1.2 Table 5.17)."""
    _, q = aecp.counters(c, aecp.D_STREAM_OUTPUT, 0)
    return q[MEDIA_RESET_QUADLET] if len(q) > MEDIA_RESET_QUADLET else None


def domain_counts(c) -> tuple:
    """CLOCK_DOMAIN 0's LOCKED and UNLOCKED."""
    _, q = aecp.counters(c, aecp.D_CLOCK_DOMAIN, 0)
    return (q[0], q[1]) if len(q) >= 2 else (None, None)


def interface_mac(ifname: str) -> bytes:
    probe = peer.socket.socket(peer.socket.AF_PACKET, peer.socket.SOCK_RAW, 0)
    probe.bind((ifname, 0))
    mac = probe.getsockname()[4]
    probe.close()
    return mac


class Dut:
    """The DUT's blocks, the controller and the wire to it, and the peer's talker that feeds it."""

    def __init__(self, a, c, dut_mac: bytes, talker):
        self.a, self.c, self.mac, self.talker = a, c, dut_mac, talker

    def view(self) -> dict:
        return peer.milan_dp(self.a.dp, self.a.shm, self.a.media)

    def pdus(self, secs: float) -> tuple[list, list]:
        return capture(self.a.peer, self.mac, secs)

    def jumps(self) -> int:
        return int(self.view().get("listener_jumps", "-1"))

    def lock0(self) -> tuple:
        """STREAM_INPUT 0's MEDIA_LOCKED, MEDIA_UNLOCKED and STREAM_INTERRUPTED (Milan v1.2 Table 5.16)."""
        v, q = aecp.counters(self.c, aecp.D_STREAM_INPUT, 0)
        return tuple(q[:3]) if v == 0xF3F else (None, None, None)


def locked(x: tuple) -> bool:
    """MEDIA_LOCKED = MEDIA_UNLOCKED + 1: synchronized on the media clock (Milan v1.2 Table 5.6)."""
    return None not in x and x[0] == x[1] + 1


def check_locked(g, d: Dut, name: str, x0: tuple) -> None:
    """STREAM_INPUT 0 locked at x0 and since, with no MEDIA_UNLOCKED: its stream on the media clock throughout."""
    x = d.lock0()
    g.check(f"{name}: STREAM_INPUT 0 locked on the media clock throughout (MEDIA_LOCKED = MEDIA_UNLOCKED + 1, "
            "no MEDIA_UNLOCKED)", locked(x0) and x == x0, f"{x0} -> {x}")


def check_steps(g, name: str, aaf: list, crf: list, slot_ns: float, crf_ns: float, exact: bool) -> None:
    a, x = steps(aaf, 1 << 32), steps(crf, 1 << 64)
    if exact:
        g.check(f"{name}: every AAF step {slot_ns:.0f} ns, every CRF step {crf_ns:.0f} ns",
                bool(a) and bool(x) and set(a) == {slot_ns} and set(x) == {crf_ns},
                f"AAF {sorted(set(a))[:4]} over {len(a)}, CRF {sorted(set(x))[:4]} over {len(x)}")
    else:
        worst = max((abs(v - slot_ns) for v in a), default=float("inf"))
        g.check(f"{name}: AAF steps {slot_ns} ns on average and each within 1 ns of it, CRF steps {crf_ns:.0f} ns",
                bool(a) and bool(x) and abs(mean(a) - slot_ns) < 0.5 and worst <= 1.0 and abs(mean(x) - crf_ns) < 2.0,
                f"AAF {mean(a):.3f} over {len(a)}, worst {worst:.1f} off, CRF {mean(x):.3f} over {len(x)}")


def check_followed(g, d: Dut, name: str, source: int) -> None:
    v = d.view()
    got = (v.get("clock_source"), v.get("clock_locked"), int(v.get("clock_rate_ppb", "0")))
    g.check(f"{name}: the media block's clock is source {source}, locked, -100 ppm",
            got[:2] == (str(source), "1") and abs(got[2] - SLOW_RATE_PPB) <= 50, str(got))


def grade_internal(g, d: Dut) -> tuple:
    """CLOCK_SOURCE 0: gPTP's own grid; the slow stream jumps on the playout. Returns the mr it sends."""
    aaf, crf = d.pdus(1.5)
    check_steps(g, "internal", aaf, crf, SLOT_NS, CRF_NS, exact=True)
    j0, x0 = d.jumps(), d.lock0()
    time.sleep(3.0)
    x = d.lock0()
    g.check("internal: the listener's playout, on gPTP's 48 kHz, jumps on the stream 100 ppm slow",
            d.jumps() > j0, f"{j0} -> {d.jumps()}")
    unlocked = None if None in x + x0 else (x[1] - x0[1], x[2] - x0[2])
    g.check("internal: STREAM_INPUT 0 unlocked by each of those jumps, at the jump, and locked again after it: "
            "MEDIA_UNLOCKED as many as STREAM_INTERRUPTED, MEDIA_LOCKED = MEDIA_UNLOCKED (+1) (Milan v1.2 Table 5.6)",
            unlocked is not None and unlocked[1] >= 1 and unlocked[0] == unlocked[1] and x[0] in (x[1], x[1] + 1),
            f"{x0} -> {x}")
    return mr_of(aaf)


def grade_crf(g, d: Dut, mr_before: set) -> set:
    """CLOCK_SOURCE 1, the CRF input: followed. Returns the mr it sends."""
    locks, resets = domain_counts(d.c), media_resets(d.c)
    g.check("SET_CLOCK_SOURCE CLOCK_DOMAIN 0 to 1, the CRF input: SUCCESS", set_source(d.c, 1) == aecp.SUCCESS)
    time.sleep(SETTLE_S)
    check_followed(g, d, "CRF", 1)
    aaf, crf = d.pdus(1.5)
    check_steps(g, "CRF: the DUT's streams on the CRF input's clock", aaf, crf, SLOW_SLOT_NS, SLOW_CRF_NS, exact=False)
    mr = mr_of(aaf)
    g.check("CRF: a media clock restart, mr toggled in the DUT's AAF stream (IEEE 1722-2016 4.4.4.3)",
            len(mr) == 1 and len(mr_before) == 1 and mr != mr_before, f"{mr_before} -> {mr}")
    now_resets = media_resets(d.c)
    g.check("CRF: STREAM_OUTPUT 0's MEDIA_RESET counted the restart once (Milan v1.2 Table 5.17)",
            None not in (resets, now_resets) and now_resets == resets + 1, f"{resets} -> {now_resets}")
    now = domain_counts(d.c)
    g.check("CRF: SET_CLOCK_SOURCE from INTERNAL to the CRF input, locked: CLOCK_DOMAIN LOCKED and UNLOCKED "
            "unchanged, no transient unlock while milan-mediad takes the new source, LOCKED = UNLOCKED + 1",
            None not in now + locks and now == locks and now[0] == now[1] + 1, f"{locks} -> {now}")
    j0, starts, x0 = d.jumps(), d.view().get("talker_starts"), d.lock0()
    time.sleep(3.0)
    g.check("CRF: the listener lands on the media clock's frames, no jump in 3 s", d.jumps() == j0,
            f"{j0} -> {d.jumps()}")
    check_locked(g, d, "CRF, 3 s, not the source", x0)
    pitch = int(d.view().get("talker_pitch", "1000000"))
    g.check("CRF: the level servo brings the USB host's pitch down toward the slow clock (< 999 950 ppm)",
            pitch < 999_950, str(pitch))
    capture_pitch = int(d.view().get("playout_pitch", "1000000"))
    g.check("CRF: the playout's servo brings the USB host's capture pitch down toward it too (< 999 950 ppm)",
            capture_pitch < 999_950, str(capture_pitch))
    g.check("CRF: the talker ran on: no STREAM_START", d.view().get("talker_starts") == starts,
            f"{starts} -> {d.view().get('talker_starts')}")
    return mr


def grade_holdover(g, d: Dut, crf_stream, mr_before: set) -> set:
    """1 s without CRF PDUs: holdover, then the clock again. Returns the mr it sends."""
    v0 = d.view()
    locks, starts, restarts = domain_counts(d.c), v0.get("talker_starts"), int(v0.get("clock_restarts", "-1"))
    d.talker.fault([(crf_stream, "skip", 500)])
    time.sleep(0.6)
    v = d.view()
    unlocked = domain_counts(d.c)
    g.check("holdover: the CLOCK_DOMAIN unlocks, the media clock not locked",
            v.get("clock_locked") == "0" and None not in unlocked + locks and unlocked[1] == locks[1] + 1,
            f"{v.get('clock_locked')}, {locks} -> {unlocked}")
    aaf, _ = d.pdus(0.3)
    a = steps(aaf, 1 << 32)
    g.check("holdover: the stamps still step by 125 012.5 ns, the talker not started over",
            bool(a) and abs(mean(a) - SLOW_SLOT_NS) < 0.5 and d.view().get("talker_starts") == starts,
            f"{mean(a):.3f} over {len(a)}, starts {starts} -> {d.view().get('talker_starts')}")
    time.sleep(0.4 + SETTLE_S)
    check_followed(g, d, "the CRF back", 1)
    # past MEDIA_CLOCK_LOSS_NS the holdover is gPTP's own grid, on which the slow stream may jump (unlocked
    # meanwhile); on the CRF again, it lands on the media clock
    x = d.lock0()
    g.check("the CRF back: STREAM_INPUT 0 locked (MEDIA_LOCKED = MEDIA_UNLOCKED + 1)", locked(x), str(x))
    relocked = domain_counts(d.c)
    aaf, _ = d.pdus(0.5)
    mr = mr_of(aaf)
    again = int(d.view().get("clock_restarts", "-1"))
    g.check("the CRF back: locked again (LOCKED + 1); the holdover a media clock restart (lost for "
            "MEDIA_CLOCK_LOSS_NS) and the new run another, so mr toggled twice, back where it was",
            None not in relocked + unlocked and relocked[0] == unlocked[0] + 1 and restarts >= 0
            and again == restarts + 2 and len(mr) == 1 and mr == mr_before,
            f"{unlocked} -> {relocked}, restarts {restarts} -> {again}, mr {mr_before} -> {mr}")
    return mr


def grade_aaf(g, d: Dut) -> set:
    """CLOCK_SOURCE 2, the AAF input 0: followed. Returns the mr it sends."""
    locks = domain_counts(d.c)
    g.check("SET_CLOCK_SOURCE CLOCK_DOMAIN 0 to 2, the AAF input 0: SUCCESS", set_source(d.c, 2) == aecp.SUCCESS)
    time.sleep(SETTLE_S)
    now = domain_counts(d.c)
    g.check("AAF: SET_CLOCK_SOURCE from the CRF input to the AAF input 0, both locked: CLOCK_DOMAIN LOCKED and "
            "UNLOCKED unchanged, no transient unlock", None not in now + locks and now == locks, f"{locks} -> {now}")
    check_followed(g, d, "AAF", 2)
    aaf, crf = d.pdus(1.5)
    check_steps(g, "AAF: the DUT's streams on the AAF input's clock", aaf, crf, SLOW_SLOT_NS, SLOW_CRF_NS, exact=False)
    j0, x0 = d.jumps(), d.lock0()
    time.sleep(3.0)
    g.check("AAF: the listener lands on the media clock's frames, no jump in 3 s", d.jumps() == j0,
            f"{j0} -> {d.jumps()}")
    check_locked(g, d, "AAF, 3 s, the source followed", x0)
    return mr_of(aaf)


def grade_aaf_holdover(g, d: Dut, a, eid: int, wire) -> set:
    """CLOCK_SOURCE 2, the AAF input 0 disconnected: held over (Milan v1.2 5.3.11.2, Annex B.1). UNBIND_RX for 2 s
    and BIND_RX again: the CLOCK_DOMAIN stays locked throughout, no restart. UNBIND_RX for 7 s: unlocked once the
    holdover (MEDIA_CLOCK_LOSS_NS + MEDIA_CLOCK_HOLDOVER_NS, 5.5 s) expires, and locked again after BIND_RX.
    Returns the mr it sends."""
    locks, restarts = domain_counts(d.c), int(d.view().get("clock_restarts", "-1"))
    aecp.unbind(g, wire, eid, 0, 0)
    time.sleep(1.0)
    mid, held = domain_counts(d.c), d.view().get("clock_locked")
    time.sleep(1.0)
    aecp.bind(g, c=d.c, wire=wire, eid=eid, a=a, luid=0, tuid=0, stream=aecp.TALKER_STREAM_AAF)
    time.sleep(SETTLE_S)
    now, again = domain_counts(d.c), int(d.view().get("clock_restarts", "-1"))
    g.check("AAF source disconnected 2 s and connected again: CLOCK_DOMAIN LOCKED and UNLOCKED unchanged (held "
            "over, the media block's clock locked meanwhile), no media clock restart",
            None not in locks + mid + now and mid == locks and now == locks and held == "1" and again == restarts,
            f"{locks} -> {mid} (clock_locked {held}) -> {now}, restarts {restarts} -> {again}")
    aecp.unbind(g, wire, eid, 0, 0)
    time.sleep(4.5)
    before = domain_counts(d.c)
    time.sleep(2.5)
    expired = domain_counts(d.c)
    g.check("AAF source disconnected 7 s: locked for 4.5 s, then UNLOCKED + 1 once the 5.5 s holdover expired",
            None not in before + expired and before == locks and expired == (locks[0], locks[1] + 1),
            f"{locks} -> 4.5 s {before} -> 7 s {expired}")
    aecp.bind(g, c=d.c, wire=wire, eid=eid, a=a, luid=0, tuid=0, stream=aecp.TALKER_STREAM_AAF)
    time.sleep(SETTLE_S)
    back = domain_counts(d.c)
    g.check("AAF source connected again: LOCKED + 1, LOCKED = UNLOCKED + 1",
            None not in back + expired and back == (expired[0] + 1, expired[1]) and back[0] == back[1] + 1,
            f"{expired} -> {back}")
    aaf, _ = d.pdus(0.5)
    return mr_of(aaf)


def grade_back(g, d: Dut, mr_before: set) -> None:
    g.check("SET_CLOCK_SOURCE CLOCK_DOMAIN 0 to 0, INTERNAL: SUCCESS", set_source(d.c, 0) == aecp.SUCCESS)
    time.sleep(SETTLE_S)
    aaf, crf = d.pdus(1.5)
    check_steps(g, "internal again", aaf, crf, SLOT_NS, CRF_NS, exact=True)
    v = d.view()
    mr = mr_of(aaf)
    g.check("internal again: the media block's clock source 0, locked, mr toggled",
            (v.get("clock_source"), v.get("clock_locked")) == ("0", "1") and len(mr) == 1 and mr != mr_before,
            f"{v.get('clock_source')} {v.get('clock_locked')}, mr {mr_before} -> {mr}")


def start(a, dut_mac: bytes):
    """milan-ctrld, a fake flexptpd, the controller and milan-mediad; the processes and the flexptpd."""
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    gptp_name = f"flexptpd-clk-{os.getpid()}"
    ptp = aecp.Flexptpd(gptp_name, eid)
    logs = [open(os.path.join(a.tmp, n), "w") for n in ("ctrld-clk.log", "mediad-clk.log")]
    ctrld = subprocess.Popen([os.path.join(a.build, "milan-ctrld"), "-i", a.dut, "-e", a.entity, "-g", gptp_name,
                              "-d", a.shm, "-m", a.media, "-N", "none", "-n", "-v"], stdout=logs[0], stderr=logs[0])
    wire = peer.Wire(a.peer, dut_mac)
    wire.control_only()
    c = aecp.Controller(wire, dut_mac, eid, (peer.CONTROLLER,))
    wire.wait(lambda f: peer.is_sub(peer.SUB_ADP, peer.ADP_AVAILABLE)(f), 7.0)
    mediad = subprocess.Popen([os.path.join(a.build, "milan-mediad"), "-i", a.dut, "-r", "talker,crfout,listener,crf",
                               "-S", "0", "-P", "0", "-o", str(counters.PTO_NS), "-e", str(counters.EARLY_NS), "-Q", "20000000",
                               "-T", str(counters.INTERRUPT_NS), "-d", a.shm, "-m", a.media],
                              stdout=logs[1], stderr=logs[1])
    return eid, ptp, wire, c, [ctrld, mediad], logs


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--build", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    a.dp = os.path.join(a.build, "milan-dp")
    a.shm, a.media = f"/milan-dp-clk-{os.getpid()}", f"/milan-media-clk-{os.getpid()}"
    g = peer.Grader()
    dut_mac = interface_mac(a.dut)
    eid, ptp, wire, c, procs, logs = start(a, dut_mac)
    aaf = counters.Stream(aecp.TALKER_STREAM_AAF, peer.PEER_STREAM_DMAC + 0)
    crf = counters.Stream(aecp.TALKER_STREAM_CRF, peer.PEER_STREAM_DMAC + 1)
    talker = None
    try:
        time.sleep(1.0)
        talker = counters.Talker(a.peer, aaf, crf, slow_ppm=SLOW_PPM)
        aecp.bind(g, c, wire, eid, a, 0, 0, aecp.TALKER_STREAM_AAF)
        aecp.bind(g, c, wire, eid, a, 1, 1, aecp.TALKER_STREAM_CRF)
        time.sleep(3.0)
        d = Dut(a, c, dut_mac, talker)
        mr = grade_internal(g, d)
        mr = grade_crf(g, d, mr)
        mr = grade_holdover(g, d, crf, mr)
        mr = grade_aaf(g, d)
        mr = grade_aaf_holdover(g, d, a, eid, wire)
        grade_back(g, d, mr)
    finally:
        if talker is not None:
            talker.close()
        for p in procs:
            p.terminate()
            try:
                wait_exit(p, 5)
            except subprocess.TimeoutExpired:
                p.kill()
        for f in logs:
            f.close()
        for x in (c, wire):
            x.stop = True
        ptp.close()
        for name in (a.shm, a.media):
            try:
                os.unlink("/dev/shm" + name)
            except OSError:
                pass
    if g.failed:
        for n in ("ctrld-clk.log", "mediad-clk.log"):
            print(f"--- {n}\n" + Path(a.tmp, n).read_text()[-2000:])
    print(f"clock: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
