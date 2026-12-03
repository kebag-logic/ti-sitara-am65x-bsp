#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""klj3.py - a KLJ3 journal file as run-netns-nvm.sh's update step reads and makes it.

The file is two slots of half its size; a slot holds one container: a 40-octet
header (magic, format, sequence, record count, length, entity ID, model ID,
layout; milan-fpga nvm_klj2.c nvm_klj2_header), its records, and a CRC-32 of
all of it before the 4-octet trailer that holds it.

  stamp SRC DST MODEL  DST is SRC with each sealed container's model ID set to
                       MODEL and sealed again: the journal an earlier model
                       saved, made from one this build saved
  newest FILE TEXT     exit 0 when the sealed container of the highest sequence
                       holds TEXT; print its model ID and sequence

usage: klj3.py stamp SRC DST MODEL | newest FILE TEXT
"""

from __future__ import annotations

import struct
import sys
import zlib

MAGIC = 0x334A4C4B
TRAILER = 4


def containers(image: bytes):
    """(offset, length) of each slot's sealed container."""
    half = len(image) // 2
    for at in (0, half):
        magic, _, _, _, length = struct.unpack_from("<5I", image, at)
        if magic != MAGIC or length > half:
            continue
        body = image[at:at + length - TRAILER]
        if zlib.crc32(body) == struct.unpack_from("<I", image, at + length - TRAILER)[0]:
            yield at, length


def stamp(src: str, dst: str, model: int) -> int:
    image = bytearray(open(src, "rb").read())
    n = 0
    for at, length in list(containers(image)):
        struct.pack_into("<II", image, at + 28, model & 0xFFFFFFFF, model >> 32)
        struct.pack_into("<I", image, at + length - TRAILER, zlib.crc32(image[at:at + length - TRAILER]))
        n += 1
    open(dst, "wb").write(image)
    print(f"stamp: {n} container(s) of {src} as model {model:016x} in {dst}")
    return 0 if n else 1


def newest(path: str, text: str) -> int:
    image = open(path, "rb").read()
    best = max(containers(image), key=lambda c: struct.unpack_from("<I", image, c[0] + 8)[0], default=None)
    if best is None:
        print(f"newest: no sealed container in {path}")
        return 1
    at, length = best
    seq = struct.unpack_from("<I", image, at + 8)[0]
    lo, hi = struct.unpack_from("<II", image, at + 28)
    held = text.encode() in image[at:at + length]
    print(f"newest: sequence {seq}, model {hi << 32 | lo:016x}, {'holds' if held else 'does not hold'} {text!r}")
    return 0 if held else 1


def main() -> int:
    a = sys.argv[1:]
    if len(a) == 4 and a[0] == "stamp":
        return stamp(a[1], a[2], int(a[3], 16))
    if len(a) == 3 and a[0] == "newest":
        return newest(a[1], a[2])
    print(__doc__.strip().splitlines()[-1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
