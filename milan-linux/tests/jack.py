#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""The SK-AM62B-P1's headphone jack, graded on a running bridge (run-netns-jack.sh).

Bridge B runs the SK model, whose STREAM_PORT_INPUT 3 has the jack's two
AUDIO_CLUSTERs, "Jack Out L" and "Jack Out R", after the eight of its run
(clusters 8 and 9 of the port), and milan-mediad -j sim:PPM+US:WAV: a
simulated codec whose crystal runs PPM off gPTP and whose path holds US
microseconds past its buffer, recording what the rate converter gives it.
Bridge A sends the counting ramp of a simulated USB host, USB channel c of
frame n carrying n * 32 + c, as four 8-channel streams bound to B's inputs.

1. The model's default map leaves the jack unmapped: GET_AUDIO_MAP of port 3
   names no cluster past 7, and the jack plays silence.
2. ADD_AUDIO_MAPPINGS on port 3 (IEEE 1722.1-2021 7.4.45, Milan v1.2 5.4.2.26):
   stream 0 channel 2 into cluster 8 (Jack Out L), stream 1 channel 5 into
   cluster 9 (Jack Out R): any input's stream may feed the port's clusters
   (7.2.19, 5.3.10.1). Cluster 12 is past the port's 12 clusters (10 and 11
   are the loopback's), and port 0 has no cluster 10: both BAD_ARGUMENTS.
3. The jack plays the two channels from the next PDU on: R - L stays 11
   (USB channel 13 - USB channel 2), and L climbs by 32 a frame, never a frame
   skipped or played twice; over the last seconds, the codec's frames carry
   the media clock's at 1 / (1 + PPM) each, and the playout's servo has
   settled the converter's pitch on 1e6 / (1 + PPM): the crystal's drift
   absorbed, none of it lost or repeated. The codec path's fixed latency is
   not a presentation error, not a jump: the jack's playout keeps its first
   placement, and milan-mediad logs the latency it measured after it: the
   simulated path's and the rate converter's 16-frame hold (0.33 ms), within
   0.6 ms of the path's.
4. REMOVE_AUDIO_MAPPINGS: the jack is silent again.
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import struct
import sys
import time
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import aecp  # noqa: E402
import peer  # noqa: E402

RATE = 48000
JACK_PORT = 3
RUN = 8                                 # the port's clusters before the jack's
ROWS = [(0, 2, RUN + 0, 0), (1, 5, RUN + 1, 0)]
L_USB, R_USB = 0 * 8 + 2, 1 * 8 + 5     # the USB channels of the rows' stream channels
SETTLE_S = 25                           # the servo's lock (about 10 s) and the measured stretch
MEASURE_S = 8                           # the last seconds the drift is measured over
TRANSIENT = 64                          # frames of the converter's start (ASRC_TAPS and more)


