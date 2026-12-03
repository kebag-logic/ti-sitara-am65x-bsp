#!/usr/bin/env python3
"""Check actual on-disk MBR partitions and redundant U-Boot environments."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import zlib


def check(layout, image):
    expected = layout["partitiontable"]
    actual = json.loads(subprocess.check_output(["sfdisk", "--json", str(image)]))["partitiontable"]
    for key in ["label", "id", "unit", "sectorsize"]:
        assert actual[key] == expected[key], (key, actual[key], expected[key])
    assert len(actual["partitions"]) == len(expected["partitions"]) == 4
    for index, (got, want) in enumerate(zip(actual["partitions"], expected["partitions"]), 1):
        for key in ["start", "size", "type"]:
            assert got[key] == want[key], (index, key, got[key], want[key])
        assert got.get("bootable", False) == want.get("bootable", False)
    assert image.stat().st_size == layout["device_bytes"]
    with image.open("rb") as stream:
        mbr = stream.read(512)
        assert mbr[510:] == b"\x55\xaa"
        # Independently inspect MBR bytes, not just sfdisk's JSON rendering.
        for index, want in enumerate(expected["partitions"]):
            entry = mbr[446 + index * 16:462 + index * 16]
            assert entry[0] == (128 if want.get("bootable") else 0)
            assert entry[4] == int(want["type"], 16)
            assert struct.unpack_from("<II", entry, 8) == (want["start"], want["size"])
        for offset, flag in [(0x80000, 1), (0xc0000, 0)]:
            stream.seek(offset)
            raw = stream.read(0x1f000)
            crc, actual_flag = struct.unpack_from("<IB", raw)
            assert crc == zlib.crc32(raw[5:]) and actual_flag == flag
            env = dict(x.split(b"=", 1) for x in raw[5:].split(b"\0\0", 1)[0].split(b"\0"))
            assert env[b"BOOT_ORDER"] == b"A B"
            assert env[b"BOOT_A_LEFT"] == env[b"BOOT_B_LEFT"] == b"3"
    print("PASS: exact partition table, disk size, boot flag, MBR bytes, environment CRCs and A/B counters")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", type=Path, default=Path(__file__).with_name("layout.json"))
    parser.add_argument("--image", type=Path, required=True)
    args = parser.parse_args()
    check(json.loads(args.layout.read_text()), args.image)
