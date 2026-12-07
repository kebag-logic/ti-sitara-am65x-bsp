#!/usr/bin/env python3
"""Check the PB2 duplex device's host-enumerated sysfs descriptors."""
import argparse
from pathlib import Path


def descriptors(data):
    while data:
        size = data[0]
        if size < 2 or size > len(data):
            raise ValueError("truncated USB descriptor")
        yield data[:size]
        data = data[size:]


def check(data):
    device, *rest = descriptors(data)
    if len(device) != 18 or device[1] != 1 or device[17] != 1:
        raise ValueError("expected one configuration")
    if rest[0][1] != 2 or int.from_bytes(rest[0][2:4], "little") != sum(map(len, rest)):
        raise ValueError("incomplete configuration")
    interface = None
    headers = 0
    terminals = set()
    streams = set()
    clusters = []
    data_packets = []
    features = []
    for d in rest:
        if d[1] == 4:
            interface = d[5:8]
        elif interface == bytes((1, 1, 0x20)) and d[1] == 0x24:
            if d[2] == 1 and d[3:5] == bytes((0, 2)):
                headers += 1
            if d[2] in (2, 3) and d[4:6] == bytes((1, 1)):
                terminals.add(d[2])
            if d[2] == 2:
                clusters.append((d[8], int.from_bytes(d[9:13], "little")))
            if d[2] == 6:
                if len(d) < 10 or (len(d) - 6) % 4:
                    raise ValueError("invalid Feature Unit length")
                controls = [int.from_bytes(d[i:i+4], "little") for i in range(5, len(d)-1, 4)]
                features.append((d[3], controls))
        elif interface == bytes((1, 2, 0x20)) and d[1:3] == bytes((0x24, 1)):
            clusters.append((d[10], int.from_bytes(d[11:15], "little")))
        elif interface == bytes((1, 2, 0x20)) and d[1] == 5 and d[3] & 3 == 1 and d[3] & 0x30 == 0:
            streams.add(d[2] >> 7)
            data_packets.append((int.from_bytes(d[4:6], "little"), d[6]))
    if headers != 1 or terminals != {2, 3} or streams != {0, 1}:
        raise ValueError("expected UAC2 AudioControl and duplex isochronous audio")
    if clusters != [(32, 0)] * 4 or data_packets != [(896, 1)] * 2:
        raise ValueError(f"unexpected audio clusters {clusters} or data endpoints {data_packets}")
    print(f"UAC2 duplex audio, Feature Units: {len(features)}")
    for unit, controls in features:
        print(f"Feature Unit {unit}: " + " ".join(hex(c) for c in controls))
    if any(c & 0x0f for _, controls in features for c in controls):
        raise ValueError("Feature Unit advertises mute or volume")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("descriptors", type=Path)
    try:
        check(parser.parse_args().descriptors.read_bytes())
    except (ValueError, IndexError) as error:
        parser.exit(1, f"{error}\n")