def frames_of(wav: str) -> int:
    """Frames the codec has recorded by now: its file, 44 octets of header then 2 x 4 octets a frame."""
    try:
        return max(0, (os.path.getsize(wav) - 44) // 8)
    except OSError:
        return 0


def load(wav: str) -> tuple[array, array]:
    data = Path(wav).read_bytes()
    channels, bits = struct.unpack_from("<H", data, 22)[0], struct.unpack_from("<H", data, 34)[0]
    if (channels, bits) != (2, 32):
        raise ValueError(f"{wav}: {channels} channels of {bits} bits, not 2 of 32")
    s = array("i", data[44:44 + (len(data) - 44) // 8 * 8])
    if sys.byteorder == "big":
        s.byteswap()
    return s[0::2], s[1::2]


def port_map(ctl, port: int) -> list | None:
    """GET_AUDIO_MAP of every page of a STREAM_PORT_INPUT's map (IEEE 1722.1-2021 7.4.44): its mappings, None
    unless each page answers SUCCESS."""
    rows, page, pages = [], 0, 1
    while page < pages:
        r, _ = ctl.command(aecp.GET_AUDIO_MAP, struct.pack(">HHHH", aecp.D_STREAM_PORT_INPUT, port, page, 0))
        if r is None or r["status"] != aecp.SUCCESS:
            return None
        p = r["payload"]
        pages = aecp.u16(p, 6)
        rows += [struct.unpack_from(">HHHH", p, 12 + 8 * k) for k in range(aecp.u16(p, 8))]
        page += 1
    return rows


def jack_lines(log: str) -> list:
    return [x for x in Path(log).read_text(errors="replace").splitlines() if "jack active" in x]


def graded(g, left: array, right: array, lo: int, hi: int, ppm: float, lines: list, log_path: str,
           latency_us: str) -> None:
    """Section 3's checks on the codec's recording, frames lo..hi-1 with the two rows mapped: the channels each
    in its place, every frame, the crystal's drift absorbed, the servo locked, the placement kept and the latency
    the playout measured after it."""
    diff = [right[i] - left[i] for i in range(lo, hi)]
    bad_diff = [i for i, d in enumerate(diff) if abs(d - (R_USB - L_USB)) > 1]
    g.check(f"3 R - L = {R_USB - L_USB} on every frame (each its own stream's channel)",
            hi - lo > 10 * RATE and not bad_diff,
            f"{hi - lo} frames, {len(bad_diff)} off" + (f", first at {lo + bad_diff[0]}: {diff[bad_diff[0]]}"
                                                         if bad_diff else ""))
    steps = [(left[i + 1] - left[i]) & 0xFFFFFFFF for i in range(lo, hi - 1)]
    bad_steps = [i for i, s in enumerate(steps) if not 31 <= s <= 33]
    g.check("3 L climbs 32 a frame: no frame skipped or repeated, no glitch", not bad_steps,
            f"{len(bad_steps)} off" + (f", first at {lo + bad_steps[0]}: {steps[bad_steps[0]]}" if bad_steps
                                       else ""))
    s0 = hi - MEASURE_S * RATE
    # a recording too short to measure (a jack that never played on) fails the check, not the grader
    ratio = ((left[hi - 1] - left[s0]) & 0xFFFFFFFF) / (hi - 1 - s0) / 32.0 if s0 >= lo else 0.0
    measured = (1.0 / ratio - 1.0) * 1e6 if ratio else float("nan")
    g.check(f"3 the codec, {ppm:+g} ppm off gPTP, takes the media clock's frames at 1 / (1 + PPM) each, "
            f"over the last {MEASURE_S} s", abs(measured - ppm) < 5.0, f"{measured:+.2f} ppm")
    locked = [x for x in lines if "locked" in x]
    m = re.search(r"pitch (\d+)", locked[-1]) if locked else None
    want = 1e6 / (1.0 + ppm * 1e-6)
    # one sample of the servo's pitch, which wanders some tens of ppm on a loaded host: the slope above is the
    # measurement, this the servo's state, nearer the crystal's offset than no correction at all
    tolerance = max(40.0, abs(want - 1e6) / 2)
    g.check("3 the jack's servo locked, its pitch the crystal's offset", m is not None
            and abs(int(m.group(1)) - want) <= tolerance, f"{locked[-1] if locked else 'no locked report'}; "
            f"want {want:.0f} +- {tolerance:.0f}")
    held = [re.search(r"placements (\d+) jumps (\d+)", x) for x in lines]
    g.check("3 the jack's playout kept its placement: no jump since it first reported active",
            bool(held) and all(held) and held[-1].group(2) == held[0].group(2),
            lines[-1] if lines else "no 'jack active' report")
    log = Path(log_path).read_text(errors="replace")
    measured = [int(x) for x in re.findall(r"jack latency (-?\d+) us measured after placement", log)]
    g.check(f"3 the jack's playout logged the latency it measured after its placement, {latency_us} us simulated",
            bool(measured) and all(0 <= x - int(latency_us) < 600 for x in measured),
            f"{measured} us" if measured else "no 'jack latency' line")


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--b-mac", "--wav", "--log", "--mediad-b", "--ppm", "--latency-us"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    ppm = float(a.ppm)
    g = peer.Grader()
    mac = bytes.fromhex(a.b_mac.replace(":", ""))
    wire = peer.Wire("veth0", mac)
    wire.control_only()
    ctl = aecp.Controller(wire, mac, peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:]), (peer.CONTROLLER,))
    try:
        rows = port_map(ctl, JACK_PORT)
        g.check("1 the default map of STREAM_PORT_INPUT 3: its run's 8 clusters, the jack's unmapped",
                rows is not None and sorted(r[2] for r in rows) == list(range(RUN)), str(rows))
        time.sleep(2)
        mark_add = frames_of(a.wav)
        g.check("1 the jack plays before any mapping (its playout runs with the inputs)", mark_add > RATE,
                f"{mark_add} frames")

        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_INPUT, JACK_PORT, [(0, 0, RUN + 4, 0)])
        g.check("2 ADD_AUDIO_MAPPINGS onto cluster 12 of port 3, past its 12 clusters: BAD_ARGUMENTS",
                st == aecp.BAD_ARGUMENTS, str(st))
        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_INPUT, 0, [(0, 0, RUN + 2, 0)])
        g.check("2 ADD_AUDIO_MAPPINGS onto cluster 10 of port 0, which has 10: BAD_ARGUMENTS",
                st == aecp.BAD_ARGUMENTS, str(st))
        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_INPUT, JACK_PORT, ROWS)
        rows = port_map(ctl, JACK_PORT)
        g.check("2 ADD_AUDIO_MAPPINGS of stream 0 channel 2 into Jack Out L and stream 1 channel 5 into "
                "Jack Out R: SUCCESS, and read back", st == aecp.SUCCESS and rows is not None
                and all(r in rows for r in ROWS), f"{st} {rows}")

        time.sleep(SETTLE_S)
        mark_remove = frames_of(a.wav)
        st = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_INPUT, JACK_PORT, ROWS)
        g.check("4 REMOVE_AUDIO_MAPPINGS of the two rows: SUCCESS", st == aecp.SUCCESS, str(st))
        time.sleep(1.5)
        mark_silent = frames_of(a.wav)
        time.sleep(1.5)
    finally:
        ctl.stop = wire.stop = True

    # the codec's file is complete once milan-mediad has stopped
    lines = jack_lines(a.log)
    os.kill(int(a.mediad_b), signal.SIGTERM)
    for _ in range(100):
        try:
            os.kill(int(a.mediad_b), 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    left, right = load(a.wav)
    n = len(left)

    first = next((i for i in range(n) if left[i] or right[i]), n)
    g.check("1 the jack silent until the mapping: no sample before it", first >= mark_add,
            f"first sound at frame {first}, the mapping at {mark_add} or later")
    g.check("3 the jack sounds within 0.5 s of the mapping", first < mark_add + RATE // 2,
            f"frame {first} against {mark_add}")
    graded(g, left, right, first + TRANSIENT, min(mark_remove, n), ppm, lines, a.log, a.latency_us)
    after = [i for i in range(min(mark_silent, n), n) if left[i] or right[i]]
    g.check("4 the jack silent again after REMOVE_AUDIO_MAPPINGS", mark_silent < n and not after,
            f"{n - mark_silent} frames from {mark_silent}, {len(after)} not silent")
    print(f"jack: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
