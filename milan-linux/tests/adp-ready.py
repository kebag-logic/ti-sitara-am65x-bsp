# SPDX-License-Identifier: Apache-2.0
"""Check Ethernet availability and the first probe against real MAAP on a veth."""
import contextlib
import select
import socket
import struct
import subprocess
import sys
import time

SCENARIO, CTRLD, CONFIG = sys.argv[1:]
TALKER = 0x020000FFFE0A0001
LISTENER = 0x020000FFFE0B0001
MAC = bytes.fromhex("0200000a0001")
CONTROLLER = 0x0011223344556677
SOURCES = 5  # the bridge's four AAF outputs and CRF


def capture(port):
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x22F0))
    sock.bind((port, 0))
    return sock


@contextlib.contextmanager
def daemon(port):
    proc = subprocess.Popen([CTRLD, "-i", port, "-g", "none", "-N", "none", "-n",
                             "-e", CONFIG, "-d", port + "-dp", "-m", port + "-media"])
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def receive(sockets, peers):
    if any(p.poll() is not None for p in peers):
        raise RuntimeError("test daemon exited")
    for sock in select.select(sockets, [], [], 0.05)[0]:
        frame = sock.recv(2048)
        if frame[6:12] == MAC and frame[12:14] == b"\x22\xf0":
            yield sock, frame


def available(frame):
    return frame[14:16] == b"\xfa\x00" and int.from_bytes(frame[18:26], "big") == TALKER


def acmp(sock, message, source, seq):
    pdu = struct.pack(">BBHQQQQHH6xHHHHH", 0xFC, message, 44, 0, CONTROLLER, TALKER,
                      LISTENER, source, 0, 0, seq, 0, 0, 0)
    sock.send(bytes.fromhex("91e0f0010000") + sock.getsockname()[4] + b"\x22\xf0" + pdu)


def observe(sock, peers, contest=False, bind=True):
    start = time.monotonic()
    reservation = None
    announced = None
    probed = False
    conflicts = 0
    last_conflict = -1.0
    replies = set()
    listener_reply = False
    while time.monotonic() - start < 12:
        for _, frame in receive([sock], peers):
            elapsed = time.monotonic() - start
            if frame[14:16] == b"\xfe\x01" and contest and last_conflict + 0.25 < elapsed < 4.5:
                # The peer already holds the proposed range. Make MAAP choose again.
                other = bytearray(frame)
                other[6:12] = sock.getsockname()[4]
                other[15] = 3
                sock.send(other)
                conflicts += 1
                last_conflict = elapsed
            if frame[14:16] == b"\xfe\x03":
                reservation = int.from_bytes(frame[26:32], "big")
                assert int.from_bytes(frame[32:34], "big") >= SOURCES
                if contest and elapsed < 4.5:
                    raise RuntimeError("failed to hold off the reservation")
            if available(frame) and announced is None:
                # Discovery does not wait for MAAP (the entity is available
                # before its destinations are claimed): ENTITY_AVAILABLE may
                # come first, and the probes go once both are seen.
                announced = elapsed
            if announced is not None and reservation is not None and not probed:
                probed = True
                for source in range(SOURCES):
                    acmp(sock, 0, source, 500 + source)
                if bind:
                    acmp(sock, 6, 0, 600)  # real listener sink 0 probes talker source 0
            if frame[14:16] == b"\xfc\x01" and int.from_bytes(frame[34:42], "big") == TALKER:
                if int.from_bytes(frame[42:50], "big") != LISTENER:
                    raise RuntimeError("unexpected listener in PROBE_TX_RESPONSE")
                status = frame[16] >> 3
                if status:
                    raise RuntimeError(f"refused PROBE_TX_RESPONSE, status {status}")
                source = int.from_bytes(frame[50:52], "big")
                seq = int.from_bytes(frame[62:64], "big")
                assert reservation is not None and int.from_bytes(frame[54:60], "big") == reservation + source
                if seq == 500 + source:
                    replies.add(source)
                elif source == 0:
                    listener_reply = True
        if announced is not None and replies == set(range(SOURCES)) and (not bind or listener_reply):
            if contest and not conflicts:
                raise RuntimeError("missing conflict injection")
            print(f"PASS {SCENARIO} EA {announced:.3f}s, {len(replies)} addressed sources,"
                  f" conflicts {conflicts}, listener probe {listener_reply}", flush=True)
            return
    raise RuntimeError(f"{SCENARIO}: timeout, EA {announced}, source replies {replies}, listener {listener_reply}")


with contextlib.ExitStack() as stack:
    wire = stack.enter_context(capture("controller"))
    usb = stack.enter_context(capture("usb-host")) if SCENARIO.endswith("late") else None
    peers = [stack.enter_context(daemon(port)) for port in ("listener", "talker")]
    if usb:
        deadline = time.monotonic() + 6
        seen = False
        while not seen and time.monotonic() < deadline:
            for interface, frame in receive([wire, usb], peers):
                if available(frame):
                    assert interface == usb, "advertised on disconnected Ethernet"
                    seen = True
        assert seen, "no USB ENTITY_AVAILABLE without Ethernet carrier"
        print("PASS USB ENTITY_AVAILABLE without Ethernet carrier", flush=True)
        subprocess.run(["ip", "link", "set", "p-talker", "up"], check=True)
    observe(wire, peers, contest=SCENARIO.startswith("contested"), bind=SCENARIO != "flap")
    if SCENARIO == "flap":
        subprocess.run(["ip", "link", "set", "p-talker", "down"], check=True)
        time.sleep(0.5)
        subprocess.run(["ip", "link", "set", "p-talker", "up"], check=True)
        observe(wire, peers)
