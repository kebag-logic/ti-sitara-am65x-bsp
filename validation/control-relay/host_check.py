#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# Observe controller traffic, take an AVDECC inventory, or flood the relay from
# an operator-selected host.
# Usage: python3 host_check.py observe --interface IFACE --output NEW_DIRECTORY
#        --expected ENTITY_LIST --local-entity HEX
# Usage: python3 host_check.py inventory --interface IFACE --output NEW_DIRECTORY
#        --local-entity HEX [--expected ENTITY_LIST] [--name NAME] [--set-name]
# Usage: python3 host_check.py flood --interface IFACE --output NEW_DIRECTORY
#        --destination-mac MAC
# Requires raw-socket privilege. Outputs capture and JSON acceptance receipts.
# Only run flood in an operator-approved traffic window.

"""USB-host acceptance helper; requires an operator-approved traffic window.

observe records AVDECC controller traffic and checks an independently supplied
entity inventory. inventory is a minimal controller: it discovers the entities,
reads each one's ENTITY descriptor and checks the local entity's names. flood
offers best-effort IPv4 UDP above the relay's limit. No mode configures an
interface; only inventory --set-name changes an entity's state, its saved name.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import struct
import time

ADP_MULTICAST = bytes.fromhex("91e0f0010000")
BRIDGE_NAME = "Kebag-logic - Bosphorus bridge"
READ_DESCRIPTOR, SET_NAME = 0x0004, 0x0010         # AEM command types
ENTITY, LOCALE, STRINGS = 0x0000, 0x000c, 0x000d   # descriptor types
SUCCESS, IN_PROGRESS = 0, 9                        # AEM status codes


def avdecc(frame):
    if len(frame) < 14:
        return None
    et, offset = int.from_bytes(frame[12:14], "big"), 14
    for _ in range(2):
        if et not in (0x8100, 0x88a8) or len(frame) < offset + 4:
            break
        et = int.from_bytes(frame[offset + 2:offset + 4], "big")
        offset += 4
    if et != 0x22f0 or len(frame) < offset + 12:
        return None
    return frame[offset:]


def entity(text):
    value = int(text.replace(":", ""), 16)
    if not 0 < value < 2**64:
        raise ValueError("entity ID must be a nonzero 64-bit hexadecimal value")
    return f"{value:016x}"


def entity_list(path):
    return {entity(line.strip()) for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")}


def pcap_header(f):
    f.write(struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1))


def pcap_record(f, frame):
    now = time.time()
    f.write(struct.pack("<IIII", int(now), int(now % 1 * 1e6), len(frame), len(frame)))
    f.write(frame)


def observe(args, s):
    expected = entity_list(args.expected)
    local = entity(args.local_entity)
    if local not in expected or len(expected) < 2:
        raise ValueError("inventory must include the local entity and at least one remote entity")
    discovered, controlled, unsolicited, acmp = set(), set(), set(), set()
    end = time.monotonic() + args.seconds
    s.settimeout(.2)
    with (args.output / "avdecc.pcap").open("wb") as f:
        pcap_header(f)
        while time.monotonic() < end:
            try:
                frame, address = s.recvfrom(65535)
            except TimeoutError:
                continue
            data = avdecc(frame)
            if data is None:
                continue
            pcap_record(f, frame)
            # Responses must arrive from the device, not be host transmissions.
            if address[2] == socket.PACKET_OUTGOING:
                continue
            subtype, message = data[0], data[1] & 15
            eid = data[4:12].hex()
            if subtype == 0xfa and message == 0:  # ENTITY_AVAILABLE
                discovered.add(eid)
            elif subtype == 0xfb and message == 1 and len(data) >= 24 and data[2] >> 3 == 0:
                if data[22] & 0x80:  # AEM unsolicited flag
                    unsolicited.add(eid)
                else:
                    controlled.add(eid)
            elif subtype == 0xfc and message & 1 and data[2] >> 3 == 0 and len(data) >= 36:
                acmp.update((data[20:28].hex(), data[28:36].hex()))
    missing = {"ADP": sorted(expected - discovered), "AECP": sorted(expected - controlled),
               "unsolicited": sorted(expected - unsolicited)}
    # At least one successful ACMP transaction involving a remote entity.
    ok = not any(missing.values()) and bool((expected - {local}) & acmp)
    result = dict(pass_check=ok, expected=sorted(expected), missing=missing,
                  discovered=sorted(discovered), controlled=sorted(controlled),
                  unsolicited=sorted(unsolicited), acmp_entities=sorted(acmp))
    (args.output / "inventory.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if ok else 1


def cstr(b):
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


class Controller:
    """AEM commands, one at a time, each awaited for its response. Every AVDECC
    frame received or sent on the way goes to the capture."""

    def __init__(self, s, pcap):
        self.s, self.pcap = s, pcap
        self.mac = s.getsockname()[4]
        self.eid = self.mac[:3] + b"\xff\xfe" + self.mac[3:]   # this run's ID: the MAC as an EUI-64
        self.seq = int.from_bytes(os.urandom(2), "big")

    def send(self, dst, pdu):
        self.s.send((dst + self.mac + b"\x22\xf0" + pdu).ljust(60, b"\0"))

    def receive(self, until):
        """The next AVDECC frame and its AVTPDU before `until`, else None."""
        while (left := until - time.monotonic()) > 0:
            self.s.settimeout(min(left, .2))
            try:
                frame, address = self.s.recvfrom(65535)
            except TimeoutError:
                continue
            data = avdecc(frame)
            if data is None:
                continue
            pcap_record(self.pcap, frame)
            if address[2] != socket.PACKET_OUTGOING:
                return frame, data
        return None

    def command(self, mac, target, command, payload, timeout=1.0, tries=3):
        """(status, payload, round trip in ms) of the response, else None."""
        for _ in range(tries):
            self.seq = (self.seq + 1) & 0xffff
            body = target + self.eid + struct.pack("!HH", self.seq, command) + payload
            self.send(mac, struct.pack("!BBH", 0xfb, 0, len(body) - 8) + body)
            start = time.monotonic()
            until = start + timeout
            while (got := self.receive(until)) is not None:
                data = got[1]
                if (data[0] != 0xfb or data[1] & 15 != 1 or len(data) < 24 or data[4:12] != target
                        or data[12:20] != self.eid or data[20:24] != struct.pack("!HH", self.seq, command)):
                    continue
                status = data[2] >> 3
                if status == IN_PROGRESS:   # the entity asks for more time
                    until = time.monotonic() + timeout
                    continue
                length = int.from_bytes(data[2:4], "big") & 0x7ff
                return status, data[24:12 + length], (time.monotonic() - start) * 1e3
        return None

    def read(self, mac, target, dtype, index, configuration=0):
        """(descriptor or None, status or None, round trip in ms or None)."""
        r = self.command(mac, target, READ_DESCRIPTOR, struct.pack("!HHHH", configuration, 0, dtype, index))
        if r is None:
            return None, None, None
        return (r[1][4:] if r[0] == SUCCESS else None), r[0], r[2]   # past configuration_index, reserved

    def set_name(self, mac, target, name):
        """SET_NAME of the entity_name: the response's status, else None."""
        r = self.command(mac, target, SET_NAME, struct.pack("!HHHH", ENTITY, 0, 0, 0) + name.encode().ljust(64, b"\0"))
        return r and r[0]


