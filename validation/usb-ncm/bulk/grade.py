#!/usr/bin/env python3
"""Grade one completed run.sh directory. Both pcap files are receive-side Ethernet."""
import collections
import json
from pathlib import Path
import struct
import sys


def require(condition, message):
    if not condition:
        raise SystemExit("FAIL " + message)


def read_markers(path):
    data = path.read_bytes()
    endian = {b"\xd4\xc3\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">"}.get(data[:4])
    require(endian and len(data) >= 24, f"{path}: expected pcap")
    require(struct.unpack_from(endian + "I", data, 20)[0] == 1, f"{path}: expected Ethernet")
    groups = collections.defaultdict(list)
    offset = 24
    while offset < len(data):
        require(offset + 16 <= len(data), f"{path}: partial header")
        length = struct.unpack_from(endian + "I", data, offset + 8)[0]
        offset += 16
        frame = data[offset:offset + length]
        require(len(frame) == length and length >= 36 and frame[30:34] == b"CTL!",
                f"{path}: truncated or unknown marker")
        offset += length
        number = frame[35]
        if 64 <= number <= 66:
            require(frame[12:15] == bytes((0x22, 0xf0, 0xfa + number - 64)),
                    f"{path}: wrong control subtype")
        groups[frame[34]].append(number)
    return groups


def grade_gso(path):
    data = (path / "gso.pcap").read_bytes()
    endian = {bytes.fromhex("d4c3b2a1"): "<", bytes.fromhex("a1b2c3d4"): ">"}[data[:4]]
    issued = float((path / "issued.log").read_text().splitlines()[2].split()[1])
    offset = 24
    udp, ahead, control = [], [], None
    first_udp = last_udp = None
    while offset < len(data):
        sec, usec, n, _ = struct.unpack_from(endian + "4I", data, offset)
        frame = data[offset + 16:offset + 16 + n]
        offset += 16 + n
        stamp = sec + usec / 1e6
        if frame[12:15] == bytes.fromhex("22f0fa"):
            require(control is None, "duplicate ADP")
            control = stamp
        else:
            if first_udp is None:
                first_udp = stamp
            last_udp = stamp
            udp.append(frame[42])
            if control is None and stamp > issued:
                ahead.append(frame[42])
    require(udp == list(range(32)) and control is not None, "incomplete UDP_SEGMENT capture")
    require(len(ahead) <= 1 and first_udp < issued < last_udp and control < last_udp,
            f"ADP blocked by UDP segments {ahead}")
    print(f"UDP_SEGMENT after ADP send: {len(ahead)} ahead, delay {(control-issued)*1000:.2f} ms")


def grade(path):
    cap = int((path / "rate").read_text())
    require(1 <= cap <= 50, "configfs readback")
    for direction, row in zip(("IN", "OUT"), (path / "hcd.txt").read_text().splitlines(), strict=True):
        total, events, excess, refused, request = map(int, row.split(","))
        require(total > 0 and events > 0 and 0 < excess <= request, f"{direction}: envelope {excess} > request {request}")
        require(request <= (1600 if direction == "IN" else 16384), f"{direction}: oversized request")
        print(f"{direction} peak excess {excess} B, longest request {request} B, empty polls {refused}")
    before, after = ([int(x) for x in (path / f"bytes.{edge}").read_text().split()]
                     for edge in ("before", "after"))
    result = json.loads((path / "iperf.json").read_text())
    require(result["start"]["test_start"]["bidir"] == 1, "expected --bidir")
    for idx, (direction, key) in enumerate((("OUT", "sum_received"),
                                             ("IN", "sum_received_bidir_reverse"))):
        flow = result["end"][key]
        bps = flow["bits_per_second"]
        require(flow["seconds"] >= 11 and 0 < bps <= cap * 1e6,
                f"{direction}: {bps / 1e6:.3f} Mbit/s at {cap} cap")
        require(after[idx] - before[idx] >= flow["bytes"],
                f"{direction}: TCP bytes bypassed NCM")
        print(f"{direction} TCP receiver {bps / 1e6:.3f} Mbit/s")
    for direction in ("in", "out"):
        groups = read_markers(path / f"{direction}.pcap")
        require(set(groups) == set(range(6)), f"{direction}: missing round")
        overtakes = 0
        for n, seq in groups.items():
            require([v for v in seq if v >= 64] == [64, 65, 66],
                    f"{direction} round {n}: lost/duplicated control or forbidden frame")
            if any(v < 64 for v in seq[seq.index(66) + 1:]):
                overtakes += 1
        if direction == "in":
            require(overtakes == 6, "no control frame overtook a queued best-effort frame")
            print(f"IN control overtook earlier BE in {overtakes}/6 rounds")
        print(f"{direction.upper()} delivered all 18 control markers")
    require((path / "rx-health").read_text().split() == ["0", "0"], "NCM RX drops/errors")
    for mode in ("out", "in", "small-out", "small-in"):
        test = json.loads((path / f"{mode}.json").read_text())
        flow = test["end"]["sum_received"]
        require(flow["seconds"] >= 4 and 0 < flow["bits_per_second"] <= cap * 1e6,
                f"{mode}: no load or over-cap goodput")
    if cap == 2:
        grade_gso(path)
    print(f"PASS {cap} Mbit/s")


if __name__ == "__main__":
    grade(Path(sys.argv[1]))
