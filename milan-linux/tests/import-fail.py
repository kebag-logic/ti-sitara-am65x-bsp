# SPDX-License-Identifier: Apache-2.0
"""milan-ctrld starts, and answers AECP, whatever the previous model left.

usage (inside run-netns-import-fail.sh): import-fail.py <milan-ctrld> <entity.conf>

For each predecessor journal below, milan-ctrld starts on a fresh directory with
the current model's journal absent, and a controller's AECP READ_DESCRIPTOR of
the ENTITY must get its response:

  - never edited (both slots erased): carried, the model's journal is created;
  - cut short, foreign bytes, another board's model: the import fails, the
    entity comes up with its defaults, keeps its state in memory alone, and
    leaves the predecessor as it was and creates no journal, so the next boot
    tries again. It says so in <journal>.unsaved, and keeps MAAP's file
    beside the journal path all the same;
  - a stale <journal>.unsaved goes once a boot saves again.
"""
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time

CTRLD, CONFIG = sys.argv[1:]
SLOT = 327680
CONTROLLER = 0x0011223344556677
conf = dict(l.split("=", 1) for l in Path(CONFIG).read_text().splitlines() if l and not l.startswith("#"))
MODEL = int(conf["entity_model_id"], 0)
OTHER = 0x024B4C534B000102 if MODEL >> 16 == 0x024B4C425042 else 0x024B4C4250420202
PREVIOUS = 0x024B4C4250420202 if MODEL >> 16 == 0x024B4C425042 else 0x024B4C534B000102


def header(model):
    # a KLJ3 container header of milan-ctrld's entity on this port (eth MAC
    # derived, as -i controller gives): enough for a model to be read, not valid
    return struct.pack("<5IQQI", 0x334a4c4b, 0x30000, 7, 0, 44, 0, model, 3)


CASES = {
    "never edited": (b"\xff" * (2 * SLOT), True),
    "cut short": (b"\xff" * 4096, False),
    "foreign bytes": (bytes(range(256)) * (2 * SLOT // 256), False),
}


def adp_entity(sock, proc, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            return None
        if select.select([sock], [], [], 0.1)[0]:
            frame = sock.recv(2048)
            if frame[12:14] == b"\x22\xf0" and frame[14] == 0xFA and frame[15] & 0x0F == 0:
                return frame[6:12], int.from_bytes(frame[18:26], "big")
    return None


def read_entity(sock, mac, entity, proc, timeout=5):
    seq = 0x1234
    payload = struct.pack(">HHHH", 0, 0, 0, 0)          # configuration 0, ENTITY 0
    pdu = struct.pack(">BBHQQHH", 0xFB, 0x00, 20, entity, CONTROLLER, seq, 0x0004) + payload
    sock.send(mac + sock.getsockname()[4] + b"\x22\xf0" + pdu)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            return False
        if select.select([sock], [], [], 0.1)[0]:
            frame = sock.recv(2048)
            if (frame[12:14] == b"\x22\xf0" and frame[14] == 0xFB and frame[15] & 0x0F == 1 and
                    int.from_bytes(frame[26:34], "big") == CONTROLLER and int.from_bytes(frame[34:36], "big") == seq):
                return (frame[16] >> 3) == 0                # SUCCESS
    return False


def run(name, content, carried):
    d = Path(tempfile.mkdtemp(prefix="import-fail-"))
    old = d / f"journal-{PREVIOUS:X}.bin"
    old.write_bytes(content)
    new = d / f"journal-{MODEL:X}.bin"
    flag = d / f"{new.name}.unsaved"
    if carried:
        flag.write_text("stale\n")
    log = open(d / "ctrld.log", "w")
    proc = subprocess.Popen([CTRLD, "-i", "controller", "-g", "none", "-N", str(new), "-n", "-e", CONFIG,
                             "-d", "/import-fail-dp", "-m", "/import-fail-media"], stdout=log, stderr=log)
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x22F0))
    sock.bind(("ctrl-peer", 0))
    ok = True
    try:
        found = adp_entity(sock, proc)
        answered = found is not None and read_entity(sock, found[0], found[1], proc)
        print(f"[{'PASS' if answered else 'FAIL'}] {name}: milan-ctrld up, AECP READ_DESCRIPTOR ENTITY answered")
        ok = answered
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
        log.close()
    text = (d / "ctrld.log").read_text()
    if carried:
        good = new.exists() and old.read_bytes() == content and not flag.exists()
        print(f"[{'PASS' if good else 'FAIL'}] {name}: carried, the model's journal created, the predecessor kept, "
              "no .unsaved flag")
    else:
        good = (not new.exists() and old.read_bytes() == content and "in memory alone" in text and
                not (d / f"{old.name}.migrated").exists())
        print(f"[{'PASS' if good else 'FAIL'}] {name}: in memory alone, no journal created, the predecessor untouched")
        said = flag.exists() and "settings are not saved" in flag.read_text()
        print(f"[{'PASS' if said else 'FAIL'}] {name}: the reason in {flag.name}: "
              f"{flag.read_text().strip() if flag.exists() else 'absent'}")
        maap = (d / f"{new.name}.maap").exists()
        print(f"[{'PASS' if maap else 'FAIL'}] {name}: MAAP's file kept beside the journal path")
        good = good and said and maap
    if not (ok and good):
        print(text[-2000:])
    return ok and good


CASES["another model's header"] = (header(OTHER).ljust(2 * SLOT, b"\xff"), False)
failed = 0
for case, (blob, carried) in CASES.items():
    if not run(case, blob, carried):
        failed += 1
print(f"import-fail: {'PASS' if failed == 0 else 'FAIL'} ({failed} failed)")
sys.exit(1 if failed else 0)