def discover(c, seconds):
    """Each entity's ENTITY_AVAILABLEs over `seconds`, after one ENTITY_DISCOVER for all."""
    c.send(ADP_MULTICAST, struct.pack("!BBH", 0xfa, 1, 56) + bytes(64))
    seen = {}
    start = time.monotonic()
    while (got := c.receive(start + seconds)) is not None:
        frame, data = got
        if data[0] != 0xfa or data[1] & 15 != 0 or len(data) < 68:
            continue
        at = round(time.monotonic() - start, 3)
        e = seen.setdefault(data[4:12].hex(), dict(mac=frame[6:12].hex(":"), adp_frames=0, first_s=at,
                                                  intervals_s=[]))
        if e["adp_frames"]:
            e["intervals_s"].append(round(at - e["last_s"], 3))
        e.update(adp_frames=e["adp_frames"] + 1, last_s=at, valid_time_s=2 * (data[2] >> 3),
                 entity_model_id=data[12:20].hex(), gptp_grandmaster_id=data[40:48].hex())
    return seen


def names(c, mac, target):
    """What an entity's ENTITY descriptor says, with the model name it refers to."""
    e, status, ms = c.read(mac, target, ENTITY, 0)
    out = dict(answered=status is not None, status=status, round_trip_ms=ms and round(ms, 2))
    if e is None or len(e) < 312:
        return out
    out.update(entity_name=cstr(e[48:112]), firmware_version=cstr(e[116:180]), model_name=None)
    # model_name_string: a localized string reference, the STRINGS descriptor
    # (offset from LOCALE 0's base_strings) in its top 13 bits, the string in
    # its low 3 (IEEE 1722.1-2021 7.2.1, 7.2.11, 7.2.12)
    ref, configuration = int.from_bytes(e[114:116], "big"), int.from_bytes(e[310:312], "big")
    if ref != 0xffff:
        locale = c.read(mac, target, LOCALE, 0, configuration)[0]
        if locale is not None and len(locale) >= 72:
            index = int.from_bytes(locale[70:72], "big") + (ref >> 3)
            strings = c.read(mac, target, STRINGS, index, configuration)[0]
            if strings is not None and len(strings) >= 4 + 64 * 7:
                out["model_name"] = cstr(strings[4 + 64 * (ref & 7):68 + 64 * (ref & 7)])
    return out


