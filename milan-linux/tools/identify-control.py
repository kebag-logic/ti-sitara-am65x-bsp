#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# Usage: identify-control.py --interface IFACE --entity-id HEX --mac MAC
#        [--index INDEX] [--seconds SECONDS] {get|set0|set255|watch|timeout}
# Requires raw-socket privilege. Prints values or unsolicited notifications.

"""Wire-level IDENTIFY observer, run on a controller interface facing the entity.
No fixed addresses. get prints only 0 or 255; set0/set255 also read back.
watch registers for unsolicited notifications and deregisters on exit.
"""
import argparse
import socket
import struct
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--entity-id", required=True, type=lambda text: int(text, 16))
    parser.add_argument("--mac", required=True, help="entity MAC, colon-separated")
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("action", choices=("get", "set0", "set255", "watch", "timeout"))
    args = parser.parse_args()
    control_socket = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x22f0))
    control_socket.bind((args.interface, 0))
    source_mac = control_socket.getsockname()[4]
    destination_mac = bytes.fromhex(args.mac.replace(":", ""))
    if len(destination_mac) != 6:
        parser.error("MAC must be 6 octets")
    controller = int.from_bytes(source_mac[:3] + b"\xff\xfe" + source_mac[3:], "big")
    sequence = 0
    def decode(frame):
        # Keep a watcher registered across the 30..60 s liveness probe interval.
        if (len(frame) >= 38 and frame[6:12] == destination_mac and
                frame[12:16] == b"\x22\xf0\xfb\x00" and
                struct.unpack_from(">QQ", frame, 18) == (controller, args.entity_id) and
                frame[36:38] == b"\x00\x03"):
            reply = destination_mac + source_mac + frame[12:15] + b"\x01" + frame[16:38]
            control_socket.send(reply)
            return None
        if len(frame) < 38 or frame[6:12] != destination_mac or frame[12:16] != b"\x22\xf0\xfb\x01":
            return None
        payload_length = int.from_bytes(frame[16:18], "big") & 0x7ff
        if payload_length < 12 or len(frame) < 26 + payload_length:
            return None
        target, controller_id, serial, command_type = struct.unpack_from(">QQHH", frame, 18)
        if target != args.entity_id or controller_id != controller:
            return None
        return serial, command_type, frame[16] >> 3, frame[38:26+payload_length]
    def command(command_type, payload=b""):
        nonlocal sequence
        sequence = (sequence + 1) & 0xffff
        frame = destination_mac + source_mac + b"\x22\xf0\xfb\x00" + struct.pack(">HQQHH", 12 + len(payload), args.entity_id, controller, sequence, command_type) + payload
        control_socket.send(frame)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            control_socket.settimeout(max(.001, deadline-time.monotonic()))
            try:
                response = decode(control_socket.recv(2048))
            except socket.timeout:
                break
            if response and response[0] == sequence and response[1] == command_type:
                if response[2] != 0:
                    raise RuntimeError(f"AECP status {response[2]}")
                return response[3]
        raise RuntimeError("AECP timeout")
    def value(payload):
        if len(payload) != 5 or payload[:4] != struct.pack(">HH", 26, args.index) or payload[4] not in (0, 255):
            raise RuntimeError("malformed IDENTIFY response")
        return payload[4]
    try:
        if args.action == "timeout":
            if args.seconds <= 0:
                raise RuntimeError("--seconds must be the configured positive timeout")
            command(0x24)
            try:
                control = struct.pack(">HH", 26, args.index)
                if value(command(0x19, control)) != 0:
                    raise RuntimeError("IDENTIFY must be off before timeout acceptance")
                descriptor = command(0x04, struct.pack(">HHHH", 0, 0, 26, args.index))
                if len(descriptor) < 113 or int.from_bytes(descriptor[94:98], "big") != int(args.seconds * 1_000_000):
                    raise RuntimeError("CONTROL.reset_time does not match --seconds")
                began = time.monotonic()
                if value(command(0x18, control + b"\xff")) != 255:
                    raise RuntimeError("SET255 failed")
                print("IDENTIFY_ON", flush=True)
                end = began + args.seconds + 3
                found = False
                while time.monotonic() < end:
                    control_socket.settimeout(min(.5, max(.001, end-time.monotonic())))
                    try:
                        response = decode(control_socket.recv(2048))
                    except socket.timeout:
                        continue
                    if response and response[1] == 0x8018 and response[2] == 0:
                        observed = value(response[3])
                        print(f"unsolicited SET_CONTROL sequence={response[0]} value={observed}", flush=True)
                        if observed == 0:
                            elapsed = time.monotonic() - began
                            if elapsed < args.seconds - .25:
                                raise RuntimeError("IDENTIFY reset before its advertised timeout")
                            found = True
                            break
                if not found or value(command(0x19, control)) != 0:
                    raise RuntimeError("missing timeout notification or GET_CONTROL did not return 0")
                print(f"PASS: timeout notification and GET_CONTROL=0 after {elapsed:.3f}s", flush=True)
            finally:
                command(0x25)
        elif args.action == "watch":
            command(0x24)
            try:
                end = time.monotonic() + args.seconds
                while time.monotonic() < end:
                    control_socket.settimeout(min(.5, max(.001, end-time.monotonic())))
                    try:
                        response = decode(control_socket.recv(2048))
                    except socket.timeout:
                        continue
                    if response and response[1] == 0x8018 and response[2] == 0:
                        print(f"unsolicited SET_CONTROL sequence={response[0]} value={value(response[3])}", flush=True)
            finally:
                command(0x25)
        else:
            if args.action != "get":
                command(0x18, struct.pack(">HHB", 26, args.index, 255 if args.action == "set255" else 0))
            print(value(command(0x19, struct.pack(">HH", 26, args.index))))
    except (OSError, RuntimeError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    finally:
        control_socket.close()


if __name__ == "__main__":
    main()
