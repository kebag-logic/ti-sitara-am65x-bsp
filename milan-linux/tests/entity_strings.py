#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""entity_strings.py - milan-ctrld's ENTITY firmware_version and serial_number at their field's size.

Each is a 64-octet string field (IEEE 1722.1-2021 7.2.1), NUL-padded, with no NUL when the value fills it.
milan-bridge.sh gives milan-ctrld the release (-F) and the USB gadget's serial number (-S, TDM8_SERIAL), which
an owner may set longer than 64 octets: milan-ctrld must still start, and keep the value's first 64 octets,
cut before a UTF-8 character that would not fit whole, with a warning. Each case starts milan-ctrld, reads
ENTITY 0 over AECP from the other end of a veth pair, and stops it.

Usage (in a private network namespace, run-netns-entity-strings.sh): entity_strings.py --dut veth0
--peer veth1 --ctrld BIN --entity FILE --tmp DIR
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import signal
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("aecp", HERE / "aecp.py")
aecp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aecp)
peer = aecp.peer

FIELD = 64
CUT = "the ENTITY's field 64: its first"
CASES = [
    # (what, -F, -S): 70 octets of ASCII; 63 octets then a 2-octet character across the field's end
    ("both longer than the field", "3.96.12-" + "f" * 62, "S" * 63 + "é" + "tail1"),
    # a value of exactly 64 octets fills the field, with no NUL and no warning
    ("a serial_number of exactly 64 octets", aecp.FIRMWARE_VERSION, "0123456789abcdef" * 4),
]


def field(value: str) -> bytes:
    """the field milan-ctrld must give: the value's first 64 octets, not ending inside a character"""
    b = value.encode()
    if len(b) > FIELD:
        b = b[:FIELD]
        while b and (value.encode()[len(b)] & 0xC0) == 0x80:
            b = b[:-1]
    return b + b"\0" * (FIELD - len(b))


def run_case(g, a, n: int, what: str, firmware: str, serial: str) -> None:
    probe = peer.socket.socket(peer.socket.AF_PACKET, peer.socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    shm, media_name, gptp_name = (f"/milan-dp-strings-{os.getpid()}-{n}", f"/milan-media-strings-{os.getpid()}-{n}",
                                  f"flexptpd-strings-{os.getpid()}-{n}")
    ptp = aecp.Flexptpd(gptp_name, eid)
    media = aecp.FakeMedia(media_name)
    wire = peer.Wire(a.peer, dut_mac)
    c = aecp.Controller(wire, dut_mac, eid, (peer.CONTROLLER,))
    logpath = os.path.join(a.tmp, f"ctrld-strings-{n}.log")
    log = open(logpath, "w")
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm, "-m", media_name,
                             "-N", os.path.join(a.tmp, f"journal-strings-{n}.bin"), "-F", firmware, "-S", serial,
                             "-n"], stdout=log, stderr=log)
    try:
        up = wire.wait(peer.is_sub(peer.SUB_ADP, peer.ADP_AVAILABLE), 7.0)
        if not g.check(f"{what}: milan-ctrld starts (-F {len(firmware.encode())} octets, -S "
                       f"{len(serial.encode())} octets)", up is not None and proc.poll() is None,
                       f"rc {proc.poll()}"):
            return
        r = c.read(aecp.D_ENTITY, 0)
        e = r["payload"][4:] if r is not None and r["status"] == aecp.SUCCESS else b""
        g.check(f"{what}: ENTITY firmware_version, octets 116-179", e[116:180] == field(firmware),
                repr(e[116:180]))
        g.check(f"{what}: ENTITY serial_number, octets 244-307", e[244:308] == field(serial), repr(e[244:308]))
        log.flush()
        warned = sorted(line.split(":", 1)[0].strip() for line in open(logpath) if CUT in line)
        want = sorted(f"-{o}" for o, v in (("F", firmware), ("S", serial)) if len(v.encode()) > FIELD)
        g.check(f"{what}: a warning for each value cut, none otherwise", warned == want, f"{warned} vs {want}")
        proc.send_signal(signal.SIGTERM)
        rc = aecp.wait_exit(proc, 5)
        g.check(f"{what}: milan-ctrld exits 0", rc == 0, f"rc {rc}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        c.stop = True
        wire.stop = True
        ptp.close()
        media.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
        log.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    for n, (what, firmware, serial) in enumerate(CASES):
        run_case(g, a, n, what, firmware, serial)
    print(f"entity-strings: {'PASS' if g.failed == 0 else 'FAIL'} ({g.failed} failed)")
    if g.failed:
        for n in range(len(CASES)):
            p = os.path.join(a.tmp, f"ctrld-strings-{n}.log")
            if os.path.exists(p):
                print(f"--- milan-ctrld log, case {n} ---")
                print(open(p).read())
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