def diagnosis(local, remote, expected_missing, unanswered, name):
    if not local:
        return "no ADP from the local entity: the relay does not deliver the board's own AVDECC to this host"
    if local.get("status") != SUCCESS:
        return "the local entity advertises but does not answer READ_DESCRIPTOR: its AECP path to this host is lost"
    if not remote or expected_missing:
        return "no ADP from a remote entity: count the board's hops (avdecc-hops.sh) to find where it stops"
    if unanswered:
        return ("remote ADP arrives but its AECP responses do not: unicast to this host's MAC is lost "
                "between the board's eth0 and its usb0")
    if local.get("model_name") != name:
        return "the local model name is not the new default: the board runs an image without it"
    if local.get("entity_name") != name:
        return "the local entity_name differs from the default: a saved name; --set-name replaces it"
    return "every entity advertises and answers over this interface"


def inventory(args, s):
    expected = entity_list(args.expected) if args.expected else set()
    local = entity(args.local_entity)
    renamed = None
    with (args.output / "avdecc.pcap").open("wb") as pcap:
        pcap_header(pcap)
        c = Controller(s, pcap)
        seen = discover(c, args.seconds)
        for eid in sorted(seen, key=lambda e: e != local):
            seen[eid].update(names(c, bytes.fromhex(seen[eid]["mac"].replace(":", "")), bytes.fromhex(eid)))
        mine = seen.get(local, {})
        if args.set_name and mine.get("status") == SUCCESS and mine.get("entity_name") != args.name:
            mac = bytes.fromhex(mine["mac"].replace(":", ""))
            renamed = dict(before=mine["entity_name"], status=c.set_name(mac, bytes.fromhex(local), args.name))
            mine.update(names(c, mac, bytes.fromhex(local)))
    remote = sorted(set(seen) - {local})
    missing = sorted(expected - {local} - set(seen))
    unanswered = [e for e in remote if seen[e].get("status") != SUCCESS]
    checks = [("the local entity advertises over this interface (ADP)", local in seen),
              ("the local entity answers READ_DESCRIPTOR ENTITY", mine.get("status") == SUCCESS),
              (f"the local entity_name is '{args.name}'", mine.get("entity_name") == args.name),
              (f"the local model_name_string is '{args.name}'", mine.get("model_name") == args.name),
              ("a remote entity advertises over this interface, and every expected one", bool(remote) and not missing),
              ("every remote entity answers READ_DESCRIPTOR ENTITY", bool(remote) and not unanswered)]
    ok = all(passed for _, passed in checks)
    result = dict(pass_check=ok, checks=[dict(check=what, passed=passed) for what, passed in checks],
                  diagnosis=diagnosis(seen.get(local), remote, missing, unanswered, args.name),
                  controller=c.eid.hex(), local=local, expected=sorted(expected), expected_missing=missing,
                  renamed=renamed, entities=seen)
    (args.output / "entities.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if ok else 1


def flood(args, s):
    dst = bytes.fromhex(args.destination_mac.replace(":", ""))
    src = bytes.fromhex(Path(f"/sys/class/net/{args.interface}/address").read_text().strip().replace(":", ""))
    if len(dst) != 6 or dst[0] & 1:
        raise ValueError("give the device's unicast Ethernet MAC as destination")
    frames = []
    for size in (64, 1514):
        n = size - 14
        # RFC 2544 benchmarking addresses, never bench addresses. No listener
        # is required; the test measures forwarding and interference, not UDP.
        ip = struct.pack("!BBHHHBBHII", 0x45, 0, n, 0, 0, 1, 17, 0, 0xc6120001, 0xc6130001)
        csum = sum(struct.unpack("!10H", ip))
        while csum >> 16:
            csum = (csum & 0xffff) + (csum >> 16)
        ip = ip[:10] + struct.pack("!H", (~csum) & 0xffff) + ip[12:]
        udp = struct.pack("!HHHH", 49152, 49153, n - 20, 0)
        frames.append(dst + src + b"\x08\x00" + ip + udp + bytes(n - 28))
    count = octets = 0
    start = time.monotonic()
    while time.monotonic() - start < args.seconds:
        frame = frames[count % 2]
        s.send(frame)
        count += 1
        octets += len(frame)
    duration = time.monotonic() - start
    result = dict(seconds=duration, packets=count, pps=count / duration,
                  bits_per_second=octets * 8 / duration)
    result["sufficient_load"] = result["pps"] > 2000 and result["bits_per_second"] > 4000000
    (args.output / "flood.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result["sufficient_load"] else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("observe", "inventory", "flood"))
    ap.add_argument("--interface", required=True, help="USB-host NCM interface")
    ap.add_argument("--seconds", type=int, default=120, help="observe or flood time; inventory's ADP listening")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--expected", type=Path, help="one entity ID per line, independent RJ45 inventory")
    ap.add_argument("--local-entity", help="device's own AVDECC entity ID")
    ap.add_argument("--name", default=BRIDGE_NAME, help="inventory: the local entity_name and model name")
    ap.add_argument("--set-name", action="store_true",
                    help="inventory: SET_NAME the local entity_name to --name when it differs (saved on the device)")
    ap.add_argument("--destination-mac", help="device Ethernet MAC, for unicast flood")
    args = ap.parse_args()
    if args.seconds < 1:
        ap.error("seconds must be positive")
    if args.mode == "observe" and (not args.expected or not args.local_entity):
        ap.error("observe requires --expected and --local-entity")
    if args.mode == "inventory" and not args.local_entity:
        ap.error("inventory requires --local-entity")
    if args.mode == "inventory" and args.seconds < 20:
        ap.error("inventory needs 20 s or more: an entity advertises every 5 to 9 s")
    if len(args.name.encode()) > 64:
        ap.error("--name holds 64 bytes at most")
    if args.mode == "flood" and not args.destination_mac:
        ap.error("flood requires --destination-mac")
    args.output.mkdir(parents=True, exist_ok=False)
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)) as s:
        s.bind((args.interface, 0))
        return {"observe": observe, "inventory": inventory, "flood": flood}[args.mode](args, s)


if __name__ == "__main__":
    raise SystemExit(main())
