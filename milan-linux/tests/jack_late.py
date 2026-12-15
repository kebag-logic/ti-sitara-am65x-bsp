#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""The SK-AM62B-P1's headphone jack across a restart, its codec there before milan-mediad or after it
(run-netns-jack-late.sh).

set:   ADD_AUDIO_MAPPINGS on bridge B's STREAM_PORT_INPUT 3, stream 0 channel 2 into Jack Out L (cluster 8) and
       stream 1 channel 5 into Jack Out R (cluster 9), read back (as jack.py 2).
grade: after B's milan-ctrld and milan-mediad were killed and started again, the codec there from the start or
       registering after the streams:
       1. GET_AUDIO_MAP of port 3 still holds the two rows: the map survived the restart;
       2. the codec records, and sounds within 0.5 s of its first frame, both rows: the restored map plays at
          once, with no controller;
       3. as jack.py 3 from there: R - L = 11 and L climbing 32 a frame on every frame, the crystal's drift
          absorbed, the servo locked, no jump, the latency measured after the placement.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import aecp  # noqa: E402
import jack  # noqa: E402
import peer  # noqa: E402

APPEAR_S = 40                           # the longest the codec may take to record, after the start
SETTLE_S = 25                           # as jack.py: the servo's lock and the measured stretch


def controller(b_mac: str):
    mac = bytes.fromhex(b_mac.replace(":", ""))
    wire = peer.Wire("veth0", mac)
    wire.control_only()
    return wire, aecp.Controller(wire, mac, peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:]), (peer.CONTROLLER,))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("set", "grade"))
    ap.add_argument("--b-mac", required=True)
    for k in ("--wav", "--log", "--mediad-b", "--ppm", "--latency-us"):
        ap.add_argument(k)
    a = ap.parse_args()
    g = peer.Grader()
    wire, ctl = controller(a.b_mac)
    try:
        if a.mode == "set":
            st = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_INPUT, jack.JACK_PORT, jack.ROWS)
            rows = jack.port_map(ctl, jack.JACK_PORT)
            g.check("set: ADD_AUDIO_MAPPINGS of stream 0 channel 2 into Jack Out L and stream 1 channel 5 into "
                    "Jack Out R: SUCCESS, and read back", st == aecp.SUCCESS and rows is not None
                    and all(r in rows for r in jack.ROWS), f"{st} {rows}")
            print(f"jack-late set: {'FAIL' if g.failed else 'PASS'}")
            return 1 if g.failed else 0
        rows = jack.port_map(ctl, jack.JACK_PORT)
        g.check("1 the jack's two rows of STREAM_PORT_INPUT 3 after the restart: the map survived it",
                rows is not None and all(r in rows for r in jack.ROWS), str(rows))
    finally:
        ctl.stop = wire.stop = True

    t0 = time.monotonic()
    while jack.frames_of(a.wav) == 0 and time.monotonic() - t0 < APPEAR_S:
        time.sleep(0.1)
    g.check("2 the codec records", jack.frames_of(a.wav) > 0, f"{jack.frames_of(a.wav)} frames after "
            f"{time.monotonic() - t0:.1f} s")
    time.sleep(SETTLE_S)

    lines = jack.jack_lines(a.log)
    os.kill(int(a.mediad_b), signal.SIGTERM)
    for _ in range(100):
        try:
            os.kill(int(a.mediad_b), 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    left, right = jack.load(a.wav)
    n = len(left)
    first = next((i for i in range(n) if left[i] or right[i]), n)
    g.check("2 the restored map plays at once: the jack sounds within 0.5 s of the codec's first frame",
            first < jack.RATE // 2, f"first sound at frame {first} of {n}")
    # after a restart B's inputs come back one by one (fast connect): with the codec there from the start, a
    # row's stream may start a little after the other's
    both = next((i for i in range(n) if left[i] and right[i]), n)
    g.check("2 both rows sound within 0.5 s of the codec's first frame", both < jack.RATE // 2,
            f"both channels from frame {both}, the first sound at {first}")
    jack.graded(g, left, right, both + jack.TRANSIENT, n, float(a.ppm), lines, a.log, a.latency_us)
    print(f"jack-late: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
