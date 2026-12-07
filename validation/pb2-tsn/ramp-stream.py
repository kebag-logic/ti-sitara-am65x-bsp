#!/usr/bin/env python3
# Usage: ramp-stream.py gen SECONDS CHANNELS > RAMP.raw
#        ramp-stream.py check CHANNELS < RAMP.raw
# No devices required; reads/writes raw S32_LE and reports defects.
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

"""Play and check the counting ramp as a stream, for soaks too long to record.

    ramp-stream.py gen SECONDS CHANNELS   > raw S32_LE frames of the ramp (ramplib.py, shift 0)
    ramp-stream.py check CHANNELS         < raw S32_LE frames: checked as they come

    python3 -I ramp-stream.py gen 3600 32 | aplay -D hw:N,0 -f S32_LE -c 32 -r 48000 -t raw
    arecord -D hw:N,0 -f S32_LE -c 32 -r 48000 -t raw | python3 -I ramp-stream.py check 32

check skips the leading silence, then holds every frame to the next counter on
every channel; silence after the last ramp frame is the end, not a defect. It
prints a line every 10 s of stream and a JSON summary at the end of its input
(or on SIGINT/SIGTERM). Exit 0 = bit-exact, 1 = a defect or no ramp.
"""

import json
import signal
import sys

import numpy as np

RATE = 48000
CHUNK = RATE // 10


def gen(seconds, C):
    wrap = (1 << 32) // C
    chan = np.arange(C, dtype=np.uint64)
    out = sys.stdout.buffer
    n = 0
    total = int(seconds * RATE)
    try:
        while n < total:
            k = min(CHUNK, total - n)
            f = (np.arange(n, n + k, dtype=np.uint64) % wrap)[:, None] * C + chan
            out.write(f.astype("<u4").tobytes())
            n += k
    except BrokenPipeError:
        pass
    return 0


class Checker:
    def __init__(self, C):
        self.C = C
        self.wrap = (1 << 32) // C
        self.chan = np.arange(C, dtype=np.uint64)
        self.frames = 0          # frames read
        self.started = None      # frame index of the first ramp frame
        self.expect = None       # the next counter
        self.checked = 0
        self.disc = 0            # frames whose counter is not the next (each a discontinuity)
        self.off = 0             # frames with a sample off its channel or another counter
        self.silent_inside = 0
        self.pending_silence = 0
        self.first_defect = None
        self.last_report = 0

    def defect(self, at):
        if self.first_defect is None:
            self.first_defect = at

    def feed(self, x):
        n = x.shape[0]
        base = self.frames
        self.frames += n
        silent = ~x.any(axis=1)
        k = x // self.C
        ok = ((x % self.C) == self.chan).all(axis=1) & (k == k[:, :1]).all(axis=1) & ~silent
        k0 = k[:, 0].astype(np.int64)
        i = 0
        if self.started is None:
            idx = np.flatnonzero(ok)
            if idx.size == 0:
                return
            i = int(idx[0])
            self.started = base + i
            self.expect = int(k0[i])
        # vectorised over the rest: expected counters from i on
        m = n - i
        exp = (self.expect + np.arange(m, dtype=np.int64)) % self.wrap
        seg_ok, seg_sil, seg_k = ok[i:], silent[i:], k0[i:]
        good = seg_ok & (seg_k == exp)
        if good.all():
            self.checked += m
            self.expect = int((self.expect + m) % self.wrap)
            if self.pending_silence:
                self.silent_inside += self.pending_silence
                self.pending_silence = 0
            return
        # a defect in this chunk: walk it frame by frame (rare)
        for j in range(m):
            at = base + i + j
            if seg_sil[j]:
                self.pending_silence += 1
                continue
            if self.pending_silence:
                self.silent_inside += self.pending_silence
                self.defect(at - self.pending_silence)
                self.pending_silence = 0
            if not seg_ok[j]:
                self.off += 1
                self.defect(at)
                self.expect = (self.expect + 1) % self.wrap
                continue
            if int(seg_k[j]) != self.expect:
                self.disc += 1
                self.defect(at)
            self.expect = (int(seg_k[j]) + 1) % self.wrap
            self.checked += 1

    def summary(self):
        return {"channels": self.C, "frames_read": self.frames, "ramp_start_frame": self.started,
                "checked_frames": self.checked, "checked_seconds": self.checked / RATE,
                "discontinuities": self.disc, "frames_off_ramp": self.off, "silent_inside": self.silent_inside,
                "trailing_silent_frames": self.pending_silence, "first_defect_frame": self.first_defect,
                "ok": self.started is not None and not (self.disc or self.off or self.silent_inside)}


def check(C):
    c = Checker(C)
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    inp = sys.stdin.buffer
    width = 4 * C
    rest = b""
    while not stop:
        b = inp.read(width * CHUNK)
        if not b:
            break
        b = rest + b
        n = len(b) // width
        rest = b[n * width:]
        c.feed(np.frombuffer(b[: n * width], dtype="<u4").reshape(n, C).astype(np.uint64))
        if c.frames - c.last_report >= 10 * RATE:
            c.last_report = c.frames
            s = c.summary()
            print(f"t {c.frames / RATE:.0f} s: checked {s['checked_seconds']:.1f} s, discontinuities "
                  f"{s['discontinuities']}, off {s['frames_off_ramp']}, silent inside {s['silent_inside']}",
                  file=sys.stderr, flush=True)
    s = c.summary()
    print(json.dumps(s), flush=True)
    return 0 if s["ok"] else 1


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "gen":
        return gen(float(sys.argv[2]), int(sys.argv[3]))
    if len(sys.argv) == 3 and sys.argv[1] == "check":
        return check(int(sys.argv[2]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
