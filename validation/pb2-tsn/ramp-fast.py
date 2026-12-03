#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

"""Check a long recorded counting ramp bit for bit, vectorised (numpy).

The same verdict as ramp-check.py, for recordings too long to walk sample by
sample: a 32-bit WAV (arecord, or the bridge's simulated host) of the ramp
ramplib.py writes (shift 0: sample (n, c) is n * C + c). Leading and trailing
silence is skipped. From the first frame that carries the ramp to the last,
every frame must carry the next counter on every channel.

Reported: frames checked, frames whose step from the one before is not +1
(each a discontinuity: dropped or repeated frames), frames with any sample off
its channel (wrong channel, bit error), silent frames inside the ramp.

    python3 -I ramp-fast.py capture.wav --min-seconds 3600

Exit 0 = bit-exact, 1 = a defect (or too little ramp), 2 = usage error.
"""

import argparse
import json
import struct
import sys

import numpy as np


def wav_samples(path):
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError("not a RIFF/WAVE file")
        ch = rate = bits = None
        while True:
            h = f.read(8)
            if len(h) < 8:
                raise ValueError("no data chunk")
            cid, size = h[:4], struct.unpack("<I", h[4:])[0]
            if cid == b"fmt ":
                fmt = f.read(size)
                ch, rate = struct.unpack_from("<HI", fmt, 2)
                bits = struct.unpack_from("<H", fmt, 14)[0]
            elif cid == b"data":
                if bits != 32:
                    raise ValueError(f"{bits}-bit samples: this checker takes 32-bit")
                # arecord leaves the size at its maximum when stopped early: read what is there
                data = np.fromfile(f, dtype="<u4")
                n = data.size // ch
                return data[: n * ch].reshape(n, ch), ch, rate
            else:
                f.seek(size + (size & 1), 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav")
    ap.add_argument("--min-seconds", type=float, default=1.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        x, C, rate = wav_samples(a.wav)
    except (OSError, ValueError) as e:
        print(f"ramp-fast: {a.wav}: {e}", file=sys.stderr)
        return 2
    x = x.astype(np.uint64)
    chan = np.arange(C, dtype=np.uint64)
    silent = ~x.any(axis=1)
    # a frame on the ramp: every sample on its own channel, one counter for all
    on_chan = (x % C == chan).all(axis=1)
    k = x // C
    same = (k == k[:, :1]).all(axis=1)
    ramp = on_chan & same & ~silent
    idx = np.flatnonzero(ramp)
    res = {"file": a.wav, "channels": int(C), "rate": int(rate), "frames": int(x.shape[0])}
    if idx.size == 0:
        res.update(ok=False, reason="no ramp found")
        print(json.dumps(res) if a.json else f"{a.wav}: no ramp found\nRESULT: FAIL")
        return 1
    first, last = int(idx[0]), int(idx[-1])
    seg_ramp = ramp[first:last + 1]
    seg_silent = silent[first:last + 1]
    k0 = k[first:last + 1, 0].astype(np.int64)
    wrap = (1 << 32) // C
    steps = np.diff(k0) % wrap
    # a step other than +1 between two ramp frames is a discontinuity
    good_pair = seg_ramp[1:] & seg_ramp[:-1]
    disc = int(np.count_nonzero(good_pair & (steps != 1)))
    dropped = int(np.sum(np.where(good_pair & (steps > 1) & (steps < wrap // 2), steps - 1, 0)))
    repeated = int(np.count_nonzero(good_pair & ((steps == 0) | (steps >= wrap // 2))))
    off_ramp = int(np.count_nonzero(~seg_ramp & ~seg_silent))
    silent_inside = int(np.count_nonzero(seg_silent))
    checked = last - first + 1
    res.update(leading_frames=first, trailing_frames=int(x.shape[0] - 1 - last), checked_frames=checked,
               checked_seconds=checked / rate, first_counter=int(k0[0]), discontinuities=disc, dropped=dropped,
               repeated=repeated, frames_off_ramp=off_ramp, silent_inside=silent_inside)
    bad = disc or off_ramp or silent_inside
    if bad:
        where = np.flatnonzero((good_pair & (steps != 1)) | ~seg_ramp[1:])
        res["first_defect_frame"] = int(first + 1 + where[0]) if where.size else None
    res["ok"] = not bad and checked / rate >= a.min_seconds
    if a.json:
        print(json.dumps(res))
    else:
        print(f"{a.wav}: {C} ch, 32-bit, {rate} Hz")
        print(f"  frames {res['frames']}: skipped {first} leading, {res['trailing_frames']} trailing; "
              f"ramp from counter {res['first_counter']}, {checked} frames checked ({checked / rate:.3f} s)")
        print(f"  discontinuities {disc} (dropped {dropped}, repeated {repeated})  frames off the ramp {off_ramp}  "
              f"silent inside {silent_inside}")
        print(f"RESULT: {'PASS' if res['ok'] else 'FAIL'}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
