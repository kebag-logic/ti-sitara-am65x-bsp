#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""Check the USB loopback in a simulated host's recording (run-netns-usb-loopback.sh).

The simulated host plays the counting ramp on NET channels (sample c of frame k
is k * NET + c) and records NET + LOOP channels. Over the last SECONDS of the
recording, channels NET .. NET + LOOP - 1 must carry the host's channels
0 .. LOOP - 1 bit for bit, with one fixed offset between the frame recorded and
the frame played: no silence, no skip, no repeat. --net silent also has the
first NET channels silent (no stream bound); --net-wav FILE writes them out as
their own WAV, for ramp-check.py.

usage: usb_loopback.py WAV NET LOOP SECONDS [--net silent] [--net-wav FILE]
Exit 0 = pass, 1 = fail, 2 = usage.
"""

import argparse
import struct
import sys
from array import array


def read_wav(path):
    d = open(path, "rb").read()
    ch, rate, bits = struct.unpack_from("<HIxxxxxxH", d, 22)
    if bits != 32:
        sys.exit(f"usb_loopback: {path}: {bits}-bit samples, not 32")
    a = array("i")
    a.frombytes(d[44:44 + (len(d) - 44) // (4 * ch) * 4 * ch])
    if sys.byteorder != "little":
        a.byteswap()
    return ch, rate, a


def write_wav(path, ch, rate, samples):
    data = samples.tobytes()
    hdr = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack(
        "<IHHIIHH", 16, 1, ch, rate, rate * ch * 4, ch * 4, 32) + b"data" + struct.pack("<I", len(data))
    open(path, "wb").write(hdr + data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav")
    ap.add_argument("net", type=int)
    ap.add_argument("loop", type=int)
    ap.add_argument("seconds", type=int)
    ap.add_argument("--net", dest="net_mode", choices=["silent"])
    ap.add_argument("--net-wav")
    a = ap.parse_args()
    ch, rate, s = read_wav(a.wav)
    if ch != a.net + a.loop:
        print(f"[FAIL] recording has {ch} channels, not {a.net} + {a.loop}")
        return 1
    frames = len(s) // ch
    want = a.seconds * rate
    if frames < want:
        print(f"[FAIL] {frames} frames recorded, fewer than {a.seconds} s")
        return 1
    first = frames - want
    fail = 0
    offsets = set()
    bad = 0
    first_bad = None
    for m in range(first, frames):
        row = m * ch + a.net
        v0 = s[row] & 0xFFFFFFFF
        k, r = divmod(v0, a.net)
        ok = r == 0 and v0 != 0
        for c in range(1, a.loop):
            ok = ok and (s[row + c] & 0xFFFFFFFF) == (v0 + c) & 0xFFFFFFFF
        if not ok:
            bad += 1
            first_bad = m if first_bad is None else first_bad
            continue
        offsets.add(m - k)
    if bad:
        print(f"[FAIL] loopback channels: {bad} of {want} frames not the host's channels 1..{a.loop} "
              f"(first at frame {first_bad})")
        fail = 1
    elif len(offsets) != 1:
        print(f"[FAIL] loopback channels: the offset moved, {len(offsets)} values "
              f"{sorted(offsets)[:4]}..: a frame skipped or repeated")
        fail = 1
    else:
        print(f"[PASS] loopback channels {a.net + 1}..{a.net + a.loop}: the host's channels 1..{a.loop} bit for bit "
              f"over {a.seconds} s ({want} frames), one fixed offset ({offsets.pop()} frames)")
    if a.net_mode == "silent":
        loud = sum(1 for m in range(first, frames) if any(s[m * ch + c] for c in range(a.net)))
        if loud:
            print(f"[FAIL] channels 1..{a.net}: {loud} frames not silent with no stream bound")
            fail = 1
        else:
            print(f"[PASS] channels 1..{a.net}: silent, no stream bound")
    if a.net_wav:
        out = array("i", [0]) * (want * a.net)
        for j, m in enumerate(range(first, frames)):
            out[j * a.net:(j + 1) * a.net] = s[m * ch:m * ch + a.net]
        write_wav(a.net_wav, a.net, rate, out)
    return fail


if __name__ == "__main__":
    sys.exit(main())
