#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""tu.py - the talker's tu across a grandmaster change and a step of the PHC (IEEE 1722-2016 4.4.4.7, Milan v1.2
4.3.5.2).

run-netns-tu.sh starts this inside a network namespace. It plays flexptpd (a
status block, peer.py's), starts milan-ctrld and milan-mediad's talker on the
DUT end of the veth pair, and reads the PDUs they send on the other end:

  steady    once gPTP has been stable for longer than the 2 s hold, every
            AAF and CRF PDU has tu clear
  change    the status block names another grandmaster: every output's
            PDUs carry tu for 0.25 s (Milan v1.2 Annex B.1.1), in one run,
            the streams running on (no STREAM_START or STREAM_STOP)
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


def tu_bits(ifname: str, talker_mac: bytes, seconds: float) -> dict:
    """For each stream ID the talker sends, the set of tu values its AAF and CRF PDUs carried for `seconds`."""
    seen: dict = {}
    for pdu in peer.avtpdus(ifname, talker_mac, seconds):
        if pdu[0] in TU_OCTET:
            seen.setdefault(struct.unpack_from(">Q", pdu, 4)[0], set()).add(pdu[TU_OCTET[pdu[0]]] & 0x01)
    return seen


def sent_for(ifname: str, talker_mac: bytes, seconds: float, out: list) -> None:
    """Each AAF and CRF PDU the talker sends for `seconds`, as (stream ID, tu, the time it was sent for, gPTP's
    low 32 bits): its presentation time less the PTO and the fixed delay."""
    for pdu in peer.avtpdus(ifname, talker_mac, seconds):
        if pdu[0] == AAF_SUBTYPE and len(pdu) >= 16:
            presented = struct.unpack_from(">I", pdu, 12)[0]
        elif pdu[0] == CRF_SUBTYPE and len(pdu) >= 28:
            presented = struct.unpack_from(">Q", pdu, 20)[0]       # its first timestamp (IEEE 1722-2016 10.4)
        else:
            continue
        out.append((struct.unpack_from(">Q", pdu, 4)[0], pdu[TU_OCTET[pdu[0]]] & 0x01,
                    (presented - PTO_NS - FIXED_NS) & 0xFFFFFFFF))


def since(t32: int, at: int) -> int:
    """`t32`, a gPTP time's low 32 bits, less the gPTP time `at`, in ns."""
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


def start_bridge(a, gptp: str, dp: str, block: str, log, mediad_args: tuple = ()) -> list:
    """milan-ctrld and milan-mediad's talkers on the DUT end, milan-mediad with `mediad_args` too. -n: a direct
    link, so every output with a MAAP address streams; a 50 ms PTO absorbs the host's stalls."""
    ctrld = [f"{a.build}/milan-ctrld", "-i", a.dut, "-e", a.entity, "-g", gptp, "-n", "-d", dp, "-m", block,
             "-N", "none"]
    mediad = [f"{a.build}/milan-mediad", "-i", a.dut, "-r", "talker,crfout", "-c", "32", "-t", "8,8,8,8", "-S", "80",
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
    """The steady, change, settled, live and counted steps of the module's docstring."""
    current = {}
    for _ in range(150):
        current = view()
        if current.get("talker3_active") == "1" and current.get("crftx_active") == "1":
            break
        time.sleep(0.1)
    if not g.check("the four AAF talkers and the CRF talker stream", current.get("talker3_active") == "1"
                   and current.get("crftx_active") == "1", str(starts(current))):
        return
    time.sleep(3.0)                    # past the hold after the first grandmaster
    check_tu(g, "gPTP stable: every output's PDUs carry tu clear", tu_bits(a.peer, dut_mac, 0.3), 0)
    before = view()
    pdus: list = []
    rec = threading.Thread(target=sent_for, args=(a.peer, dut_mac, 1.2, pdus))
    rec.start()
    time.sleep(0.2)
    ptp.gm = peer.GM_B
    rec.join()
    runs = tu_runs(pdus)
    g.check("after a grandmaster change: every output's PDUs carry tu for 0.25 s, in one run (IEEE 1722-2016 "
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
        procs = start_bridge(a, gptp, dp, block, log)
        try:
            grade(g, a, ptp, dut_mac, functools.partial(peer.milan_dp, f"{a.build}/milan-dp", dp, block))
        finally:
            stop_bridge(procs, dp, block)
            ptp.close()
    if g.failed:
        print(log_path.read_text()[-3000:], end="")
    print(f"tu: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
