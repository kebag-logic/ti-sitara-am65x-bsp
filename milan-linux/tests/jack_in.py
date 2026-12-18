#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""The SK-AM62B-P1's microphone, "Jack In", graded on a running bridge (run-netns-jack-in.sh).

Bridge A runs the SK model, whose STREAM_PORT_OUTPUT 3 has the microphone's
AUDIO_CLUSTER after the eight of its run (cluster 8 of the port; the
stream-port loopback's two follow it, clusters 9 and 10), and
milan-mediad -j sim:PPM: a simulated codec whose crystal runs PPM off gPTP,
capturing a ramp of 32 a frame on its left channel. A's simulated USB host
plays the counting ramp, USB channel c of frame n carrying n * 32 + c, as four
8-channel streams, bound to bridge B, which records its 32 USB channels.
Stream 3 channel 0 reaches B's USB channel 25 (index 24).

1. The default map of STREAM_PORT_OUTPUT 3 (IEEE 1722.1-2021 7.4.44): its
   run's 8 clusters, the microphone unmapped. With stream 3 channel 1 freed,
   ADD_AUDIO_MAPPINGS of cluster 11 into it, past the port's 11 clusters:
   BAD_ARGUMENTS and the map unchanged; of cluster 10, the port's last:
   SUCCESS; then the default row back. Cluster 10 on port 0, which has 10:
   BAD_ARGUMENTS (Milan v1.2 5.4.2.27).
2. REMOVE_AUDIO_MAPPINGS of stream 3 channel 0's row (7.4.46, 5.4.2.28): that
   channel is silent (5.3.9.1: a channel no row names carries silence).
3. ADD_AUDIO_MAPPINGS of cluster 8 (Jack In) into stream 3 channel 0 (7.4.45):
   it carries the microphone from within 0.5 s, every step 32 x (1 + PPM) of
   the media clock's frames within the converter's error, none skipped or
   repeated, its slope the crystal's over the last seconds; the stream's other
   channels the host's ramp bit for bit all along.
4. REMOVE_AUDIO_MAPPINGS of the microphone's row: silent again.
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
CH = 32
PORT = 3
RUN = 8
STREAM_ROW = (3, 0, 0, 0)               # the default: stream 3 channel 0 from the port's cluster 0
MIC_ROW = (3, 0, RUN, 0)                # Jack In into stream 3 channel 0
FREE_ROW = (3, 1, 1, 0)                 # the default: stream 3 channel 1 from the port's cluster 1
MIC_USB = 3 * 8 + 0                     # B's USB channel of stream 3 channel 0
OTHERS = range(MIC_USB + 1, MIC_USB + 8)
SETTLE_S = 25                           # the servo's lock (about 10 s) and the measured stretch
MEASURE_S = 8
TRANSIENT = 64                          # frames of the converter's start (ASRC_TAPS and more)


def frames_of(wav: str) -> int:
    try:
        return max(0, (os.path.getsize(wav) - 44) // (CH * 4))
    except OSError:
        return 0


def load(wav: str) -> array:
    data = Path(wav).read_bytes()
    s = array("i", data[44:44 + (len(data) - 44) // (CH * 4) * CH * 4])
    if sys.byteorder == "big":
        s.byteswap()
    return s


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--a-mac", "--wav", "--log-a", "--mediad-b", "--ppm"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    ppm = float(a.ppm)
    g = peer.Grader()
    mac = bytes.fromhex(a.a_mac.replace(":", ""))
    wire = peer.Wire("veth1", mac)
    wire.control_only()
    ctl = aecp.Controller(wire, mac, peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:]), (peer.CONTROLLER,))
    out = aecp.D_STREAM_PORT_OUTPUT
    try:
        rows = aecp.audio_map(ctl, out, PORT)
        g.check("1 the default map of STREAM_PORT_OUTPUT 3: its run's 8 clusters, Jack In unmapped",
                rows is not None and sorted(r[2] for r in rows) == list(range(RUN)), str(rows))
        # Stream 3 channel 1 is freed first, so that only the cluster's range can refuse the row, not the
        # channel's owner (IEEE 1722.1-2021 7.4.45); offset 10, the port's last, then shows the same row taken.
        st = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, PORT, [FREE_ROW])
        before = aecp.audio_map(ctl, out, PORT)
        g.check("1 REMOVE_AUDIO_MAPPINGS of stream 3 channel 1's row: SUCCESS, the channel free",
                st == aecp.SUCCESS and before is not None and all(r[:2] != FREE_ROW[:2] for r in before),
                f"{st} {before}")
        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, PORT, [(3, 1, RUN + 3, 0)])
        rows = aecp.audio_map(ctl, out, PORT)
        g.check("1 ADD_AUDIO_MAPPINGS of cluster 11 of port 3 into the free channel, past its 11 clusters: "
                "BAD_ARGUMENTS, the map unchanged", st == aecp.BAD_ARGUMENTS and rows == before, f"{st} {rows}")
        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, PORT, [(3, 1, RUN + 2, 0)])
        rows = aecp.audio_map(ctl, out, PORT)
        g.check("1 ADD_AUDIO_MAPPINGS of cluster 10 of port 3, its last, into the same channel: SUCCESS, read back",
                st == aecp.SUCCESS and rows is not None and (3, 1, RUN + 2, 0) in rows, f"{st} {rows}")
        st = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, PORT, [(3, 1, RUN + 2, 0)])
        st2 = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, PORT, [FREE_ROW])
        g.check("1 stream 3 channel 1 back on its default row", st == aecp.SUCCESS and st2 == aecp.SUCCESS,
                f"{st} {st2}")
        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, 0, [(0, 0, RUN + 2, 0)])
        g.check("1 ADD_AUDIO_MAPPINGS of cluster 10 of port 0, which has 10: BAD_ARGUMENTS",
                st == aecp.BAD_ARGUMENTS, str(st))

        st = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, PORT, [STREAM_ROW])
        g.check("2 REMOVE_AUDIO_MAPPINGS of stream 3 channel 0's row: SUCCESS", st == aecp.SUCCESS, str(st))
        time.sleep(1.0)
        mark_unmapped = frames_of(a.wav)
        time.sleep(2.0)
        mark_add = frames_of(a.wav)
        st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, PORT, [MIC_ROW])
        rows = aecp.audio_map(ctl, out, PORT)
        g.check("3 ADD_AUDIO_MAPPINGS of Jack In (cluster 8) into stream 3 channel 0: SUCCESS, and read back",
                st == aecp.SUCCESS and rows is not None and MIC_ROW in rows and STREAM_ROW not in rows,
                f"{st} {rows}")
        time.sleep(SETTLE_S)
        mark_remove = frames_of(a.wav)
        st = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, PORT, [MIC_ROW])
        g.check("4 REMOVE_AUDIO_MAPPINGS of Jack In's row: SUCCESS", st == aecp.SUCCESS, str(st))
        time.sleep(1.0)
        mark_silent = frames_of(a.wav)
        time.sleep(1.5)
    finally:
        ctl.stop = wire.stop = True

    lines = [x for x in Path(a.log_a).read_text(errors="replace").splitlines() if "jack in running" in x]
    os.kill(int(a.mediad_b), signal.SIGTERM)
    for _ in range(100):
        try:
            os.kill(int(a.mediad_b), 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    s = load(a.wav)
    n = len(s) // CH
    mic = s[MIC_USB::CH]

    loud = [i for i in range(mark_unmapped, min(mark_add, n)) if mic[i]]
    g.check("2 stream 3 channel 0 silent while no row names it", mark_add - mark_unmapped > RATE and not loud,
            f"{mark_add - mark_unmapped} frames, {len(loud)} not silent")
    first = next((i for i in range(mark_add, n) if mic[i]), n)
    g.check("3 the microphone within 0.5 s of the mapping", first < mark_add + RATE // 2,
            f"frame {first} against {mark_add}")
    lo, hi = first + TRANSIENT, min(mark_remove, n)
    step = 32.0 * (1.0 + ppm * 1e-6)
    steps = [((mic[i + 1] - mic[i]) & 0xFFFFFFFF) for i in range(lo, hi - 1)]
    bad = [i for i, d in enumerate(steps) if abs(d - step) > 1.5]
    g.check(f"3 the microphone's ramp, every step {step:.3f} within the converter's +-1: none skipped or repeated",
            hi - lo > 10 * RATE and not bad,
            f"{hi - lo} frames, {len(bad)} off" + (f", first at {lo + bad[0]}: {steps[bad[0]]}" if bad else ""))
    s0 = hi - MEASURE_S * RATE
    measured = (((mic[hi - 1] - mic[s0]) & 0xFFFFFFFF) / (hi - 1 - s0) / 32.0 - 1.0) * 1e6
    g.check(f"3 the codec {ppm:+g} ppm off the media clock, followed: the slope over the last {MEASURE_S} s",
            abs(measured - ppm) < 5.0, f"{measured:+.2f} ppm")
    wrong = 0
    for i in range(mark_unmapped, n):
        base = s[i * CH + OTHERS[0]] & 0xFFFFFFFF
        if base == 0:
            continue
        wrong += (base - OTHERS[0]) % CH != 0 or any((s[i * CH + c] & 0xFFFFFFFF) != (base + c - OTHERS[0]) & 0xFFFFFFFF
                                                     for c in OTHERS)
    g.check("3 stream 3's other channels: the host's ramp bit for bit", wrong == 0, f"{wrong} frames wrong")
    locked = [x for x in lines if "locked" in x]
    m = re.search(r"pitch (\d+)", locked[-1]) if locked else None
    want = 1e6 / (1.0 + ppm * 1e-6)
    tolerance = max(40.0, abs(want - 1e6) / 2)
    g.check("3 the microphone's servo locked, its pitch the crystal's offset",
            m is not None and abs(int(m.group(1)) - want) <= tolerance,
            f"{locked[-1] if locked else 'no locked report'}; want {want:.0f} +- {tolerance:.0f}")
    after = [i for i in range(min(mark_silent, n), n) if mic[i]]
    g.check("4 stream 3 channel 0 silent again after REMOVE_AUDIO_MAPPINGS", mark_silent < n and not after,
            f"{n - mark_silent} frames from {mark_silent}, {len(after)} not silent")
    print(f"jack-in: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
