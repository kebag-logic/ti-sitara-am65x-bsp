#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""tu.py - the talker's tu at its first start, across a grandmaster handover, a step of the PHC, a grandmaster
lost and found again, a first grandmaster, outputs that stop and start again, with the talker's thread stopped
and running on, and with no flexptpd block (IEEE 1722-2016 4.4.4.7, Milan v1.2 4.3.5.2).

run-netns-tu.sh starts this inside a network namespace. It plays flexptpd (a
status block, peer.py's), starts milan-ctrld and milan-mediad's talker on the
DUT end of the veth pair, and reads the PDUs they send on the other end:

  first     the talker's first start under a steady grandmaster: every
            output's PDUs carry tu clear, from their first, as before; the
            first read only records the grandmaster
  steady    once gPTP has been stable for longer than the 2 s hold, every
            AAF and CRF PDU has tu clear
  change    the status block names another grandmaster, a clean handover:
            every output's PDUs carry tu for 0.25 s (Milan v1.2 Annex B.1.1),
            in one run, the streams running on (no STREAM_START or
            STREAM_STOP)
  settled   1 s after the change, every PDU has tu clear again
  counted   each output's TIMESTAMP_UNCERTAIN (Milan v1.2 Table 5.4) counted
            each class A observation interval, 125 us (the owner's
            definition, 11-30 11:31), of its 0.25 s of tu: about 2 000 for an
            AAF output, a PDU every 125 us, and 125 for the CRF output
  step      flexptpd counts a step of the PHC mid-stream: every PDU of every
            output sent for a slot after it carries tu, from the next slot
            on, and still 1.4 s after it: a step keeps the 2 s hold; 2.4 s
            after it tu is clear again. The block
            is flexptpd's own name for it, flexptpd.<interface>, which
            milan-mediad follows by default, as on the board
  lost      the grandmaster lost, the block naming this system's own
            identity, as flexptpd does when it may be grandmaster: tu still
            set 1.4 s after, clear 2.4 s after
  found     a grandmaster again, from none: the same 2 s
  zero      none named at all, the block's own identity 0 too, so that
            milan-ctrld names 0, then a first grandmaster from it: 2 s each
  restart   the outputs stopped by a 1 s link loss, the talker's thread
            with them. Under the same grandmaster they start again with tu
            clear, also when the block named this system's own identity
            while they were stopped, the thread seeing neither change; with
            another named, their PDUs carry tu from the first, in one run of
            0.25 s
  running   the same loss through own and back with milan-mediad's thread
            kept running (-U), as on the board: it runs on with no output
            and sees both changes, so the outputs start again inside the 2 s
            hold of the return, tu from their first until 2 s after it
  no block  milan-mediad started again with -g none: tu clear at its first
            start; at a grandmaster change tu for 2 s, nothing telling a clean
            handover

usage (inside the namespace): tu.py --dut veth0 --peer veth1 --build DIR --entity FILE --tmp DIR
"""

from __future__ import annotations

import argparse
import functools
import os
import socket
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import peer  # noqa: E402

AAF_SUBTYPE, CRF_SUBTYPE = 0x02, 0x04
# the octet whose bit 0 is tu: AAF's fourth (IEEE 1722-2016 7.2), CRF's second (10.4)
TU_OCTET = {AAF_SUBTYPE: 3, CRF_SUBTYPE: 1}
OUTPUTS = 5                              # four AAF outputs and the CRF output
TIMESTAMP_UNCERTAIN = 3                  # STREAM_OUTPUT quadlet (media.h MILAN_SO_TIMESTAMP_UNCERTAIN)
PTO_NS = 50_000_000                      # start_bridge's -o
FIXED_NS = 125_000                       # milan-mediad's -F default: a PDU's presentation time is the time it is
                                         # sent for, plus this, plus the PTO
MODEL_NS = 50_000                        # the time model's error, by which a slot's time can be off (gptp_time.h)
GAP_NS = 300_000_000                     # an output that stops sends nothing for longer than this
DOWN_S = 1.0                             # the link loss that stops the outputs
FIRST_S = 6.0                            # recorded from a bridge's start: its outputs start and stream
BACK_S = 1.0                             # the grandmaster back this long after the link, before the outputs
                                         # start again (MAAP's probes take 1.8 s)
# milan-mediad as milan-bridge.sh runs it, the talker's thread running on while no output streams (-U), with the
# listener and so the stream-port loopback, sized as run-netns-loopback-map.sh does
LOOPBACK_ARGS = ("-l", "8,8,8,8", "-U", "-M", "2400", "-e", "200000000", "-Q", "20000000", "-T", "100000000")
FLAP_S = 7.0                             # recorded across a link loss: the outputs stop, start again, their tu
ACTIVE = ("talker_active", "talker1_active", "talker2_active", "talker3_active", "crftx_active")


def tu_bits(ifname: str, talker_mac: bytes, seconds: float) -> dict:
    """For each stream ID the talker sends, the set of tu values its AAF and CRF PDUs carried for `seconds`."""
    seen: dict = {}
    for pdu in peer.avtpdus(ifname, talker_mac, seconds):
        if pdu[0] in TU_OCTET:
            seen.setdefault(struct.unpack_from(">Q", pdu, 4)[0], set()).add(pdu[TU_OCTET[pdu[0]]] & 0x01)
    return seen


def sent_for(ifname: str, talker_mac: bytes, seconds: float, out: list) -> None:
    """Each AAF and CRF PDU the talker sends for `seconds`, as (stream ID, tu, the time it was sent for): its
    presentation time less the PTO and the fixed delay. A PDU carries that time's low 32 bits; the rest is the
    arrival's, on gPTP time, here CLOCK_TAI (no PHC on a veth), a PDU arriving well within 2 s of it."""
    for pdu in peer.avtpdus(ifname, talker_mac, seconds):
        if pdu[0] == AAF_SUBTYPE and len(pdu) >= 16:
            presented = struct.unpack_from(">I", pdu, 12)[0]
        elif pdu[0] == CRF_SUBTYPE and len(pdu) >= 28:
            presented = struct.unpack_from(">Q", pdu, 20)[0]       # its first timestamp (IEEE 1722-2016 10.4)
        else:
            continue
        arrival = time.clock_gettime_ns(time.CLOCK_TAI)
        out.append((struct.unpack_from(">Q", pdu, 4)[0], pdu[TU_OCTET[pdu[0]]] & 0x01,
                    arrival + since((presented - PTO_NS - FIXED_NS) & 0xFFFFFFFF, arrival)))


def since(t32: int, at: int) -> int:
    """`t32`, a gPTP time or its low 32 bits, less the gPTP time `at`, in ns, within 2 s of it."""
    d = (t32 - at) & 0xFFFFFFFF
    return d - (1 << 32) if d & 0x80000000 else d


def tu_runs(pdus: list) -> dict:
    """For each stream ID in `pdus` (sent_for's), the runs of PDUs with tu set and the time from the first such PDU
    to the last, in s."""
    out = {}
    for sid in {p[0] for p in pdus}:
        bits = [(t, tu) for s, tu, t in pdus if s == sid]
        on = [t for t, tu in bits if tu]
        runs = sum(1 for (_, x), (_, y) in zip([(0, 0)] + bits, bits) if y and not x)
        out[sid] = (runs, since(on[-1], on[0]) / 1e9 if on else 0.0)
    return out


def from_start(pdus: list) -> dict:
    """For each stream ID in `pdus` (sent_for's), what it sent from its last start, after its last silence longer
    than GAP_NS: each PDU as (its place in `pdus`, tu, the time it was sent for)."""
    out: dict = {}
    for i, (sid, tu, t) in enumerate(pdus):
        run = out.setdefault(sid, [])
        if run and t - run[-1][2] > GAP_NS:
            run.clear()
        run.append((i, tu, t))
    return out


def check_start(g, name: str, pdus: list, low: float, high: float, since_t: int | None = None) -> None:
    """That each of the OUTPUTS' PDUs from its last start carry tu from the first, in one run, which ends `low` to
    `high` s after the gPTP time `since_t`, or the first PDU any of them sent from its start."""
    runs = from_start(pdus)
    first = since_t if since_t is not None else min(runs.values(), key=lambda r: r[0][0])[0][2] if runs else 0
    detail = {}
    for sid, r in runs.items():
        on = [t for _, tu, t in r if tu]
        n = sum(1 for x, y in zip([(0, 0, 0)] + r, r) if y[1] and not x[1])
        detail[hex(sid)] = (r[0][1], n, (on[-1] - first) / 1e9 if on else 0.0)
    g.check(name, len(detail) == OUTPUTS and all(tu == 1 and n == 1 and low <= end <= high
                                                 for tu, n, end in detail.values()),
            str({k: f"first tu {tu}, {n} run(s), ends {end:.3f} s after the reference"
                 for k, (tu, n, end) in detail.items()}))


def check_clear(g, name: str, pdus: list) -> None:
    """That each of the OUTPUTS sent PDUs in `pdus` (sent_for's), every one with tu clear."""
    with_tu = {hex(sid): sum(tu for _, tu, _ in r) for sid, r in from_start(pdus).items()}
    g.check(name, len(with_tu) == OUTPUTS and not any(with_tu.values()), f"PDUs with tu: {with_tu}")


def uncertain_counts(view: dict) -> list:
    """Each output's TIMESTAMP_UNCERTAIN, as GET_COUNTERS serves it: milan-dp's milan_stream_output<k> line is
    "valid:V binds:B" then each counter, so the counter is its field 2 + TIMESTAMP_UNCERTAIN."""
    at = 2 + TIMESTAMP_UNCERTAIN
    out = []
    for k in range(OUTPUTS):
        fields = view.get(f"milan_stream_output{k}", "").split()
        out.append(int(fields[at]) if len(fields) > at else None)
    return out


def starts(view: dict) -> list:
    """Each output's STREAM_START count in a milan-dp view, the CRF output's last."""
    aaf = [view.get("talker_starts")] + [view.get(f"talker{k}_starts") for k in range(1, 4)]
    return aaf + [view.get("crftx_starts")]


def interface_mac(ifname: str) -> bytes:
    """The MAC address of `ifname`."""
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((ifname, 0))
    mac = probe.getsockname()[4]
    probe.close()
    return mac


def start_bridge(a, gptp: str, dp: str, block: str, log, mediad_args: tuple = (), roles: str = "talker,crfout") -> list:
    """milan-ctrld and milan-mediad's talkers on the DUT end, milan-mediad with `roles` and `mediad_args`. -n: a
    direct link, so every output with a MAAP address streams; a 50 ms PTO absorbs the host's stalls."""
    ctrld = [f"{a.build}/milan-ctrld", "-i", a.dut, "-e", a.entity, "-g", gptp, "-n", "-d", dp, "-m", block,
             "-N", "none"]
    mediad = [f"{a.build}/milan-mediad", "-i", a.dut, "-r", roles, "-c", "32", "-t", "8,8,8,8", "-S", "80",
              "-P", "0", "-o", "50000000", "-d", dp, "-m", block, *mediad_args]
    return [subprocess.Popen(cmd, stdout=log, stderr=log) for cmd in (ctrld, mediad)]


def stop_bridge(procs: list, dp: str, block: str) -> None:
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            wait_exit(p, 5)
        except subprocess.TimeoutExpired:
            p.kill()
    for name in (dp, block):
        try:
            os.unlink("/dev/shm" + name)
        except OSError:
            pass


def check_tu(g, name: str, bits: dict, tu: int) -> None:
    """That each of the OUTPUTS sent PDUs, every one with tu == `tu`."""
    g.check(name, len(bits) == OUTPUTS and all(v == {tu} for v in bits.values()),
            str({hex(k): v for k, v in bits.items()}))


def grade(g, a, ptp, dut_mac: bytes, view) -> None:
    """The steps of the module's docstring."""
    first = first_start(g, a, dut_mac, view)
    if first is None:
        return
    check_clear(g, "the talker's first start under a steady grandmaster: every output's PDUs carry tu clear, from "
                "their first", first)
    check_tu(g, "gPTP stable: every output's PDUs carry tu clear", tu_bits(a.peer, dut_mac, 0.3), 0)
    before = view()
    pdus: list = []
    rec = threading.Thread(target=sent_for, args=(a.peer, dut_mac, 1.2, pdus))
    rec.start()
    time.sleep(0.2)
    ptp.gm = peer.GM_B
    rec.join()
    runs = tu_runs(pdus)
    g.check("after a clean grandmaster handover: every output's PDUs carry tu for 0.25 s, in one run (IEEE 1722-2016 "
            "4.4.4.7, Milan v1.2 Annex B.1.1)", len(runs) == OUTPUTS and all(
                n == 1 and 0.22 <= span <= 0.30 for n, span in runs.values()),
            str({hex(k): f"{n} run(s), {span:.3f} s" for k, (n, span) in runs.items()}))
    check_tu(g, "1 s after the change: tu clear again", tu_bits(a.peer, dut_mac, 0.3), 0)
    time.sleep(0.6)                    # the last observation interval closed
    after = view()
    g.check("the streams ran on through the change: no STREAM_START", starts(after) == starts(before),
            f"{starts(before)} -> {starts(after)}")
    was, now = uncertain_counts(before), uncertain_counts(after)
    counted = [n - w for w, n in zip(was, now)] if None not in was + now else []
    # PDUs a second each output sends: 8000 on each AAF output, 500 on the CRF output (the last)
    rates = [8000] * (OUTPUTS - 1) + [500]
    g.check("each output's TIMESTAMP_UNCERTAIN counted each 125 us interval of its 0.25 s of tu: about 2 000 on an "
            "AAF output, 125 on the CRF output (Milan v1.2 Table 5.4, the owner's observation interval)",
            len(counted) == OUTPUTS and all(0.22 * r <= n <= 0.32 * r for n, r in zip(counted, rates)), f"{counted}")
    step(g, a, ptp, dut_mac)
    lost_and_found(g, a, ptp, dut_mac)
    restart(g, a, ptp, dut_mac, view)


def first_start(g, a, dut_mac: bytes, view) -> list | None:
    """The PDUs sent from a bridge's start for FIRST_S, once every output streams; None if one never did."""
    pdus: list = []
    rec = threading.Thread(target=sent_for, args=(a.peer, dut_mac, FIRST_S, pdus))
    rec.start()
    current = {}
    for _ in range(150):
        current = view()
        if current.get("talker3_active") == "1" and current.get("crftx_active") == "1":
            break
        time.sleep(0.1)
    rec.join()
    if not g.check("the four AAF talkers and the CRF talker stream", current.get("talker3_active") == "1"
                   and current.get("crftx_active") == "1", str(starts(current))):
        return None
    return pdus


def step(g, a, ptp, dut_mac: bytes) -> None:
    """flexptpd counts a step of the PHC mid-stream, and nothing else changes: the PDUs of each slot after it carry
    tu. gPTP time here is CLOCK_TAI (no PHC on veth, gptp_time.h), which the PDUs' times are in."""
    pdus: list = []
    rec = threading.Thread(target=sent_for, args=(a.peer, dut_mac, 1.3, pdus))
    rec.start()
    time.sleep(0.3)
    before = time.clock_gettime_ns(time.CLOCK_TAI)
    ptp.step()
    after = time.clock_gettime_ns(time.CLOCK_TAI)     # the count was 2 more by then: the step begun and done
    rec.join()
    # a slot's PDUs are sent for the time its wake was due, where the talker reads the count: a slot sent for
    # after the step read it (MODEL_NS for the time model's error)
    was: dict = {}
    late: dict = {}
    for sid, tu, t in pdus:
        if since(t, before) < -20_000_000:
            was[sid] = was.get(sid, 0) | tu
        late.setdefault(sid, [0, 0, None])
        if since(t, after) > MODEL_NS:
            late[sid][0] += 1
            late[sid][1] += tu
            if tu and late[sid][2] is None:
                late[sid][2] = since(t, after)
    g.check("before the step: every output's PDUs carry tu clear", len(was) == OUTPUTS and not any(was.values()),
            str({hex(k): v for k, v in was.items()}))
    detail = {hex(k): f"{n_tu} of {n} with tu, the first {first} ns after the step" for k, (n, n_tu, first)
              in late.items()}
    g.check("a step of the PHC flexptpd counts mid-stream: every output's PDUs sent for a slot after it carry tu, "
            "from the next slot on (IEEE 1722-2016 4.4.4.7)",
            len(late) == OUTPUTS and all(n > 0 and n_tu == n for n, n_tu, _ in late.values()), str(detail))
    check_tu(g, "1 s after the step: tu still set, a step's hold is 2 s", tu_bits(a.peer, dut_mac, 0.4), 1)
    time.sleep(1.0)
    check_tu(g, "2 s of no step later: tu clear again", tu_bits(a.peer, dut_mac, 0.3), 0)


def lost_and_found(g, a, ptp, dut_mac: bytes) -> None:
    """The grandmaster goes away, the block naming this system's own identity as the image's flexptpd does, then one
    comes back: changes to and from none, each held 2 s. Then none at all, milan-ctrld naming 0 (the block's own
    identity 0 first, so the grandmaster goes straight to 0), and a first grandmaster from it."""
    own = ptp.own
    for gm, what in ((own, "the grandmaster lost, this system its own"), (peer.GM_A, "a grandmaster again"),
                     (0, "none named, 0"), (peer.GM_A, "a first grandmaster, from 0")):
        if gm == 0:
            ptp.own = 0
        ptp.gm = gm
        time.sleep(1.1)
        check_tu(g, f"{what}: tu still set 1.4 s after, a change to or from none is held 2 s (IEEE 1722-2016 "
                 "4.4.4.7)", tu_bits(a.peer, dut_mac, 0.3), 1)
        time.sleep(1.0)
        check_tu(g, f"{what}: tu clear 2.4 s after", tu_bits(a.peer, dut_mac, 0.3), 0)
    ptp.own = own


def flap(a, ptp, dut_mac: bytes, view, gm: int, back: int | None = None) -> tuple[list, int]:
    """The PDUs sent for FLAP_S across a DOWN_S link loss of the talker's end, the block naming `gm` once the loss
    has stopped every output, and `back`, if given, BACK_S after the link returns; with the gPTP time it did."""
    pdus: list = []
    rec = threading.Thread(target=sent_for, args=(a.peer, dut_mac, FLAP_S, pdus))
    rec.start()
    time.sleep(0.5)
    subprocess.run(["ip", "link", "set", a.dut, "down"], check=True)
    down = time.monotonic()
    while any(view().get(k) == "1" for k in ACTIVE) and time.monotonic() < down + DOWN_S:
        time.sleep(0.05)
    ptp.gm = gm
    time.sleep(max(0.0, down + DOWN_S - time.monotonic()))
    subprocess.run(["ip", "link", "set", a.dut, "up"], check=True)
    back_t = 0
    if back is not None:
        time.sleep(BACK_S)
        back_t = time.clock_gettime_ns(time.CLOCK_TAI)
        ptp.gm = back
    rec.join()
    return pdus, back_t


def restart(g, a, ptp, dut_mac: bytes, view) -> None:
    """The outputs stop and start again, the talker's thread with them: the grandmaster is compared with the one
    before they stopped."""
    check_clear(g, "the outputs started again under the same grandmaster: every PDU from their start has tu clear",
                flap(a, ptp, dut_mac, view, ptp.gm)[0])
    check_clear(g, "this system its own grandmaster while the outputs were stopped, then the same one again: the "
                "thread saw neither change, every PDU from their start has tu clear",
                flap(a, ptp, dut_mac, view, ptp.own, ptp.gm)[0])
    check_start(g, "another grandmaster named while the outputs were stopped: every output's PDUs carry tu from "
                "their first, in one run of 0.25 s, a clean handover", flap(a, ptp, dut_mac, view, peer.GM_B)[0],
                0.22, 0.30)


def running(g, a, ptp, dut_mac: bytes, view) -> None:
    """milan-mediad with -U, which keeps the talker's thread running while no output streams, as on the board:
    through a link loss it reads the block, so it sees this system its own grandmaster and the
    grandmaster back, each change held 2 s, and the outputs start again inside the hold of the return."""
    if first_start(g, a, dut_mac, view) is None:
        return
    pdus, back_t = flap(a, ptp, dut_mac, view, ptp.own, ptp.gm)
    check_start(g, "the thread running on, this system its own grandmaster while the outputs were stopped, then the "
                "same one again: every output's PDUs carry tu from their first, in one run, until 2 s after the "
                "return (IEEE 1722-2016 4.4.4.7)", pdus, 1.8, 2.3, back_t)


def no_block(g, a, ptp, dut_mac: bytes, view) -> None:
    """milan-mediad with -g none: no flexptpd block to tell a clean handover by, so every grandmaster change, which
    milan-ctrld still reads, is held as long as a step."""
    first = first_start(g, a, dut_mac, view)
    if first is None:
        return
    check_clear(g, "no block, the talker's first start: every output's PDUs carry tu clear, from their first", first)
    ptp.gm = peer.GM_A if ptp.gm != peer.GM_A else peer.GM_B
    time.sleep(1.1)
    check_tu(g, "no block, a grandmaster change: tu still set 1.4 s after, held 2 s", tu_bits(a.peer, dut_mac,
             0.3), 1)
    time.sleep(1.0)
    check_tu(g, "no block: tu clear 2.4 s after the change", tu_bits(a.peer, dut_mac, 0.3), 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--build", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    dut_mac = interface_mac(a.dut)
    pid = os.getpid()
    gptp, dp, block = f"flexptpd.{a.dut}", f"/milan-dp-tu-{pid}", f"/milan-media-tu-{pid}"
    log_path = Path(a.tmp) / "tu.log"
    ptp = peer.FakeFlexptpd(gptp, peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:]))
    with open(log_path, "w") as log:
        view = functools.partial(peer.milan_dp, f"{a.build}/milan-dp", dp, block)
        try:
            procs = start_bridge(a, gptp, dp, block, log)
            try:
                grade(g, a, ptp, dut_mac, view)
            finally:
                stop_bridge(procs, dp, block)
            procs = start_bridge(a, gptp, dp, block, log, LOOPBACK_ARGS, "talker,listener,crfout")
            try:
                running(g, a, ptp, dut_mac, view)
            finally:
                stop_bridge(procs, dp, block)
            procs = start_bridge(a, gptp, dp, block, log, ("-g", "none"))
            try:
                no_block(g, a, ptp, dut_mac, view)
            finally:
                stop_bridge(procs, dp, block)
        finally:
            ptp.close()
    if g.failed:
        print(log_path.read_text()[-3000:], end="")
    print(f"tu: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
