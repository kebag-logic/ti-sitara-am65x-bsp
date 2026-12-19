#!/usr/bin/env python3
# Usage: run through run-netns-aecp.sh; python3 aecp.py --help lists direct inputs.
# Requires its isolated network namespace and built control daemon.
# Output: protocol assertions, retained logs and a nonzero failure exit.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""aecp.py - enumerate milan-ctrld's entity over AECP from the other end of a veth pair.

A controller on the peer side of the pair, inside the network namespace
run-netns-aecp.sh makes, enumerates the entity the way a Milan controller does
and grades every answer against IEEE 1722.1-2021 clauses 7 and 9 and Milan
v1.2 section 5.4:

  READ_DESCRIPTOR  ENTITY, then CONFIGURATION 0, then every descriptor its
                   descriptor_counts list, each answered with its own type and
                   index, and the ones the board's inventory is about read
                   field by field: the pinned entity_model_id, this board's
                   run-time identity in ENTITY and AVB_INTERFACE, STREAM_INPUT
                   and STREAM_OUTPUT 0 to 3 AAF 48 kHz 32-bit with 8 channels each, STREAM_INPUT and STREAM_OUTPUT 4 CRF, the CRF
                   CLOCK_SOURCE on STREAM_INPUT 4 and one on each AAF input,
                   one STREAM_PORT per AAF stream with 10 clusters, in and out
                   (the last two of each "Loopback In 01" and "Loopback In 02" or
                   "Loopback Out 01" and "Loopback Out 02", the stream-port
                   loopback's), every one with dynamic maps (no AUDIO_MAP,
                   Milan v1.2 5.3.3.9)
  identity         the DUT's MAC differs from the generated placeholder, so
                   ENTITY, AVB_INTERFACE and ADP carry it only if milan-ctrld
                   wrote it into its image at run time
  Milan MVU        GET_MILAN_INFO with TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING, SET and
                   GET_SYSTEM_UNIQUE_ID
  ownership        ACQUIRE_ENTITY (NOT_SUPPORTED, Milan v1.2 5.4.2.1), LOCK_ENTITY
                   and a second controller refused while it holds, ENTITY_AVAILABLE
  the 5.4 set      the commands milan-fpga's AECP implements (aecp_commands.c),
                   with what the board answers through the face (aecp_far.h):
                   GET/SET_CONFIGURATION, GET/SET_STREAM_FORMAT,
                   GET_STREAM_INFO (an output's presentation time offset, always
                   valid), SET_STREAM_INFO and the datapath's pto, GET/SET_NAME,
                   GET/SET_SAMPLING_RATE,
                   GET/SET_CLOCK_SOURCE, GET/SET_CONTROL (IDENTIFY),
                   START/STOP_STREAMING, GET_AVB_INFO, GET_AS_PATH, GET_COUNTERS
                   (the media block's counters), GET_AUDIO_MAP, ADD/REMOVE_AUDIO_MAPPINGS
                   on the input and the output ports (the loopback's clusters
                   too, one source for a Loopback In), refused until milan-mediad
                   routes that direction by the maps, checked mapping by mapping,
                   published in the datapath block and notified,
                   GET_DYNAMIC_INFO, REBOOT, REGISTER/DEREGISTER_UNSOLICITED_
                   NOTIFICATION and an unsolicited notification; GET_COUNTERS
                   of each stream as the media block marks it, none valid where
                   it marks none, and zero for a binding milan-mediad has not
                   yet zeroed them for (Milan v1.2 5.3.8.10)
  ACMP             BIND_RX (CONNECT_RX_COMMAND) on STREAM_INPUT 0 and on
                   STREAM_INPUT 4 (CRF), each probing its talker and settling, seen in
                   the datapath block and in GET_STREAM_INFO, then UNBIND_RX
  gPTP faults      a flexptpd that stops updating its block, one whose seq
                   stays odd, one replaced by a new block, live or not: asCapable
                   cleared when the status expires and back with updates, while
                   CLOCK_DOMAIN LOCKED/UNLOCKED never move on INTERNAL

It plays flexptpd (a status block with a grandmaster one step away) and
milan-mediad (a media block with known counters), as peer.py does.

Usage (as root in the namespace): aecp.py --dut veth0 --peer veth1 --ctrld BIN --dp BIN --entity FILE --tmp DIR
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import mmap
import os
import re
import signal
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True     # peer.py is loaded from the tree; nothing is cached beside it
_spec = importlib.util.spec_from_file_location("peer", HERE / "peer.py")
peer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(peer)

SUB_AECP = 0xFB
AEM_CMD, AEM_RSP, MVU_CMD, MVU_RSP = 0, 1, 6, 7
MILAN_PROTOCOL = bytes.fromhex("001bc50ac100")
# IEEE 1722.1-2021 Table 7-125 (command codes) and Table 7-126 (status codes)
ACQUIRE, LOCK, ENTITY_AVAILABLE, CONTROLLER_AVAILABLE, READ_DESCRIPTOR = 0x00, 0x01, 0x02, 0x03, 0x04
SET_CONFIGURATION, GET_CONFIGURATION, SET_STREAM_FORMAT, GET_STREAM_FORMAT = 0x06, 0x07, 0x08, 0x09
GET_STREAM_INFO, SET_NAME, GET_NAME = 0x0F, 0x10, 0x11
SET_SAMPLING_RATE, GET_SAMPLING_RATE, SET_CLOCK_SOURCE, GET_CLOCK_SOURCE = 0x14, 0x15, 0x16, 0x17
SET_CONTROL, GET_CONTROL, START_STREAMING, STOP_STREAMING = 0x18, 0x19, 0x22, 0x23
SET_STREAM_INFO = 0x0E
REGISTER_UNSOL, DEREGISTER_UNSOL = 0x24, 0x25
GET_AVB_INFO, GET_AS_PATH, GET_COUNTERS, REBOOT = 0x27, 0x28, 0x29, 0x2A
GET_AUDIO_MAP, ADD_AUDIO_MAPPINGS, REMOVE_AUDIO_MAPPINGS, GET_DYNAMIC_INFO = 0x2B, 0x2C, 0x2D, 0x4B
SUCCESS, NOT_IMPLEMENTED, NO_SUCH_DESCRIPTOR, ENTITY_LOCKED, BAD_ARGUMENTS, NOT_SUPPORTED = 0, 1, 2, 3, 7, 11
# IEEE 1722.1-2021 Table 7-1
D_ENTITY, D_CONFIGURATION, D_AUDIO_UNIT, D_STREAM_INPUT, D_STREAM_OUTPUT = 0x00, 0x01, 0x02, 0x05, 0x06
D_AVB_INTERFACE, D_CLOCK_SOURCE, D_CONTROL, D_STREAM_PORT_INPUT, D_STREAM_PORT_OUTPUT = 0x09, 0x0A, 0x1A, 0x0E, 0x0F
D_CLOCK_DOMAIN, D_AUDIO_CLUSTER, D_AUDIO_MAP = 0x24, 0x14, 0x17
D_LOCALE, D_STRINGS = 0x0C, 0x0D

MODEL_ID = int(dict(line.split("=", 1) for line in (Path(__file__).resolve().parents[1] / "config/entity.conf").read_text().splitlines() if line and not line.startswith("#"))["entity_model_id"], 0)
# the product's name: the default entity_name and the model name
# (config/endstation_pb2_bridge.yaml entity.name), as the USB product string
ENTITY_NAME = "Kebag-logic - Bosphorus bridge"
# what milan-bridge.sh gives milan-ctrld for the ENTITY (IEEE 1722.1-2021 7.2.1): the release's VERSION as the
# firmware_version, and the USB gadget's serial number (TDM8_SERIAL) as the serial_number
FIRMWARE_VERSION = (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
SERIAL_NUMBER = f"{MODEL_ID:016X}-0a1b2c3d4e5f"
# the 4x4 + CRF model (config/endstation_pb2_bridge.yaml): AAF streams 0 to 3 each way, CRF 4 each way
AAF_CHANNELS = (8, 8, 8, 8)
# Every stream port has two clusters past its stream's 8, the stream-port loopback's (docs/avb-loopback.md): a
# STREAM_PORT_INPUT's "Loopback In 01" and "Loopback In 02" take the stream channels a controller maps onto them,
# a STREAM_PORT_OUTPUT's "Loopback Out 01" and "Loopback Out 02" carry them into the stream channels it maps
# them onto. The model maps them nowhere.
INPUT_CLUSTERS = (10, 10, 10, 10)
OUTPUT_CLUSTERS = (10, 10, 10, 10)
LOOPBACK_OFFSET = 8                                             # their first cluster offset in every port
# AUDIO_CLUSTER index: its object_name
LOOPBACK_CLUSTERS = {sum(INPUT_CLUSTERS[:p]) + LOOPBACK_OFFSET + k: f"Loopback In 0{k + 1}"
                     for p in range(4) for k in range(2)}
LOOPBACK_CLUSTERS.update({sum(INPUT_CLUSTERS) + sum(OUTPUT_CLUSTERS[:p]) + LOOPBACK_OFFSET + k: f"Loopback Out 0{k + 1}"
                          for p in range(4) for k in range(2)})
CRF_INDEX = 4
STREAMS = 5
CLOCK_SOURCES = 2 + len(AAF_CHANNELS)      # INTERNAL, CRF, each AAF input
AAF_8CH_48K = None          # read from the descriptor, then checked field by field
CRF_48K = 0x041060010000BB80                    # Milan v1.2 7.3.2 Table 7.1
CONTROLLER_B = 0x0200C0FFEE000002
TALKER_STREAM_AAF = 0x0200000000020000
TALKER_STREAM_CRF = 0x0200000000020001
GM = 0x3CC0C6FFFE0A0001
PORT_LISTENING = 1                              # flexPTP's PTP_BMCA_LISTENING (ptp_types.h)
BRIDGE_A, BRIDGE_B = 0x3CC0C6FFFE0C0001, 0x3CC0C6FFFE0C0002   # gPTP bridges between the grandmaster and the board
DEFAULT_PTO_NS = 2000000                        # Milan v1.2 5.3.7.6
MSRP_ACC_LAT_VALID = 0x20000000                 # GET_STREAM_INFO flags, Milan v1.2 Table 5.11
TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING = 0x2     # GET_MILAN_INFO features_flags, Milan v1.2 Table 5.20


# ---- AECPDUs ------------------------------------------------------------------------

def aecpdu(msg: int, target: int, controller: int, seq: int, cmd: int, payload: bytes = b"",
           status: int = 0) -> bytes:
    body = struct.pack(">QQHH", target, controller, seq, cmd) + payload
    return struct.pack(">BBH", SUB_AECP, msg, (status << 11) | (len(body) - 8)) + body


def mvupdu(target: int, controller: int, seq: int, cmd: int, payload: bytes = b"") -> bytes:
    body = struct.pack(">QQH", target, controller, seq) + MILAN_PROTOCOL + struct.pack(">H", cmd) + payload
    return struct.pack(">BBH", SUB_AECP, MVU_CMD, len(body) - 8) + body


def parse_aecp(p: bytes) -> dict:
    cdl = struct.unpack(">H", p[2:4])[0] & 0x7FF
    f = {"msg": p[1] & 0x0F, "status": p[2] >> 3, "cdl": cdl}
    f["target"], f["controller"], f["seq"] = struct.unpack(">QQH", p[4:22])
    if f["msg"] in (MVU_CMD, MVU_RSP):
        f["protocol"] = p[22:28]
        f["cmd"] = struct.unpack(">H", p[28:30])[0] & 0x7FFF
        f["payload"] = p[30:12 + cdl]
    else:
        word = struct.unpack(">H", p[22:24])[0]
        f["unsolicited"] = bool(word & 0x8000)
        f["cmd"] = word & 0x7FFF
        f["payload"] = p[24:12 + cdl]
    return f


def is_aecp(f: bytes) -> bool:
    return len(f) >= 38 and f[14] == SUB_AECP     # 14 + the 24-octet AEM header, unpadded on veth


def cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


class Controller:
    """An AECP controller on the peer side: sends commands, waits for their responses, answers the entity's
    CONTROLLER_AVAILABLE probes (Milan v1.2 5.4.5.3) for each controller id it plays."""

    def __init__(self, wire: peer.Wire, dut_mac: bytes, eid: int, ids: tuple[int, ...]):
        self.wire, self.dut_mac, self.eid, self.ids = wire, dut_mac, eid, ids
        self.seq = 0x100
        self.stop = False
        self.probes_answered = 0
        threading.Thread(target=self._probes, daemon=True).start()

    def _probes(self) -> None:
        seen = 0
        while not self.stop:
            with self.wire.lock:
                frames = self.wire.frames[seen:]
                seen = len(self.wire.frames)
            for _, f in frames:
                if not is_aecp(f):
                    continue
                q = parse_aecp(f[14:])
                if q["msg"] == AEM_CMD and q["cmd"] == CONTROLLER_AVAILABLE and q["target"] in self.ids:
                    self.wire.send(self.dut_mac, aecpdu(AEM_RSP, q["target"], self.eid, q["seq"],
                                                        CONTROLLER_AVAILABLE))
                    self.probes_answered += 1
            time.sleep(0.01)

    def command(self, cmd: int, payload: bytes = b"", controller: int = peer.CONTROLLER, timeout: float = 1.0,
                mvu: bool = False) -> tuple[dict | None, float]:
        self.seq = (self.seq + 1) & 0xFFFF
        seq = self.seq
        t = time.monotonic()
        pdu = (mvupdu(self.eid, controller, seq, cmd, payload) if mvu
               else aecpdu(AEM_CMD, self.eid, controller, seq, cmd, payload))
        self.wire.send(self.dut_mac, pdu)
        want = MVU_RSP if mvu else AEM_RSP

        def match(f: bytes) -> bool:
            if not is_aecp(f):
                return False
            q = parse_aecp(f[14:])
            return (q["msg"] == want and q["seq"] == seq and q["controller"] == controller and q["cmd"] == cmd
                    and not q.get("unsolicited", False))
        r = self.wire.wait(match, timeout, t)
        return (parse_aecp(r[1][14:]) if r else None), ((r[0] - t) if r else timeout)

    def read(self, dtype: int, index: int, configuration: int = 0) -> dict | None:
        r, _ = self.command(READ_DESCRIPTOR, struct.pack(">HHHH", configuration, 0, dtype, index))
        return r


# ---- milan-mediad's block, as media.h lays it out ----------------------------------------

class Counters(ctypes.Structure):
    _fields_ = [("valid", ctypes.c_uint32), ("binds", ctypes.c_uint32), ("value", ctypes.c_uint32 * 12),
                ("sample_ns", ctypes.c_uint64)]


class Talker(ctypes.Structure):
    _fields_ = [("active", ctypes.c_uint8), ("locked", ctypes.c_uint8), ("transport", ctypes.c_uint8),
                ("huge", ctypes.c_uint8), ("pitch", ctypes.c_uint32), ("stream_id", ctypes.c_uint64),
                ("dest_mac", ctypes.c_uint64),
                ("t0", ctypes.c_uint64), ("frames_tx", ctypes.c_uint64), ("stream_starts", ctypes.c_uint64),
                ("stream_stops", ctypes.c_uint64), ("underruns", ctypes.c_uint64), ("overruns", ctypes.c_uint64),
                ("late", ctypes.c_uint64), ("send_errors", ctypes.c_uint64), ("level_target", ctypes.c_int32),
                ("level_min", ctypes.c_int32), ("level_max", ctypes.c_int32), ("level_avg_milli", ctypes.c_int32),
                ("late_max_ns", ctypes.c_int32), ("pto_ns", ctypes.c_uint32), ("late_worst_ns", ctypes.c_int32),
                ("late_worst_wake_ns", ctypes.c_int32), ("late_last_ns", ctypes.c_uint64), ("skipped", ctypes.c_uint64),
                ("milan", Counters)]


class Listener(ctypes.Structure):
    _fields_ = [("active", ctypes.c_uint8), ("locked", ctypes.c_uint8), ("transport", ctypes.c_uint8),
                ("huge", ctypes.c_uint8),
                ("pitch", ctypes.c_uint32), ("stream_id", ctypes.c_uint64), ("frames_rx", ctypes.c_uint64),
                ("seq_mismatch", ctypes.c_uint64), ("late_timestamp", ctypes.c_uint64),
                ("early_timestamp", ctypes.c_uint64), ("unsupported_format", ctypes.c_uint64),
                ("media_locked", ctypes.c_uint64), ("media_unlocked", ctypes.c_uint64),
                ("jumps", ctypes.c_uint64), ("stream_interrupted", ctypes.c_uint64),
                ("timestamp_uncertain", ctypes.c_uint64), ("media_restarts", ctypes.c_uint64),
                ("underruns", ctypes.c_uint64), ("align_min_ns", ctypes.c_int32), ("align_max_ns", ctypes.c_int32),
                ("align_avg_ns", ctypes.c_int32), ("margin_min_ns", ctypes.c_int32), ("in_flight_ns", ctypes.c_int64),
                ("xsk_drops", ctypes.c_uint64), ("milan", Counters)]


class Crf(ctypes.Structure):
    _fields_ = [("active", ctypes.c_uint8), ("locked", ctypes.c_uint8), ("pad", ctypes.c_uint8 * 6),
                ("stream_id", ctypes.c_uint64)] + [(k, ctypes.c_uint64) for k in (
                    "pdus", "seq_mismatch", "late_timestamp", "early_timestamp", "unsupported_format",
                    "timestamp_uncertain", "media_restarts", "media_locked", "media_unlocked", "stream_interrupted",
                    "grid_breaks")] + [("rate_ppb", ctypes.c_int64), ("step_err_max_ns", ctypes.c_int32),
                                       ("margin_min_ns", ctypes.c_int32), ("milan", Counters)]


class CrfTx(ctypes.Structure):
    _fields_ = [("active", ctypes.c_uint8), ("pad", ctypes.c_uint8 * 7), ("stream_id", ctypes.c_uint64),
                ("dest_mac", ctypes.c_uint64), ("pdus", ctypes.c_uint64), ("send_errors", ctypes.c_uint64),
                ("stream_starts", ctypes.c_uint64), ("stream_stops", ctypes.c_uint64), ("milan", Counters)]


class Clock(ctypes.Structure):
    _fields_ = [("source", ctypes.c_uint8), ("locked", ctypes.c_uint8), ("pad", ctypes.c_uint8 * 6),
                ("rate_ppb", ctypes.c_int64), ("restarts", ctypes.c_uint64)]


class Playout(ctypes.Structure):
    _fields_ = [("active", ctypes.c_uint8), ("locked", ctypes.c_uint8), ("pad", ctypes.c_uint8 * 2),
                ("pitch", ctypes.c_uint32)] + [(k, ctypes.c_uint64) for k in (
                    "frames", "underruns", "placements", "jumps")] + [(k, ctypes.c_int32) for k in (
                    "err_min_ns", "err_max_ns", "err_avg_ns", "queue_frames")] + [("in_flight_ns", ctypes.c_int64), ("post_ns", ctypes.c_int64)]


MAX_AAF = 4  # media.h MILAN_MEDIA_MAX_AAF


class DiagValue(ctypes.Structure):
    _fields_ = [("count", ctypes.c_uint64), ("last_ns", ctypes.c_uint64)]


class Media(ctypes.Structure):
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32), ("seq", ctypes.c_uint32),
                ("writer_pid", ctypes.c_uint32), ("diag_start_ns", ctypes.c_uint64),
                ("diag_snapshot_ns", ctypes.c_uint64), ("diag", (DiagValue * 8) * (MAX_AAF + 1)),
                ("gptp_rate_ppb", ctypes.c_int64),
                ("gptp_residual_ns", ctypes.c_int64), ("gptp_calibrated", ctypes.c_uint8),
                ("pad", ctypes.c_uint8 * 7), ("n_talkers", ctypes.c_uint32), ("n_listeners", ctypes.c_uint32),
                ("talker", Talker * MAX_AAF), ("listener", Listener * MAX_AAF), ("crf", Crf),
                ("crf_tx", CrfTx), ("clock", Clock), ("playout", Playout), ("maps_supported", ctypes.c_uint8),
                ("pad_maps", ctypes.c_uint8 * 3), ("map_seq", ctypes.c_uint32),
                ("talker_maps_supported", ctypes.c_uint8), ("pad_talker_maps", ctypes.c_uint8 * 3),
                ("talker_map_seq", ctypes.c_uint32), ("crf_tx_pto_ns", ctypes.c_uint32), ("pad_end", ctypes.c_uint32)]


# The Milan counters the fake block holds, quadlet by quadlet (media.h; Milan v1.2 Tables 5.16, 5.17)
SI0_VALUES = {0: 3, 1: 2, 2: 8, 3: 2, 4: 7, 5: 9, 8: 5, 9: 3, 10: 4, 11: 11}
SI1_VALUES = {0: 1, 1: 1, 2: 1, 3: 4, 4: 2, 5: 6, 8: 3, 9: 5, 10: 7, 11: 20}
SO0_VALUES = {0: 2, 1: 1, 2: 0, 3: 0, 4: 42}


class FakeMedia:
    """milan-mediad's media block (MED1, version 11) with chosen Milan counters: four AAF outputs and inputs, the
    first of each counted, the CRF input after them, every output at the default presentation time offset."""

    def __init__(self, name: str):
        self.path = "/dev/shm" + name
        size = ctypes.sizeof(Media)
        # A prior ctrld may still map this name. Unlink preserves that inode;
        # exclusive creation can never truncate a reader's live mapping.
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        with open(self.path, "xb") as f:
            f.write(b"\0" * size)
        self.f = open(self.path, "r+b")
        self.map = mmap.mmap(self.f.fileno(), size)
        self.m = Media.from_buffer(self.map)
        self.m.magic, self.m.version, self.m.writer_pid = 0x3144454D, 11, os.getpid()
        # the 4x4 + CRF model's media plane: four AAF outputs and inputs, the CRF input after them (index 4)
        self.m.n_talkers, self.m.n_listeners = len(AAF_CHANNELS), len(AAF_CHANNELS)
        self.set(listener=dict(frames_rx=8000, seq_mismatch=2, media_locked=3, media_unlocked=2),
                 talker=dict(frames_tx=16000, stream_starts=2, stream_stops=1))
        self.counters("listener", 0xF3F, 0, SI0_VALUES)
        self.counters("crf", 0xF3F, 0, SI1_VALUES)
        self.counters("talker", 0x1F, 0, SO0_VALUES)
        self.set_pto(DEFAULT_PTO_NS)

    def set(self, listener: dict | None = None, talker: dict | None = None) -> None:
        self.m.seq += 1
        for k, v in (listener or {}).items():
            setattr(self.m.listener[0], k, v)
        for k, v in (talker or {}).items():
            setattr(self.m.talker[0], k, v)
        self.m.seq += 1

    def routes_maps(self, on: bool) -> None:
        """maps_supported: milan-mediad routes every AAF input by the datapath block's input maps."""
        self.m.seq += 1
        self.m.maps_supported = 1 if on else 0
        self.m.seq += 1

    def sends_by_maps(self, on: bool) -> None:
        """talker_maps_supported: milan-mediad's talker sends every AAF output by the datapath block's output maps."""
        self.m.seq += 1
        self.m.talker_maps_supported = 1 if on else 0
        self.m.seq += 1

    def set_pto(self, ns: int) -> None:
        """The presentation time offset every output uses, as milan-mediad reports it."""
        self.m.seq += 1
        for k in range(len(AAF_CHANNELS)):
            self.m.talker[k].pto_ns = ns
        self.m.crf_tx_pto_ns = ns
        self.m.seq += 1

    def counters(self, which: str, valid: int, binds: int, values: dict) -> None:
        self.m.seq += 1
        s = getattr(self.m, which)
        c = (s[0] if which in ("listener", "talker") else s).milan
        c.valid, c.binds = valid, binds
        for q in range(12):
            c.value[q] = values.get(q, 0)
        self.m.seq += 1

    def close(self) -> None:
        del self.m
        self.map.close()
        try:
            current = os.stat(self.path)
            owned = os.fstat(self.f.fileno())
            if (current.st_dev, current.st_ino) == (owned.st_dev, owned.st_ino):
                os.unlink(self.path)
        except FileNotFoundError:
            pass
        self.f.close()


class Flexptpd(peer.FakeFlexptpd):
    """peer.py's status block, its grandmaster one step away (the master's Announce stepsRemoved 0), with the
    faults of a flexptpd that stops, sticks mid-write or is replaced.

    While `listening` is set, it publishes a port that has selected no grandmaster yet. flexptpd does that
    while its link is down or not asCapable, and while it listens before it takes the grandmaster role."""

    listening = False
    selected = None                 # the grandmaster last published, and how many changes of it
    gm_changes = 0

    def pause(self) -> None:
        """Stop updating; the block keeps its last consistent write."""
        self.stop = True
        time.sleep(0.15)

    def resume(self) -> None:
        self.stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def stick_odd(self) -> None:
        """A writer gone mid-copy: seq left odd, the status unchanged."""
        self.pause()
        self.seq += 1
        self.map[0:peer.SHM_HEADER.size] = self.header()

    def unstick(self) -> None:
        self.seq += 1
        self._write()
        self.resume()

    def replace(self, live: bool) -> None:
        """A new flexptpd's block under the same name (a new file), its update count from 1; updating if live.

        Like flexptpd, it first publishes its own clock (its port is not asCapable yet: count 1), then selects
        the grandmaster again once updating (count 2)."""
        self.pause()
        self.map.close()
        self.f.close()
        os.unlink(self.path)
        with open(self.path, "wb") as f:
            f.write(b"\0" * self.BLOCK_BYTES)
        self.f = open(self.path, "r+b")
        self.map = mmap.mmap(self.f.fileno(), self.BLOCK_BYTES)
        self.seq = self.updates = self.gm_changes = 0
        self.selected = None
        listening, self.listening = self.listening, True
        self._write()
        self.listening = listening
        if live:
            self.resume()

    def _status(self) -> bytes:
        self.updates += 1
        gm = 0 if self.listening else self.gm
        self.gm_changes += gm != self.selected
        self.selected = gm
        if self.listening:
            # gmPresent 0, gmIdentity 0 and no grandmaster quality, as flexptpd's status publishes them
            return peer.SHM_STATUS.pack(
                1, self.updates, PORT_LISTENING, 1, 1, 1, 0, 0, 0, 0, self.own, 0,
                0, 0, 0, 0, 0, 0, 0, 0, self.gm_changes,
                200, 1.0, 1.0, 0, 0.0, -3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0)
        return peer.SHM_STATUS.pack(
            1, self.updates, peer.PORT_SLAVE, 1, 1, 1, 0, 1, 1, 0, self.own, self.gm,
            246, 248, 0xFE, 248, 0x4100, 0, 0, 0, self.gm_changes,
            200, 1.0, 1.0, 0, 0.0, -3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0)


# ---- the test -------------------------------------------------------------------------

def u16(b: bytes, at: int) -> int:
    return struct.unpack_from(">H", b, at)[0]


def u32(b: bytes, at: int) -> int:
    return struct.unpack_from(">I", b, at)[0]


def u64(b: bytes, at: int) -> int:
    return struct.unpack_from(">Q", b, at)[0]


def map_edit(c: Controller, cmd: int, port_type: int, port: int, rows: list) -> int | None:
    """ADD_AUDIO_MAPPINGS or REMOVE_AUDIO_MAPPINGS `cmd` of `rows`, each (stream_index, stream_channel,
    cluster_offset, cluster_channel), on a STREAM_PORT_INPUT or STREAM_PORT_OUTPUT (IEEE 1722.1-2021 7.4.45,
    7.4.46): its status, None without a response."""
    r, _ = c.command(cmd, struct.pack(">HHHH", port_type, port, len(rows), 0)
                     + b"".join(struct.pack(">HHHH", *row) for row in rows))
    return r["status"] if r is not None else None


def audio_map(c: Controller, port_type: int, port: int) -> list | None:
    """GET_AUDIO_MAP of a port's map 0 (IEEE 1722.1-2021 7.4.44): its mappings, None unless SUCCESS."""
    r, _ = c.command(GET_AUDIO_MAP, struct.pack(">HHHH", port_type, port, 0, 0))
    if r is None or r["status"] != SUCCESS:
        return None
    p = r["payload"]
    return [struct.unpack_from(">HHHH", p, 12 + 8 * k) for k in range(u16(p, 8))]


def set_presentation_offset(c: Controller, output: int, ns: int) -> dict | None:
    """SET_STREAM_INFO of a STREAM_OUTPUT's presentation time offset, carried in msrp_accumulated_latency with
    MSRP_ACC_LAT_VALID (Milan v1.2 5.4.2.9): the response, None without one."""
    r, _ = c.command(SET_STREAM_INFO, struct.pack(">HHI", D_STREAM_OUTPUT, output, MSRP_ACC_LAT_VALID)
                     + b"\0" * 16 + struct.pack(">I", ns) + b"\0" * 56)
    return r


def enumerate_model(g: peer.Grader, c: Controller, eid: int, dut_mac: bytes) -> dict:
    """READ_DESCRIPTOR of ENTITY, CONFIGURATION 0 and every descriptor it lists; the descriptors by (type, index)."""
    out = {}
    r = c.read(D_ENTITY, 0)
    if not g.check("READ_DESCRIPTOR ENTITY: SUCCESS", r is not None and r["status"] == SUCCESS,
                   str(r and r["status"])):
        return out
    e = r["payload"][4:]                         # past configuration_index and reserved
    out[(D_ENTITY, 0)] = e
    g.check("ENTITY: entity_id is this board's, eth0's MAC expanded (Table 7-2, the same as ADP's)",
            u64(e, 4) == eid, f"{u64(e, 4):016x}")
    g.check(f"ENTITY: entity_model_id pinned {MODEL_ID:#018x}", u64(e, 12) == MODEL_ID, f"{u64(e, 12):016x}")
    g.check("ENTITY: AEM_SUPPORTED in entity_capabilities", u32(e, 20) & 0x8 != 0, f"{u32(e, 20):08x}")
    g.check("ENTITY: 5 talker sources, 5 listener sinks", (u16(e, 24), u16(e, 28)) == (STREAMS, STREAMS),
            f"{u16(e, 24)}/{u16(e, 28)}")
    g.check(f"ENTITY: entity_name '{ENTITY_NAME}'", cstr(e[48:112]) == ENTITY_NAME, repr(cstr(e[48:112])))
    # model_name_string: a localized string reference, the STRINGS descriptor
    # (offset from LOCALE 0's base_strings) in its top 13 bits, the string in
    # its low 3 (IEEE 1722.1-2021 7.2.1, 7.2.11, 7.2.12)
    ref = u16(e, 114)
    r = c.read(D_LOCALE, 0)
    locale = r["payload"][4:] if r is not None and r["status"] == SUCCESS else b""
    r = c.read(D_STRINGS, (u16(locale, 70) if len(locale) >= 72 else 0) + (ref >> 3))
    strings = r["payload"][4:] if r is not None and r["status"] == SUCCESS else b""
    model = cstr(strings[4 + 64 * (ref & 7):68 + 64 * (ref & 7)]) if len(strings) >= 452 else None
    g.check(f"ENTITY: model_name_string '{ENTITY_NAME}'", model == ENTITY_NAME, repr(model))
    g.check(f"ENTITY: firmware_version '{FIRMWARE_VERSION}', the release's VERSION (-F)",
            cstr(e[116:180]) == FIRMWARE_VERSION, repr(cstr(e[116:180])))
    g.check(f"ENTITY: serial_number '{SERIAL_NUMBER}', the USB serial number (-S)",
            cstr(e[244:308]) == SERIAL_NUMBER, repr(cstr(e[244:308])))
    g.check("ENTITY: group_name as generated, empty", cstr(e[180:244]) == "", repr(cstr(e[180:244])))
    configs, current = u16(e, 308), u16(e, 310)
    g.check("ENTITY: one Configuration, current 0 (IEEE 1722.1-2021 7.2.1)", (configs, current) == (1, 0),
            f"{configs}/{current}")
    r = c.read(D_CONFIGURATION, 0)
    if not g.check("READ_DESCRIPTOR CONFIGURATION 0: SUCCESS", r is not None and r["status"] == SUCCESS):
        return out
    cfg = r["payload"][4:]
    out[(D_CONFIGURATION, 0)] = cfg
    count, offset = u16(cfg, 70), u16(cfg, 72)
    listed = [(u16(cfg, offset + 4 * k), u16(cfg, offset + 4 * k + 2)) for k in range(count)]
    read = failed = 0
    for dtype, n in listed:
        for index in range(n):
            r = c.read(dtype, index)
            body = r["payload"][4:] if r else b""
            if r and r["status"] == SUCCESS and u16(body, 0) == dtype and u16(body, 2) == index:
                out[(dtype, index)] = body
                read += 1
            else:
                failed += 1
                print(f"   READ_DESCRIPTOR {dtype:#06x}/{index}: {r and r['status']}")
    g.check(f"READ_DESCRIPTOR of every descriptor CONFIGURATION 0 lists ({sum(n for _, n in listed)})",
            failed == 0 and read == sum(n for _, n in listed), f"{read} read, {failed} failed; {listed}")
    # AUDIO_UNIT 0's children (IEEE 1722.1-2021 7.2.3, 7.2.13 to 7.2.16): its stream ports, then each port's
    # clusters and maps, as a controller walks them
    unit = out.get((D_AUDIO_UNIT, 0), b"")
    children = []
    if len(unit) >= 80:
        children += [(D_STREAM_PORT_INPUT, u16(unit, 74) + k) for k in range(u16(unit, 72))]
        children += [(D_STREAM_PORT_OUTPUT, u16(unit, 78) + k) for k in range(u16(unit, 76))]
    walked = wfailed = 0
    for dtype, index in children:
        r = c.read(dtype, index)
        body = r["payload"][4:] if r else b""
        if not (r and r["status"] == SUCCESS and len(body) >= 20):
            wfailed += 1
            continue
        out[(dtype, index)] = body
        walked += 1
        for t, base, n in ((D_AUDIO_CLUSTER, u16(body, 14), u16(body, 12)), (D_AUDIO_MAP, u16(body, 18), u16(body, 16))):
            for k in range(n):
                r = c.read(t, base + k)
                if r and r["status"] == SUCCESS:
                    out[(t, base + k)] = r["payload"][4:]
                    walked += 1
                else:
                    wfailed += 1
    clusters = sum(INPUT_CLUSTERS) + sum(OUTPUT_CLUSTERS)
    g.check(f"READ_DESCRIPTOR of AUDIO_UNIT 0's stream ports and their clusters (8 ports, {clusters} clusters, no map)",
            wfailed == 0 and walked == 2 * len(AAF_CHANNELS) + clusters, f"{walked} read, {wfailed} failed")
    counts = dict(listed)
    g.check("CONFIGURATION: 5 STREAM_INPUTs, 5 STREAM_OUTPUTs, 1 AVB_INTERFACE, 6 CLOCK_SOURCEs, 1 CLOCK_DOMAIN",
            (counts.get(D_STREAM_INPUT), counts.get(D_STREAM_OUTPUT), counts.get(D_AVB_INTERFACE),
             counts.get(D_CLOCK_SOURCE), counts.get(D_CLOCK_DOMAIN)) == (STREAMS, STREAMS, 1, CLOCK_SOURCES, 1),
            str(counts))
    r = c.read(D_STREAM_INPUT, STREAMS)
    g.check("READ_DESCRIPTOR STREAM_INPUT 5: NO_SUCH_DESCRIPTOR", r is not None and r["status"] == NO_SUCH_DESCRIPTOR)
    r = c.read(D_STREAM_OUTPUT, STREAMS)
    g.check("READ_DESCRIPTOR STREAM_OUTPUT 5: NO_SUCH_DESCRIPTOR", r is not None and r["status"] == NO_SUCH_DESCRIPTOR)
    return out


def check_model(g: peer.Grader, d: dict, eid: int, dut_mac: bytes) -> None:
    """The board's inventory in the descriptors (IEEE 1722.1-2021 Tables 7-8, 7-13; Milan v1.2 6.2, 7.2.2, 7.3.2)."""
    avb = d.get((D_AVB_INTERFACE, 0), b"")
    g.check("AVB_INTERFACE: mac_address is eth0's", avb[70:76] == dut_mac, avb[70:76].hex())
    g.check("AVB_INTERFACE: clock_identity is eth0's EUI-64", len(avb) > 86 and u64(avb, 78) == eid)
    g.check("AVB_INTERFACE: flexptpd's dataset (priority1/2 248, class 248, accuracy 0xFE, variance 0xFFFF, "
            "port 1)", len(avb) > 98 and (avb[86], avb[87], u16(avb, 88), avb[90], avb[91], avb[92], u16(avb, 96))
            == (248, 248, 0xFFFF, 0xFE, 248, 0, 1))
    inputs = {}
    for dtype in (D_STREAM_INPUT, D_STREAM_OUTPUT):
        for index in range(STREAMS):
            s = d.get((dtype, index), b"")
            fmt = u64(s, 74) if len(s) >= 82 else 0
            name = f"{'STREAM_INPUT' if dtype == D_STREAM_INPUT else 'STREAM_OUTPUT'} {index}"
            if index == CRF_INDEX:
                g.check(f"{name}: CRF, current_format {CRF_48K:#018x}", fmt == CRF_48K, f"{fmt:#018x}")
                continue
            ch = AAF_CHANNELS[index]
            # AAF (IEEE 1722-2016 Annex I.2.4: subtype 2, nsr 5 = 48 kHz, format 2 INT32, 32 bits, its channels,
            # 6 samples a PDU, Milan v1.2 6.2)
            ok = ((fmt >> 56) & 0x7F == 0x02 and (fmt >> 48) & 0x0F == 0x5 and (fmt >> 40) & 0xFF == 0x02
                  and (fmt >> 32) & 0xFF == 32 and (fmt >> 22) & 0x3FF == ch and (fmt >> 12) & 0x3FF == 6)
            g.check(f"{name}: AAF 48 kHz, {ch} channels, 32-bit", ok, f"{fmt:#018x}")
            if dtype == D_STREAM_INPUT:
                inputs[index] = fmt
            else:
                g.check(f"{name}: the same format as STREAM_INPUT {index}", fmt == inputs.get(index))
    sources = [d.get((D_CLOCK_SOURCE, k), b"") for k in range(CLOCK_SOURCES)]
    g.check(f"CLOCK_SOURCE 1: the CRF input, located on STREAM_INPUT {CRF_INDEX} (Milan v1.2 5.3.3.6)",
            len(sources[1]) >= 86 and (u16(sources[1], 82), u16(sources[1], 84)) == (D_STREAM_INPUT, CRF_INDEX),
            sources[1][70:86].hex() if sources[1] else "absent")
    for k in range(len(AAF_CHANNELS)):
        src = sources[2 + k]
        g.check(f"CLOCK_SOURCE {2 + k}: located on AAF STREAM_INPUT {k} (Milan v1.2 5.3.3.6)",
                len(src) >= 86 and (u16(src, 82), u16(src, 84)) == (D_STREAM_INPUT, k),
                src[70:86].hex() if src else "absent")
    dom = d.get((D_CLOCK_DOMAIN, 0), b"")
    if g.check("CLOCK_DOMAIN 0: present", len(dom) >= 76):
        n, off = u16(dom, 74), u16(dom, 72)
        g.check("CLOCK_DOMAIN 0: lists CLOCK_SOURCEs 0 to 5", [u16(dom, off + 2 * k) for k in range(n)]
                == list(range(CLOCK_SOURCES)), dom[70:].hex())
    base = 0
    for direction, dtype, per_port in (("input", D_STREAM_PORT_INPUT, INPUT_CLUSTERS),
                                       ("output", D_STREAM_PORT_OUTPUT, OUTPUT_CLUSTERS)):
        for k, ch in enumerate(per_port):
            port = d.get((dtype, k), b"")
            g.check(f"STREAM_PORT_{direction.upper()} {k}: {ch} mono clusters from AUDIO_CLUSTER {base}, "
                    f"no AUDIO_MAP (dynamic maps, IEEE 1722.1-2021 7.2.13, Milan v1.2 5.3.3.9)",
                    len(port) >= 20 and (u16(port, 12), u16(port, 14), u16(port, 16)) == (ch, base, 0), port.hex())
            base += ch
    mono = [u16(d.get((D_AUDIO_CLUSTER, k), b"\0" * 86), 84) for k in range(base)]
    g.check(f"AUDIO_CLUSTER 0 to {base - 1}: one channel each", mono == [1] * base, str(mono))
    names = {k: cstr(d.get((D_AUDIO_CLUSTER, k), b"\0" * 86)[4:68]) for k in LOOPBACK_CLUSTERS}
    g.check("every stream port's cluster offsets 8 and 9 (AUDIO_CLUSTER 8, 9, 18, 19 .. 78, 79): 'Loopback In 01' "
            "and 'Loopback In 02' on the input ports, 'Loopback Out 01' and 'Loopback Out 02' on the output ports",
            names == LOOPBACK_CLUSTERS and sorted(names) == [10 * p + o for p in range(8) for o in (8, 9)],
            str(names))
    first = {k: cstr(d.get((D_AUDIO_CLUSTER, k), b"\0" * 86)[4:68]) for k in (0, 10, 37, 40, 77)}
    g.check("the USB channels' clusters keep their names, 8 to a port: AUDIO_CLUSTER 0, 10, 37, 40 and 77",
            first == {0: "AVB In 01", 10: "AVB In 09", 37: "AVB In 32", 40: "AVB Out 01", 77: "AVB Out 32"},
            str(first))
    g.check("no AUDIO_MAP descriptor in the model", not any(key[0] == D_AUDIO_MAP for key in d),
            str(sorted(key for key in d if key[0] == D_AUDIO_MAP)))


def check_ownership(g: peer.Grader, c: Controller) -> None:
    """ACQUIRE, LOCK and ENTITY_AVAILABLE (Milan v1.2 5.4.2.1 to 5.4.2.3)."""
    r, _ = c.command(ACQUIRE, struct.pack(">IQHH", 0, 0, D_ENTITY, 0))
    g.check("ACQUIRE_ENTITY: NOT_SUPPORTED (Milan v1.2 5.4.2.1)", r is not None and r["status"] == NOT_SUPPORTED,
            str(r and r["status"]))
    r, dt = c.command(LOCK, struct.pack(">IQHH", 0, 0, D_ENTITY, 0))
    g.check("LOCK_ENTITY: SUCCESS, within 240 ms (IEEE 1722.1-2021 9.3.2.6)",
            r is not None and r["status"] == SUCCESS and dt < 0.24, f"{r and r['status']} in {dt * 1000:.0f} ms")
    r, _ = c.command(ENTITY_AVAILABLE, b"\0" * 20)
    g.check("ENTITY_AVAILABLE: locked by this controller", r is not None and r["status"] == SUCCESS
            and u32(r["payload"], 0) & 2 and u64(r["payload"], 12) == peer.CONTROLLER,
            r["payload"].hex() if r else "none")
    r, _ = c.command(SET_NAME, struct.pack(">HHHH", D_ENTITY, 0, 0, 0) + b"other".ljust(64, b"\0"),
                     controller=CONTROLLER_B)
    g.check("SET_NAME from another controller while locked: ENTITY_LOCKED", r is not None
            and r["status"] == ENTITY_LOCKED, str(r and r["status"]))
    r, _ = c.command(LOCK, struct.pack(">IQHH", 1, 0, D_ENTITY, 0))
    g.check("LOCK_ENTITY with UNLOCK: SUCCESS", r is not None and r["status"] == SUCCESS)
    r, _ = c.command(ENTITY_AVAILABLE, b"\0" * 20)
    g.check("ENTITY_AVAILABLE: unlocked", r is not None and r["status"] == SUCCESS and u32(r["payload"], 0) & 2 == 0)


def check_milan_info(g: peer.Grader, c: Controller) -> None:
    """Milan v1.2 5.4.3: the MVU commands."""
    r, _ = c.command(0, b"\0" * 2, mvu=True)
    g.check("MVU GET_MILAN_INFO: SUCCESS, protocol_version 1", r is not None and r["status"] == SUCCESS
            and r["protocol"] == MILAN_PROTOCOL and len(r["payload"]) >= 6 and u32(r["payload"], 2) == 1,
            r["payload"].hex() if r else "none")
    g.check("MVU GET_MILAN_INFO: features_flags TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING alone, certification_version 0 "
            "(Milan v1.2 Table 5.20)", r is not None and len(r["payload"]) >= 14
            and (u32(r["payload"], 6), u32(r["payload"], 10)) == (TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING, 0),
            r["payload"].hex() if r else "none")
    r, _ = c.command(1, b"\0" * 2 + struct.pack(">Q", 0x0123456789ABCDEF), mvu=True)
    g.check("MVU SET_SYSTEM_UNIQUE_ID: SUCCESS", r is not None and r["status"] == SUCCESS)
    r, _ = c.command(2, b"\0" * 2, mvu=True)
    g.check("MVU GET_SYSTEM_UNIQUE_ID: the one set", r is not None and r["status"] == SUCCESS
            and len(r["payload"]) >= 10 and u64(r["payload"], 2) == 0x0123456789ABCDEF)


def as_path(payload: bytes) -> list:
    """GET_AS_PATH's path_sequence (IEEE 1722.1-2021 7.4.41.2): the count at 2, then each ClockIdentity."""
    return [u64(payload, 4 + 8 * k) for k in range(u16(payload, 2))]


def check_as_path(g: peer.Grader, c: Controller, ptp: "Flexptpd", eid: int) -> None:
    """GET_AS_PATH beyond one hop (Milan v1.2 5.4.2.24): from a flexptpd of status layout 3, its path trace, the
    grandmaster first and this board last (IEEE 802.1AS-2020 10.3.9.23); a path that moves under the same
    grandmaster is notified (Milan v1.2 5.4.5.2, Table 5.22); a path of 63 entries, the most one response
    carries, whole. Then an earlier flexptpd's layout 2, and layout 1, which answers as before."""
    def path_now() -> list | None:
        r, _ = c.command(GET_AS_PATH, struct.pack(">HH", 0, 0))
        return as_path(r["payload"]) if r is not None and r["status"] == SUCCESS else None

    def wait_path(want: list, seconds: float) -> list | None:
        end = time.monotonic() + seconds
        got = path_now()
        while got != want and time.monotonic() < end:
            time.sleep(0.2)
            got = path_now()
        return got

    one_bridge, other_bridge = [GM, BRIDGE_A, eid], [GM, BRIDGE_B, eid]
    ptp.trace, ptp.layout = one_bridge, 3
    ptp.replace(live=True)          # a new flexptpd's block, of layout 3
    got = wait_path(one_bridge, 6.0)
    g.check("GET_AS_PATH from a layout 3 flexptpd one bridge from the grandmaster: its path trace, the grandmaster "
            "first and this board last (Milan v1.2 5.4.2.24, IEEE 1722.1-2021 7.4.41)", got == one_bridge,
            str([hex(x) for x in got or []]))
    c.command(REGISTER_UNSOL, b"\0" * 4, controller=CONTROLLER_B)
    t = time.monotonic()
    ptp.trace = other_bridge
    n = c.wire.wait(lambda f: is_aecp(f) and parse_aecp(f[14:]).get("unsolicited")
                    and parse_aecp(f[14:])["controller"] == CONTROLLER_B and parse_aecp(f[14:])["cmd"] == GET_AS_PATH
                    and as_path(parse_aecp(f[14:])["payload"]) == other_bridge, 2.0, t)
    g.check("the path moves under the same grandmaster: an unsolicited GET_AS_PATH with the new path to the other "
            "registered controller (Milan v1.2 5.4.5.2, Table 5.22)", n is not None)
    c.command(DEREGISTER_UNSOL, b"", controller=CONTROLLER_B)
    deep = [GM] + [BRIDGE_A + 0x100 + k for k in range(61)] + [eid]
    ptp.trace = deep
    got = wait_path(deep, 6.0)
    g.check("GET_AS_PATH 62 hops from the grandmaster: all 63 entries, the most one response carries (IEEE "
            "1722.1-2021 7.4.41.2, control_data_length 524)", got == deep, f"{len(got or [])} entries")
    ptp.trace, ptp.layout = one_bridge, 2
    ptp.replace(live=True)          # an earlier flexptpd's block, of layout 2 (17 entries at most)
    got = wait_path(one_bridge, 6.0)
    g.check("GET_AS_PATH from a layout 2 flexptpd, an earlier one: its path trace too", got == one_bridge,
            str([hex(x) for x in got or []]))
    ptp.trace, ptp.layout = None, 3
    ptp.replace(live=True)          # back to a layout 1 flexptpd
    got = wait_path([GM, eid], 6.0)
    g.check("GET_AS_PATH from a layout 1 flexptpd again: the grandmaster directly attached, then this board",
            got == [GM, eid], str([hex(x) for x in got or []]))
    ptp.listening = True
    got = wait_path([eid], 6.0)
    g.check("GET_AS_PATH while flexptpd's port has selected no grandmaster: this board alone, its own grandmaster "
            "(IEEE 802.1AS-2020 10.3.13.2.1, 10.3.13.2.4 h))", got == [eid], str([hex(x) for x in got or []]))
    r, _ = c.command(GET_AVB_INFO, struct.pack(">HH", D_AVB_INTERFACE, 0))
    g.check("GET_AVB_INFO then names this board the grandmaster, as the path does", r is not None
            and r["status"] == SUCCESS and u64(r["payload"], 4) == eid, r["payload"].hex() if r else "none")
    ptp.listening = False
    got = wait_path([GM, eid], 6.0)
    g.check("GET_AS_PATH once flexptpd's port is slave again: the grandmaster, then this board", got == [GM, eid],
            str([hex(x) for x in got or []]))


def check_commands(g: peer.Grader, c: Controller, d: dict, eid: int, dut_mac: bytes, media: FakeMedia) -> None:
    """The Milan v1.2 5.4.2 commands as milan-fpga's AECP implements them."""
    r, _ = c.command(GET_CONFIGURATION, b"\0" * 4)
    g.check("GET_CONFIGURATION: 0", r is not None and r["status"] == SUCCESS and u16(r["payload"], 2) == 0)
    r, _ = c.command(SET_CONFIGURATION, b"\0" * 4)
    g.check("SET_CONFIGURATION 0: SUCCESS", r is not None and r["status"] == SUCCESS, str(r and r["status"]))
    si0 = u64(d.get((D_STREAM_INPUT, 0), b"\0" * 82), 74)
    for dtype, index, want in [(t, k, u64(d.get((t, k), b"\0" * 82), 74)) for t in (D_STREAM_INPUT, D_STREAM_OUTPUT)
                               for k in range(STREAMS)]:
        r, _ = c.command(GET_STREAM_FORMAT, struct.pack(">HHQ", dtype, index, 0))
        g.check(f"GET_STREAM_FORMAT {dtype:#x}/{index}: the current format", r is not None
                and r["status"] == SUCCESS and u64(r["payload"], 4) == want)
    r, _ = c.command(SET_STREAM_FORMAT, struct.pack(">HHQ", D_STREAM_INPUT, 0, si0))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 to its format: SUCCESS", r is not None and r["status"] == SUCCESS,
            str(r and r["status"]))
    two = (si0 & ~(0x3FF << 22)) | (2 << 22)
    r, _ = c.command(SET_STREAM_FORMAT, struct.pack(">HHQ", D_STREAM_INPUT, 0, two))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 to 2 channels: refused, its mapped channels 2 to 7 not in it",
            r is not None and r["status"] != SUCCESS, str(r and r["status"]))
    r, _ = c.command(GET_STREAM_INFO, struct.pack(">HH", D_STREAM_OUTPUT, 0))
    ok = r is not None and r["status"] == SUCCESS
    if g.check("GET_STREAM_INFO STREAM_OUTPUT 0: SUCCESS", ok, str(r and r["status"])):
        p = r["payload"]
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0: stream_id eth0's MAC then 0, VLAN 2, a MAAP address",
                u64(p, 16) == int.from_bytes(dut_mac, "big") << 16 and u16(p, 44) == 2
                and p[28] == 0x91 and p[29] == 0xE0, p[4:48].hex())
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0: MSRP_ACC_LAT_VALID, msrp_accumulated_latency the talker's "
                "2 ms presentation time offset (Milan v1.2 5.4.2.10.2, Table 5.11)",
                u32(p, 4) & MSRP_ACC_LAT_VALID != 0 and u32(p, 24) == DEFAULT_PTO_NS, f"{u32(p, 4):08x} {u32(p, 24)}")
    r, _ = c.command(SET_NAME, struct.pack(">HHHH", D_ENTITY, 0, 0, 0) + b"bridge under test".ljust(64, b"\0"))
    g.check("SET_NAME ENTITY: SUCCESS", r is not None and r["status"] == SUCCESS, str(r and r["status"]))
    r, _ = c.command(GET_NAME, struct.pack(">HHHH", D_ENTITY, 0, 0, 0))
    g.check("GET_NAME ENTITY: the name set", r is not None and r["status"] == SUCCESS
            and cstr(r["payload"][8:72]) == "bridge under test")
    c.command(SET_NAME, struct.pack(">HHHH", D_ENTITY, 0, 0, 0) + ENTITY_NAME.encode().ljust(64, b"\0"))
    # a loopback cluster is named like any other (IEEE 1722.1-2021 7.4.17, 7.4.18), each port's its own
    for k, name in LOOPBACK_CLUSTERS.items():
        r, _ = c.command(SET_NAME, struct.pack(">HHHH", D_AUDIO_CLUSTER, k, 0, 0) + b"Desk return".ljust(64, b"\0"))
        r2, _ = c.command(GET_NAME, struct.pack(">HHHH", D_AUDIO_CLUSTER, k, 0, 0))
        g.check(f"SET_NAME then GET_NAME AUDIO_CLUSTER {k} ('{name}'): SUCCESS, the name set",
                r is not None and r["status"] == SUCCESS and r2 is not None and r2["status"] == SUCCESS
                and cstr(r2["payload"][8:72]) == "Desk return", str(r2 and cstr(r2["payload"][8:72])))
        c.command(SET_NAME, struct.pack(">HHHH", D_AUDIO_CLUSTER, k, 0, 0) + name.encode().ljust(64, b"\0"))
    r, _ = c.command(GET_SAMPLING_RATE, struct.pack(">HHI", D_AUDIO_UNIT, 0, 0))
    g.check("GET_SAMPLING_RATE AUDIO_UNIT 0: 48000", r is not None and r["status"] == SUCCESS
            and u32(r["payload"], 4) & 0x1FFFFFFF == 48000)
    r, _ = c.command(SET_SAMPLING_RATE, struct.pack(">HHI", D_AUDIO_UNIT, 0, 48000))
    g.check("SET_SAMPLING_RATE AUDIO_UNIT 0 48000: SUCCESS", r is not None and r["status"] == SUCCESS)
    r, _ = c.command(GET_CLOCK_SOURCE, struct.pack(">HHHH", D_CLOCK_DOMAIN, 0, 0, 0))
    g.check("GET_CLOCK_SOURCE CLOCK_DOMAIN 0: INTERNAL (0)", r is not None and r["status"] == SUCCESS
            and u16(r["payload"], 4) == 0)
    # AECP takes the CRF source as its model offers it; milan-mediad does not follow it (AECP-STATUS.md)
    r, _ = c.command(SET_CLOCK_SOURCE, struct.pack(">HHHH", D_CLOCK_DOMAIN, 0, 1, 0))
    g.check("SET_CLOCK_SOURCE CLOCK_DOMAIN 0 to CRF (1): SUCCESS, the model's", r is not None
            and r["status"] == SUCCESS, str(r and r["status"]))
    r, _ = c.command(GET_CLOCK_SOURCE, struct.pack(">HHHH", D_CLOCK_DOMAIN, 0, 0, 0))
    g.check("GET_CLOCK_SOURCE CLOCK_DOMAIN 0: CRF (1)", r is not None and r["status"] == SUCCESS
            and u16(r["payload"], 4) == 1)
    r, _ = c.command(SET_CLOCK_SOURCE, struct.pack(">HHHH", D_CLOCK_DOMAIN, 0, 0, 0))
    g.check("SET_CLOCK_SOURCE CLOCK_DOMAIN 0 back to INTERNAL: SUCCESS", r is not None and r["status"] == SUCCESS)
    r, _ = c.command(GET_CONTROL, struct.pack(">HH", D_CONTROL, 0))
    g.check("GET_CONTROL IDENTIFY: SUCCESS, off", r is not None and r["status"] == SUCCESS and r["payload"][4] == 0,
            r["payload"].hex() if r else "none")
    r, _ = c.command(SET_CONTROL, struct.pack(">HHB", D_CONTROL, 0, 0xFF))
    g.check("SET_CONTROL IDENTIFY on: SUCCESS", r is not None and r["status"] == SUCCESS, str(r and r["status"]))
    c.command(SET_CONTROL, struct.pack(">HHB", D_CONTROL, 0, 0))
    for cmd, name in ((START_STREAMING, "START_STREAMING"), (STOP_STREAMING, "STOP_STREAMING")):
        r, _ = c.command(cmd, struct.pack(">HH", D_STREAM_INPUT, 0))
        g.check(f"{name} STREAM_INPUT 0 unbound: SUCCESS (Milan v1.2 5.4.2.19/20)", r is not None
                and r["status"] == SUCCESS, str(r and r["status"]))
    r, _ = c.command(GET_AVB_INFO, struct.pack(">HH", D_AVB_INTERFACE, 0))
    if g.check("GET_AVB_INFO: SUCCESS", r is not None and r["status"] == SUCCESS, str(r and r["status"])):
        p = r["payload"]
        g.check("GET_AVB_INFO: flexptpd's grandmaster, 200 ns link delay, AS_CAPABLE|GPTP_ENABLED, class A PCP 3 "
                "VLAN 2", (u64(p, 4), u32(p, 12), p[17], u16(p, 18), p[21], u16(p, 22)) == (GM, 200, 3, 1, 3, 2),
                p.hex())
    r, _ = c.command(GET_AS_PATH, struct.pack(">HH", 0, 0))
    g.check("GET_AS_PATH: the grandmaster, then this board", r is not None and r["status"] == SUCCESS
            and u16(r["payload"], 2) == 2 and u64(r["payload"], 4) == GM and u64(r["payload"], 12) == eid,
            r["payload"].hex() if r else "none")
    check_counters(g, c, media)
    r, _ = c.command(GET_AUDIO_MAP, struct.pack(">HHHH", D_STREAM_PORT_INPUT, 0, 0, 0))
    if g.check("GET_AUDIO_MAP STREAM_PORT_INPUT 0: SUCCESS", r is not None and r["status"] == SUCCESS,
               str(r and r["status"])):
        p = r["payload"]
        n = u16(p, 8)
        rows = [struct.unpack_from(">HHHH", p, 12 + 8 * k) for k in range(n)]
        g.check("GET_AUDIO_MAP STREAM_PORT_INPUT 0: the identity of stream channels 0-7", rows ==
                [(0, ch, ch, 0) for ch in range(8)], str(rows))
    # an edit the core validates reaches the face's EDIT window, which the board refuses at its begin
    r, _ = c.command(REMOVE_AUDIO_MAPPINGS, struct.pack(">HHHH", D_STREAM_PORT_INPUT, 0, 1, 0)
                     + struct.pack(">HHHH", 0, 7, 7, 0))
    g.check("REMOVE_AUDIO_MAPPINGS STREAM_PORT_INPUT 0 (an existing mapping): NOT_SUPPORTED (no channel router)",
            r is not None and r["status"] == NOT_SUPPORTED, str(r and r["status"]))
    r, _ = c.command(ADD_AUDIO_MAPPINGS, struct.pack(">HHHH", D_STREAM_PORT_INPUT, 0, 1, 0)
                     + struct.pack(">HHHH", 0, 0, 1, 0))
    g.check("ADD_AUDIO_MAPPINGS STREAM_PORT_INPUT 0 onto a mapped cluster channel: BAD_ARGUMENTS (IEEE 1722.1-2021 "
            "7.4.45)", r is not None and r["status"] == BAD_ARGUMENTS, str(r and r["status"]))
    r, _ = c.command(GET_AUDIO_MAP, struct.pack(">HHHH", D_STREAM_PORT_INPUT, 0, 0, 0))
    g.check("GET_AUDIO_MAP STREAM_PORT_INPUT 0 after the refused edits: still the identity", r is not None
            and r["status"] == SUCCESS and u16(r["payload"], 8) == 8)
    r, _ = c.command(GET_AUDIO_MAP, struct.pack(">HHHH", D_STREAM_PORT_OUTPUT, 0, 0, 0))
    rows = ([struct.unpack_from(">HHHH", r["payload"], 12 + 8 * k) for k in range(u16(r["payload"], 8))]
            if r is not None and r["status"] == SUCCESS else None)
    g.check("GET_AUDIO_MAP STREAM_PORT_OUTPUT 0 (dynamic): SUCCESS, one map, STREAM_OUTPUT 0 channel j from "
            "cluster offset j (Milan v1.2 5.4.2.26)", rows == [(0, j, j, 0) for j in range(8)]
            and u16(r["payload"], 6) == 1, str(rows))
    member = struct.pack(">HHBBH", 4, 0, 0, 0, GET_CONFIGURATION) + b"\0" * 4
    r, _ = c.command(GET_DYNAMIC_INFO, member)
    g.check("GET_DYNAMIC_INFO of GET_CONFIGURATION: SUCCESS", r is not None and r["status"] == SUCCESS,
            str(r and r["status"]))
    r, _ = c.command(REBOOT, struct.pack(">HH", D_ENTITY, 0))
    g.check("REBOOT: NOT_IMPLEMENTED (no reset port on this platform)", r is not None
            and r["status"] == NOT_IMPLEMENTED, str(r and r["status"]))


def counters(c: Controller, dtype: int, index: int) -> tuple[int | None, list[int]]:
    """GET_COUNTERS: counters_valid and the first 12 quadlets, or (None, []) without a SUCCESS."""
    r, _ = c.command(GET_COUNTERS, struct.pack(">HH", dtype, index))
    if r is None or r["status"] != SUCCESS or len(r["payload"]) < 136:
        return None, []
    return u32(r["payload"], 4), [u32(r["payload"], 8 + 4 * k) for k in range(12)]


def values(valid: int, table: dict) -> list[int]:
    return [table.get(k, 0) if valid & (1 << k) else 0 for k in range(12)]


def check_counters(g: peer.Grader, c: Controller, media: FakeMedia) -> None:
    """GET_COUNTERS (Milan v1.2 5.4.2.25, Tables 5.13 to 5.17): each stream as the media block counts it."""
    want = {(D_AVB_INTERFACE, 0): 0x23, (D_CLOCK_DOMAIN, 0): 0x3, (D_STREAM_INPUT, 0): 0xF3F,
            (D_STREAM_OUTPUT, 0): 0x1F, (D_STREAM_INPUT, CRF_INDEX): 0xF3F}
    got = {}
    for (dtype, index), valid in want.items():
        v, q = counters(c, dtype, index)
        got[(dtype, index)] = q
        g.check(f"GET_COUNTERS {dtype:#x}/{index}: SUCCESS, counters_valid {valid:#x}", v == valid,
                f"{v if v is None else hex(v)}")
    for key, table, name in (((D_STREAM_INPUT, 0), SI0_VALUES, "STREAM_INPUT 0, the AAF listener's"),
                             ((D_STREAM_INPUT, CRF_INDEX), SI1_VALUES, "STREAM_INPUT 4, the CRF receive path's"),
                             ((D_STREAM_OUTPUT, 0), SO0_VALUES, "STREAM_OUTPUT 0, the talker's")):
        g.check(f"GET_COUNTERS {name} Milan counters, quadlet by quadlet", got[key] == values(want[key], table),
                str(got[key]))
    # a stream the media block marks uncounted (its receive path not running) has none valid
    media.counters("crf", 0, 0, SI1_VALUES)
    time.sleep(0.3)
    v, q = counters(c, D_STREAM_INPUT, CRF_INDEX)
    g.check("GET_COUNTERS STREAM_INPUT 4 while no receive path counts it: none valid, all zero",
            v == 0 and q == [0] * 12, f"{v} {q}")
    media.counters("crf", 0xF3F, 0, SI1_VALUES)
    time.sleep(0.3)
    avb = got.get((D_AVB_INTERFACE, 0), [])
    g.check("GET_COUNTERS AVB_INTERFACE: LINK_UP 1, GPTP_GM_CHANGED 0 (the first grandmaster known since boot is no "
            "change, Milan v1.2 Table 5.1)", len(avb) == 12 and (avb[0], avb[5]) == (1, 0),
            str(avb))


def check_settings(g: peer.Grader, c: Controller, d: dict, a) -> None:
    """SET_STREAM_FORMAT on the inputs (Milan v1.2 5.4.2.7, 6.4) and SET_CLOCK_SOURCE, and what the media plane
    is told of them: each input's format and the clock source in the datapath block (datapath.h)."""
    def fmt(k: int) -> int:
        return u64(d.get((D_STREAM_INPUT, k), b"\0" * 82), 74)

    def with_channels(f: int, ch: int) -> int:
        return (f & ~(0x3FF << 22)) | (ch << 22)

    def sink_format(k: int) -> str:
        x = peer.milan_dp(a.dp, a.shm).get(f"sink{k}", "")
        return x.split("format:")[1].split()[0] if "format:" in x else ""

    def set_format(k: int, f: int):
        r, _ = c.command(SET_STREAM_FORMAT, struct.pack(">HHQ", D_STREAM_INPUT, k, f))
        return r["status"] if r is not None else None

    g.check("datapath: every input's format is the model's before any change",
            all(sink_format(k) == f"{fmt(k):016x}" for k in range(STREAMS)),
            str([sink_format(k) for k in range(STREAMS)]))
    eight = with_channels(fmt(2), 8)
    st = set_format(2, eight)
    g.check("SET_STREAM_FORMAT STREAM_INPUT 2 (4 channels mapped) to the 8-channel base format: SUCCESS, its "
            "mapped channels all in it (Milan v1.2 5.4.2.7)", st == SUCCESS, str(st))
    r, _ = c.command(GET_STREAM_FORMAT, struct.pack(">HHQ", D_STREAM_INPUT, 2, 0))
    g.check("GET_STREAM_FORMAT STREAM_INPUT 2: the 8-channel format set", r is not None and r["status"] == SUCCESS
            and u64(r["payload"], 4) == eight, r["payload"].hex() if r else "none")
    time.sleep(0.2)
    g.check("datapath: sink 2's format is the one set, for the listener's channel count", sink_format(2)
            == f"{eight:016x}", sink_format(2))
    st = set_format(2, fmt(2))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 2 back to 4 channels: SUCCESS", st == SUCCESS, str(st))
    time.sleep(0.2)
    g.check("datapath: sink 2's format back to the model's", sink_format(2) == f"{fmt(2):016x}", sink_format(2))
    st = set_format(0, with_channels(fmt(0), 2))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 to 2 channels, channels 2 to 7 mapped: BAD_ARGUMENTS "
            "(Milan v1.2 5.4.2.7)", st == BAD_ARGUMENTS, str(st))
    st = set_format(0, with_channels(fmt(0), 9))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 to 9 channels, past the family's 8: refused", st not in (None, SUCCESS),
            str(st))
    st = set_format(0, (fmt(0) & ~(0xF << 48)) | (0x6 << 48))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 to 44.1 kHz: refused (the model runs 48 kHz)", st not in (None, SUCCESS),
            str(st))
    st = set_format(CRF_INDEX, fmt(0))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 4 (CRF) to an AAF format: refused", st not in (None, SUCCESS), str(st))
    st = set_format(CRF_INDEX, with_channels(CRF_48K, 8))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 4 (CRF) to another CRF format: refused (Milan v1.2 7.3.2, the one CRF "
            "format)", st not in (None, SUCCESS), str(st))
    g.check("datapath: refused formats change no input", all(sink_format(k) == f"{fmt(k):016x}"
                                                               for k in range(STREAMS)))
    dp0 = peer.milan_dp(a.dp, a.shm)
    changes = int(dp0.get("clock_source_changes", "-1"))
    seen = []
    for src in (1, 2, 3, 4, 5, 0):
        r, _ = c.command(SET_CLOCK_SOURCE, struct.pack(">HHHH", D_CLOCK_DOMAIN, 0, src, 0))
        time.sleep(0.15)
        x = peer.milan_dp(a.dp, a.shm)
        seen.append((r["status"] if r else None, x.get("clock_source_set")))
    g.check("SET_CLOCK_SOURCE to CRF, each AAF input, then INTERNAL: each SUCCESS and in the datapath block",
            seen == [(SUCCESS, str(k)) for k in (1, 2, 3, 4, 5, 0)], str(seen))
    g.check("datapath: six clock source changes counted", int(peer.milan_dp(a.dp, a.shm).get("clock_source_changes", "-1"))
            == changes + 6, f"{changes} -> {peer.milan_dp(a.dp, a.shm).get('clock_source_changes')}")
    r, _ = c.command(SET_CLOCK_SOURCE, struct.pack(">HHHH", D_CLOCK_DOMAIN, 0, CLOCK_SOURCES, 0))
    g.check("SET_CLOCK_SOURCE 6 (no such source): refused, the datapath's unchanged", r is not None
            and r["status"] != SUCCESS and peer.milan_dp(a.dp, a.shm).get("clock_source_set") == "0",
            str(r and r["status"]))


def check_maps(g: peer.Grader, c: Controller, d: dict, a, media: FakeMedia) -> None:
    """ADD_AUDIO_MAPPINGS and REMOVE_AUDIO_MAPPINGS on a STREAM_PORT_INPUT (Milan v1.2 5.3.3.9, 5.4.2.26 to
    5.4.2.28): refused while milan-mediad does not route by the maps, then accepted and published for it in the
    datapath block, with SET_STREAM_FORMAT narrowing an input once its channels are unmapped (5.4.2.7)."""
    def dp_map(k: int) -> str:
        return peer.milan_dp(a.dp, a.shm).get(f"input_map{k}", "")

    def edit(cmd: int, port: int, rows: list) -> int | None:
        return map_edit(c, cmd, D_STREAM_PORT_INPUT, port, rows)

    def get_map(port: int) -> list:
        return audio_map(c, D_STREAM_PORT_INPUT, port) or []

    for k, ch in enumerate(AAF_CHANNELS):
        want = f"count:{ch} " + " ".join(f"{k}.{j}>{j}.0" for j in range(ch))
        g.check(f"datapath: STREAM_PORT_INPUT {k}'s map is the model's, {ch} channels to its clusters", dp_map(k)
                == want, dp_map(k))
    seq = int(peer.milan_dp(a.dp, a.shm).get("map_seq", "-1"))
    upper = [(0, j, j, 0) for j in range(2, 8)]
    g.check("REMOVE_AUDIO_MAPPINGS while milan-mediad does not route by maps: NOT_SUPPORTED, nothing published",
            edit(REMOVE_AUDIO_MAPPINGS, 0, upper) == NOT_SUPPORTED
            and int(peer.milan_dp(a.dp, a.shm).get("map_seq", "-1")) == seq)
    media.routes_maps(True)
    time.sleep(0.3)
    st = edit(REMOVE_AUDIO_MAPPINGS, 0, upper)
    g.check("REMOVE_AUDIO_MAPPINGS of STREAM_INPUT 0 channels 2 to 7, milan-mediad routing by maps: SUCCESS",
            st == SUCCESS, str(st))
    g.check("GET_AUDIO_MAP STREAM_PORT_INPUT 0: channels 0 and 1 left", get_map(0) == [(0, 0, 0, 0), (0, 1, 1, 0)],
            str(get_map(0)))
    time.sleep(0.2)
    x = peer.milan_dp(a.dp, a.shm)
    g.check("datapath: the edited map published, map_seq moved", x.get("input_map0") == "count:2 0.0>0.0 0.1>1.0"
            and int(x.get("map_seq", "-1")) > seq, f"{x.get('input_map0')} seq {x.get('map_seq')}")
    two = (u64(d.get((D_STREAM_INPUT, 0), b"\0" * 82), 74) & ~(0x3FF << 22)) | (2 << 22)
    r, _ = c.command(SET_STREAM_FORMAT, struct.pack(">HHQ", D_STREAM_INPUT, 0, two))
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 to 2 channels once channels 2 to 7 are unmapped: SUCCESS "
            "(Milan v1.2 5.4.2.7)", r is not None and r["status"] == SUCCESS, str(r and r["status"]))
    st = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 2, 2, 0)])
    g.check("ADD_AUDIO_MAPPINGS of channel 2 into the 2-channel stream: BAD_ARGUMENTS", st == BAD_ARGUMENTS, str(st))
    eight = u64(d.get((D_STREAM_INPUT, 0), b"\0" * 82), 74)
    r, _ = c.command(SET_STREAM_FORMAT, struct.pack(">HHQ", D_STREAM_INPUT, 0, eight))
    st = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 3, 2, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS of stream channel 3 to cluster offset 2: SUCCESS, and published as such",
            st == SUCCESS and dp_map(0) == "count:3 0.0>0.0 0.1>1.0 0.3>2.0", f"{st} {dp_map(0)}")
    st = edit(REMOVE_AUDIO_MAPPINGS, 0, [(0, 3, 2, 0)])
    g.check("REMOVE_AUDIO_MAPPINGS of that crossed mapping: SUCCESS", st == SUCCESS, str(st))
    st = edit(ADD_AUDIO_MAPPINGS, 0, upper)
    g.check("SET_STREAM_FORMAT STREAM_INPUT 0 back to 8 channels and ADD_AUDIO_MAPPINGS of channels 2 to 7: "
            "SUCCESS", r is not None and r["status"] == SUCCESS and st == SUCCESS, f"{r and r['status']} {st}")
    time.sleep(0.2)
    g.check("GET_AUDIO_MAP and the datapath: STREAM_PORT_INPUT 0's map whole again",
            get_map(0) == [(0, j, j, 0) for j in range(8)]
            and dp_map(0) == "count:8 " + " ".join(f"0.{j}>{j}.0" for j in range(8)), dp_map(0))
    # the loopback's clusters, every STREAM_PORT_INPUT's offsets 8 and 9: a stream channel onto Loopback In beside
    # its own cluster, and one source for each of the two across the ports
    lo = LOOPBACK_OFFSET
    whole = "count:8 " + " ".join(f"2.{j}>{j}.0" for j in range(8))
    st = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 3, lo + 2, 0)])
    g.check("ADD_AUDIO_MAPPINGS onto STREAM_PORT_INPUT 0's cluster offset 10, past its 10 clusters: BAD_ARGUMENTS",
            st == BAD_ARGUMENTS, str(st))
    st = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 3, lo, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS of STREAM_INPUT 0 channel 3 onto Loopback In 01 (STREAM_PORT_INPUT 0 cluster offset "
            "8), its own cluster kept: SUCCESS, published", st == SUCCESS and dp_map(0).startswith("count:9 ")
            and {"0.3>3.0", f"0.3>{lo}.0"} <= set(dp_map(0).split()), f"{st} {dp_map(0)}")
    st = edit(ADD_AUDIO_MAPPINGS, 2, [(2, 1, lo, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS onto Loopback In 01 from STREAM_PORT_INPUT 2, while STREAM_PORT_INPUT 0 feeds it: "
            "BAD_ARGUMENTS, its map as it was", st == BAD_ARGUMENTS and dp_map(2) == whole, f"{st} {dp_map(2)}")
    st = edit(ADD_AUDIO_MAPPINGS, 2, [(2, 1, lo + 1, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS onto Loopback In 02 from STREAM_PORT_INPUT 2: SUCCESS, the two take a source each",
            st == SUCCESS and f"2.1>{lo + 1}.0" in dp_map(2).split(), f"{st} {dp_map(2)}")
    st = edit(REMOVE_AUDIO_MAPPINGS, 0, [(0, 3, lo, 0)])
    st2 = edit(ADD_AUDIO_MAPPINGS, 2, [(2, 1, lo, 0)])
    time.sleep(0.2)
    g.check("STREAM_PORT_INPUT 0's mapping removed, STREAM_PORT_INPUT 2's onto Loopback In 01 is taken: SUCCESS",
            st == SUCCESS and st2 == SUCCESS and f"2.1>{lo}.0" in dp_map(2).split(), f"{st} {st2} {dp_map(2)}")
    st = edit(REMOVE_AUDIO_MAPPINGS, 2, [(2, 1, lo, 0), (2, 1, lo + 1, 0)])
    time.sleep(0.2)
    g.check("REMOVE_AUDIO_MAPPINGS of both: the input ports' maps the model's again",
            st == SUCCESS and dp_map(2) == whole
            and dp_map(0) == "count:8 " + " ".join(f"0.{j}>{j}.0" for j in range(8)), f"{st} {dp_map(0)} {dp_map(2)}")
    media.routes_maps(False)
    time.sleep(0.3)


def check_presentation_offset(g: peer.Grader, c: Controller, a, media: FakeMedia) -> None:
    """SET_STREAM_INFO's presentation time offset on a STREAM_OUTPUT (Milan v1.2 5.3.7.6, 5.4.2.9): the datapath
    block tells the talker, GET_STREAM_INFO reports the offset the talker uses (5.4.2.10.2), and a value past
    0x7FFFFFFF is refused."""
    def source(k: int) -> str:
        return peer.milan_dp(a.dp, a.shm).get(f"source{k}", "")

    g.check("datapath: source 1 at the talker's default presentation time offset before any SET_STREAM_INFO",
            source(1).endswith(" pto:default"), source(1))
    media.set_pto(1500000)
    time.sleep(0.3)
    r, _ = c.command(GET_STREAM_INFO, struct.pack(">HH", D_STREAM_OUTPUT, 2))
    g.check("GET_STREAM_INFO STREAM_OUTPUT 2, no SET_STREAM_INFO: the 1.5 ms the talker reports using "
            "(Milan v1.2 5.4.2.10.2)", r is not None and r["status"] == SUCCESS and u32(r["payload"], 24) == 1500000,
            str(r and u32(r["payload"], 24)))
    media.set_pto(DEFAULT_PTO_NS)
    r = set_presentation_offset(c, 1, 500000)
    g.check("SET_STREAM_INFO STREAM_OUTPUT 1 MSRP_ACC_LAT_VALID 500 us: SUCCESS, the flag and the value echoed "
            "(Milan v1.2 5.4.2.9)", r is not None and r["status"] == SUCCESS
            and u32(r["payload"], 4) & MSRP_ACC_LAT_VALID != 0 and u32(r["payload"], 24) == 500000,
            r["payload"][:32].hex() if r else "none")
    time.sleep(0.2)
    g.check("datapath: source 1's presentation time offset is 500 us, for the talker",
            source(1).endswith(" pto:500000"), source(1))
    r = set_presentation_offset(c, 1, 0x80000000)
    g.check("SET_STREAM_INFO STREAM_OUTPUT 1 past 0x7FFFFFFF ns: BAD_ARGUMENTS, the datapath's unchanged",
            r is not None and r["status"] == BAD_ARGUMENTS and source(1).endswith(" pto:500000"),
            f"{r and r['status']} {source(1)}")
    set_presentation_offset(c, 1, DEFAULT_PTO_NS)
    time.sleep(0.2)
    r, _ = c.command(GET_STREAM_INFO, struct.pack(">HH", D_STREAM_OUTPUT, 1))
    g.check("GET_STREAM_INFO STREAM_OUTPUT 1 after SET_STREAM_INFO back to 2 ms: 2 ms", r is not None
            and r["status"] == SUCCESS and u32(r["payload"], 24) == DEFAULT_PTO_NS, str(r and u32(r["payload"], 24)))


def check_output_maps(g: peer.Grader, c: Controller, a, media: FakeMedia) -> None:
    """ADD_AUDIO_MAPPINGS and REMOVE_AUDIO_MAPPINGS on the STREAM_PORT_OUTPUTs (Milan v1.2 5.3.9.1, 5.4.2.26 to
    5.4.2.28): refused while milan-mediad's talker does not send by the maps; then each mapping checked (a stream
    channel within its format, a cluster within the port, one source a stream channel), the accepted ones
    published in the datapath block and notified to the other registered controller."""
    def dp_map(k: int) -> str:
        return peer.milan_dp(a.dp, a.shm).get(f"output_map{k}", "")

    def edit(cmd: int, port: int, rows: list) -> int | None:
        return map_edit(c, cmd, D_STREAM_PORT_OUTPUT, port, rows)

    def get_map(port: int) -> list:
        return audio_map(c, D_STREAM_PORT_OUTPUT, port) or []

    def identity(k: int, ch: int) -> str:
        return f"count:{ch} " + " ".join(f"{k}.{j}>{j}.0" for j in range(ch))

    def same_rows(published: str, want: str) -> bool:
        """A map is a set of mappings: the same rows in any order."""
        return sorted(published.split()) == sorted(want.split())

    for k, ch in enumerate(AAF_CHANNELS):
        g.check(f"datapath: STREAM_PORT_OUTPUT {k}'s map is the model's, its {ch} clusters into STREAM_OUTPUT {k}",
                dp_map(k) == identity(k, ch), dp_map(k))
    last = (0, 7, 7, 0)
    g.check("REMOVE_AUDIO_MAPPINGS on STREAM_PORT_OUTPUT 0 while the talker does not send by maps: NOT_SUPPORTED",
            edit(REMOVE_AUDIO_MAPPINGS, 0, [last]) == NOT_SUPPORTED and dp_map(0) == identity(0, 8), dp_map(0))
    media.sends_by_maps(True)
    time.sleep(0.3)
    c.command(REGISTER_UNSOL, b"\0" * 4, controller=CONTROLLER_B)
    t = time.monotonic()
    st = edit(REMOVE_AUDIO_MAPPINGS, 0, [last])
    n = c.wire.wait(lambda f: is_aecp(f) and parse_aecp(f[14:]).get("unsolicited")
                    and parse_aecp(f[14:])["controller"] == CONTROLLER_B
                    and parse_aecp(f[14:])["cmd"] == REMOVE_AUDIO_MAPPINGS, 1.0, t)
    g.check("REMOVE_AUDIO_MAPPINGS of STREAM_OUTPUT 0 channel 7: SUCCESS, and an unsolicited notification to the "
            "other registered controller (Milan v1.2 5.4.5.2)", st == SUCCESS and n is not None,
            f"{st} {n is not None}")
    time.sleep(0.2)
    g.check("GET_AUDIO_MAP and the datapath: channel 7 of STREAM_OUTPUT 0 unmapped, so silent",
            get_map(0) == [(0, j, j, 0) for j in range(7)] and dp_map(0).startswith("count:7 "), dp_map(0))
    st = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 7, 0, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS of cluster offset 0 into STREAM_OUTPUT 0 channel 7 too: SUCCESS, a cluster feeds "
            "two channels", st == SUCCESS and dp_map(0).endswith(" 0.7>0.0"), f"{st} {dp_map(0)}")
    st = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 6, 1, 0)])
    g.check("ADD_AUDIO_MAPPINGS of a mapped stream channel from another cluster: BAD_ARGUMENTS "
            "(Milan v1.2 5.4.2.27)", st == BAD_ARGUMENTS, str(st))
    st = edit(REMOVE_AUDIO_MAPPINGS, 0, [(0, 6, 6, 0)])
    st2 = edit(ADD_AUDIO_MAPPINGS, 0, [(0, 6, 1, 0), (0, 6, 2, 0)])
    g.check("ADD_AUDIO_MAPPINGS of one stream channel from two clusters in one command: BAD_ARGUMENTS, none added "
            "(Milan v1.2 5.4.2.27)", st == SUCCESS and st2 == BAD_ARGUMENTS and " 0.6>" not in dp_map(0),
            f"{st} {st2} {dp_map(0)}")
    for rows, what in (([(2, 4, 0, 0)], "STREAM_OUTPUT 2's channel 4, past its 4 channels"),
                       ([(0, 6, 10, 0)], "cluster offset 10, past STREAM_PORT_OUTPUT 0's 10 clusters"),
                       ([(0, 6, 5, 1)], "cluster channel 1 of a mono cluster"),
                       ([(5, 0, 0, 0)], "STREAM_OUTPUT 5, which does not exist"),
                       ([(4, 0, 0, 0)], "the CRF output, which carries no audio channel")):
        st = edit(ADD_AUDIO_MAPPINGS, 0, rows)
        g.check(f"ADD_AUDIO_MAPPINGS of {what}: BAD_ARGUMENTS (Milan v1.2 5.4.2.27)", st == BAD_ARGUMENTS, str(st))
    st = edit(REMOVE_AUDIO_MAPPINGS, 3, [(3, 0, 0, 0)])
    st2 = edit(ADD_AUDIO_MAPPINGS, 1, [(3, 0, 3, 0)])
    time.sleep(0.2)
    g.check("a mapping across ports: STREAM_OUTPUT 3 channel 0 from STREAM_PORT_OUTPUT 1's cluster offset 3: "
            "SUCCESS, published on port 1", st == SUCCESS and st2 == SUCCESS and dp_map(1).endswith(" 3.0>3.0"),
            f"{st} {st2} {dp_map(1)}")
    st = edit(ADD_AUDIO_MAPPINGS, 3, [(3, 0, 0, 0)])
    g.check("ADD_AUDIO_MAPPINGS of that stream channel on its own port again: BAD_ARGUMENTS, one source each "
            "(Milan v1.2 5.4.2.27)", st == BAD_ARGUMENTS, str(st))
    # back to the model's map
    edit(REMOVE_AUDIO_MAPPINGS, 1, [(3, 0, 3, 0)])
    edit(ADD_AUDIO_MAPPINGS, 3, [(3, 0, 0, 0)])
    edit(REMOVE_AUDIO_MAPPINGS, 0, [(0, 7, 0, 0)])
    edit(ADD_AUDIO_MAPPINGS, 0, [(0, 6, 6, 0), (0, 7, 7, 0)])
    # the loopback's clusters, here STREAM_PORT_OUTPUT 3's offsets 8 and 9: in place of the clusters the model puts
    # on STREAM_OUTPUT 3 channels 0 and 1, and Loopback Out 01 on STREAM_OUTPUT 0 channel 7 too, across ports, and
    # from STREAM_PORT_OUTPUT 1's own onto STREAM_OUTPUT 1 channel 5
    lo = LOOPBACK_OFFSET
    loop_rows = [(3, 0, lo, 0), (3, 1, lo + 1, 0)]
    st = edit(REMOVE_AUDIO_MAPPINGS, 3, [(3, 0, 0, 0), (3, 1, 1, 0)])
    st2 = edit(ADD_AUDIO_MAPPINGS, 3, [(3, 0, lo + 2, 0)])
    g.check("ADD_AUDIO_MAPPINGS of STREAM_PORT_OUTPUT 3's cluster offset 10, past its 10 clusters, onto a free "
            "stream channel: BAD_ARGUMENTS (Milan v1.2 5.4.2.27)", st == SUCCESS and st2 == BAD_ARGUMENTS, f"{st} {st2}")
    st = edit(ADD_AUDIO_MAPPINGS, 3, loop_rows)
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS of Loopback Out 01 and 02 (STREAM_PORT_OUTPUT 3 cluster offsets 8, 9) onto STREAM_OUTPUT 3 "
            "channels 0 and 1: SUCCESS, in GET_AUDIO_MAP and published (Milan v1.2 5.4.2.27)",
            st == SUCCESS and set(loop_rows) <= set(get_map(3))
            and {f"3.0>{lo}.0", f"3.1>{lo + 1}.0"} <= set(dp_map(3).split()), f"{st} {get_map(3)} {dp_map(3)}")
    st = edit(REMOVE_AUDIO_MAPPINGS, 0, [(0, 7, 7, 0)])
    st2 = edit(ADD_AUDIO_MAPPINGS, 3, [(0, 7, lo, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS of Loopback Out 01 onto STREAM_OUTPUT 0 channel 7 as well: SUCCESS, published on port 3",
            st == SUCCESS and st2 == SUCCESS and f"0.7>{lo}.0" in dp_map(3).split(), f"{st} {st2} {dp_map(3)}")
    st = edit(REMOVE_AUDIO_MAPPINGS, 1, [(1, 5, 5, 0)])
    st2 = edit(ADD_AUDIO_MAPPINGS, 1, [(1, 5, lo + 1, 0)])
    time.sleep(0.2)
    g.check("ADD_AUDIO_MAPPINGS of STREAM_PORT_OUTPUT 1's Loopback Out 02 onto STREAM_OUTPUT 1 channel 5: SUCCESS, "
            "published on port 1: the loopback is on every output port", st == SUCCESS and st2 == SUCCESS
            and f"1.5>{lo + 1}.0" in dp_map(1).split(), f"{st} {st2} {dp_map(1)}")
    edit(REMOVE_AUDIO_MAPPINGS, 1, [(1, 5, lo + 1, 0)])
    edit(ADD_AUDIO_MAPPINGS, 1, [(1, 5, 5, 0)])
    edit(REMOVE_AUDIO_MAPPINGS, 3, [(0, 7, lo, 0)] + loop_rows)
    edit(ADD_AUDIO_MAPPINGS, 0, [(0, 7, 7, 0)])
    edit(ADD_AUDIO_MAPPINGS, 3, [(3, 0, 0, 0), (3, 1, 1, 0)])
    time.sleep(0.2)
    g.check("GET_AUDIO_MAP and the datapath: every STREAM_PORT_OUTPUT's map the model's again",
            all(same_rows(dp_map(k), identity(k, ch)) for k, ch in enumerate(AAF_CHANNELS))
            and sorted(get_map(0)) == [(0, j, j, 0) for j in range(8)], str([dp_map(k) for k in range(4)]))
    c.command(DEREGISTER_UNSOL, b"", controller=CONTROLLER_B)
    media.sends_by_maps(False)
    time.sleep(0.3)


def check_notifications(g: peer.Grader, c: Controller) -> None:
    """REGISTER_UNSOLICITED_NOTIFICATION, then a change by another controller reaches this one (Milan v1.2
    5.4.2.21, 5.4.5)."""
    r, _ = c.command(REGISTER_UNSOL, b"\0" * 4)
    g.check("REGISTER_UNSOLICITED_NOTIFICATION: SUCCESS", r is not None and r["status"] == SUCCESS)
    t = time.monotonic()
    c.command(SET_NAME, struct.pack(">HHHH", D_ENTITY, 0, 0, 0) + b"renamed".ljust(64, b"\0"),
              controller=CONTROLLER_B)
    n = c.wire.wait(lambda f: is_aecp(f) and parse_aecp(f[14:]).get("unsolicited")
                    and parse_aecp(f[14:])["controller"] == peer.CONTROLLER
                    and parse_aecp(f[14:])["cmd"] == SET_NAME, 1.0, t)
    g.check("an unsolicited SET_NAME notification to the registered controller", n is not None,
            f"after {(n[0] - t) * 1000:.0f} ms" if n else "none in 1 s")
    c.command(SET_NAME, struct.pack(">HHHH", D_ENTITY, 0, 0, 0) + ENTITY_NAME.encode().ljust(64, b"\0"))
    r, dt = c.command(DEREGISTER_UNSOL, b"")
    g.check("DEREGISTER_UNSOLICITED_NOTIFICATION: SUCCESS", r is not None and r["status"] == SUCCESS,
            f"{r and r['status']} after {dt * 1000:.0f} ms")


def bind(g: peer.Grader, c: Controller, wire: peer.Wire, eid: int, a, luid: int, tuid: int, stream: int,
         flags: int = 0) -> None:
    """ACMP BIND_RX (CONNECT_RX_COMMAND, Milan v1.2 5.5.2) on STREAM_INPUT luid, its probe of the talker, the
    talker's answer, and the settled sink in the datapath block and in GET_STREAM_INFO. `flags` are the command's
    (STREAMING_WAIT: bound and stopped, Milan v1.2 5.5.3.5.3)."""
    t = time.monotonic()
    seq = 0x6000 + luid
    wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.BIND_RX_CMD, controller=peer.CONTROLLER, talker=peer.TALKER_PEER,
                                            listener=eid, tuid=tuid, luid=luid, seq=seq, flags=flags))
    rsp = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, peer.BIND_RX_RSP)(f)
                    and peer.parse_acmp(f[14:])["seq"] == seq, 1.0, t)
    g.check(f"ACMP BIND_RX STREAM_INPUT {luid}: SUCCESS", rsp is not None
            and peer.parse_acmp(rsp[1][14:])["status"] == 0, str(rsp and peer.parse_acmp(rsp[1][14:])["status"]))
    probe = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, peer.PROBE_TX_CMD)(f)
                      and peer.parse_acmp(f[14:])["luid"] == luid, 1.0, t)
    if not g.check(f"ACMP STREAM_INPUT {luid}: PROBE_TX_COMMAND to talker unique id {tuid}", probe is not None
                   and peer.parse_acmp(probe[1][14:])["tuid"] == tuid):
        return
    q = peer.parse_acmp(probe[1][14:])
    wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_RSP, stream_id=stream, controller=q["controller"],
                                            talker=peer.TALKER_PEER, listener=eid, tuid=q["tuid"], luid=q["luid"],
                                            dmac=peer.PEER_STREAM_DMAC + tuid, seq=q["seq"], vlan=2))
    sink = ""
    for _ in range(50):
        sink = peer.milan_dp(a.dp, a.shm).get(f"sink{luid}", "")
        if f"stream_id:{stream:016x}" in sink and "listening:1" in sink:
            break
        time.sleep(0.02)
    g.check(f"datapath: sink {luid} listening to stream {stream:016x}", f"stream_id:{stream:016x}" in sink
            and "listening:1" in sink, sink)
    r, _ = c.command(GET_STREAM_INFO, struct.pack(">HH", D_STREAM_INPUT, luid))
    ok = r is not None and r["status"] == SUCCESS
    g.check(f"GET_STREAM_INFO STREAM_INPUT {luid}: bound to the stream (CONNECTED, STREAM_ID_VALID)", ok
            and u32(r["payload"], 4) & 0x44000000 == 0x44000000 and u64(r["payload"], 16) == stream,
            r["payload"][4:24].hex() if r else "none")


def check_bound_counters(g: peer.Grader, c: Controller, a, media: FakeMedia) -> None:
    """Milan v1.2 5.3.8.10: an input's counters start from zero when it goes from not bound to bound. The datapath
    block counts those changes per sink; until milan-mediad's counters belong to the latest, they read zero."""
    dp = peer.milan_dp(a.dp, a.shm)
    binds = [dp.get(f"sink{k}", "") for k in (0, CRF_INDEX)]
    g.check("datapath: each sink bound once (bound:1 binds:1)", all("bound:1 binds:1" in b for b in binds), str(binds))
    time.sleep(0.3)
    for index, table in ((0, SI0_VALUES), (CRF_INDEX, SI1_VALUES)):
        v, q = counters(c, D_STREAM_INPUT, index)
        g.check(f"GET_COUNTERS STREAM_INPUT {index} just bound, its counters not yet zeroed by milan-mediad: valid "
                "0xf3f, all zero", v == 0xF3F and q == [0] * 12, f"{v} {q}")
    media.counters("listener", 0xF3F, 1, {11: 1})
    media.counters("crf", 0xF3F, 1, {0: 1, 11: 2})
    time.sleep(0.3)
    v0, q0 = counters(c, D_STREAM_INPUT, 0)
    v1, q1 = counters(c, D_STREAM_INPUT, CRF_INDEX)
    g.check("GET_COUNTERS STREAM_INPUT 0 and 4 once milan-mediad counts for the binding: its counters",
            (v0, q0, v1, q1) == (0xF3F, values(0xF3F, {11: 1}), 0xF3F, values(0xF3F, {0: 1, 11: 2})),
            f"{q0} {q1}")


def check_gm_changes(g: peer.Grader, c: Controller, ptp: Flexptpd) -> None:
    """GPTP_GM_CHANGED counts each change of grandmaster, and each is notified to a registered controller by an
    unsolicited GET_COUNTERS of the AVB_INTERFACE (Milan v1.2 5.4.5.2, Tables 5.13 and 5.22; IEEE 1722.1-2021
    Table 7-155). flexptpd restarted under the same grandmaster counts 2: it starts on its own clock, then selects
    that grandmaster again."""
    def gm_changed() -> int:
        v, q = counters(c, D_AVB_INTERFACE, 0)
        return q[5] if v is not None and v & (1 << 5) else -1

    def notified(want: int, since: float, timeout: float = 3.0):
        def match(f: bytes) -> bool:
            if not is_aecp(f):
                return False
            q = parse_aecp(f[14:])
            p = q["payload"]
            return (q["msg"] == AEM_RSP and q["unsolicited"] and q["cmd"] == GET_COUNTERS
                    and q["controller"] == CONTROLLER_B and len(p) >= 32
                    and (u16(p, 0), u16(p, 2)) == (D_AVB_INTERFACE, 0) and u32(p, 8 + 4 * 5) == want)
        return c.wire.wait(match, timeout, since)

    c.command(REGISTER_UNSOL, b"\0" * 4, controller=CONTROLLER_B)
    n = gm_changed()
    time.sleep(1.1)
    t = time.monotonic()
    ptp.replace(live=True)          # flexptpd restarted: a new block, its own clock, then the same grandmaster
    # milan-ctrld maps the new block once the old one has been still for 2 s (GPTP_STALE_MS), and counts it at the
    # next poll that shows it updating: wait up to 5 s for that notification
    restarted = notified(n + 2, t, 5.0)
    g.check("flexptpd restarted under the same grandmaster: its own clock, then that grandmaster again: "
            "GPTP_GM_CHANGED +2, notified", n >= 0 and restarted is not None and gm_changed() == n + 2,
            f"{n} -> {gm_changed()}")
    n += 2
    time.sleep(1.1)
    # the port down or listening: flexptpd names this board its own grandmaster until a grandmaster is selected
    # again, as when the grandmaster's link is lost and back. After the first grandmaster since boot, that is a
    # change each way, as GET_AVB_INFO reports the grandmaster: two, each notified
    t = time.monotonic()
    ptp.listening = True
    lost = notified(n + 1, t)
    time.sleep(1.1)
    t = time.monotonic()
    ptp.listening = False
    back = notified(n + 2, t)
    g.check("flexptpd's port listening as its own grandmaster (the grandmaster lost), then the same grandmaster "
            "again: GPTP_GM_CHANGED +2, each notified", lost is not None and back is not None and gm_changed() == n + 2,
            f"{n} -> {gm_changed()}")
    n += 2
    time.sleep(1.1)
    # the grandmaster lost and back between two polls: the same one is read, flexptpd's count is 2 further
    t = time.monotonic()
    ptp.gm_changes += 2
    both = notified(n + 2, t)
    g.check("the grandmaster lost and back between two polls: GPTP_GM_CHANGED +2, notified",
            both is not None and gm_changed() == n + 2, f"{n} -> {gm_changed()}")
    n += 2
    time.sleep(1.1)
    for k, gm in ((1, peer.GM_B), (2, GM)):
        t = time.monotonic()
        ptp.gm = gm
        r = notified(n + k, t)
        g.check(f"grandmaster change {k} (to {gm:#018x}): an unsolicited GET_COUNTERS AVB_INTERFACE 0 with "
                f"GPTP_GM_CHANGED {n + k} (Milan v1.2 5.4.5.2, Table 5.22)", r is not None)
        g.check(f"grandmaster change {k}: GET_COUNTERS GPTP_GM_CHANGED {n + k} (Milan v1.2 Table 5.13)",
                gm_changed() == n + k, str(gm_changed()))
        time.sleep(1.1)
    c.command(DEREGISTER_UNSOL, b"", controller=CONTROLLER_B)


def check_gptp_faults(g: peer.Grader, c: Controller, ptp: Flexptpd) -> None:
    """On INTERNAL, CLOCK_DOMAIN 0 is always locked (Milan v1.2 5.3.11.2): flexptpd's status (softfab.c poll_gptp),
    live only while its block's update count moves and expired after 2 s without one, moves asCapable but never
    LOCKED/UNLOCKED. A stopped, stuck or replaced publisher clears AS_CAPABLE, and updates bring it back."""
    def lock_counts() -> tuple[int, int]:
        v, q = counters(c, D_CLOCK_DOMAIN, 0)
        return (q[0], q[1]) if v == 0x3 else (-1, -1)

    def avb_flags() -> int:
        r, _ = c.command(GET_AVB_INFO, struct.pack(">HH", D_AVB_INTERFACE, 0))
        return r["payload"][17] if r is not None and r["status"] == SUCCESS else -1

    def steady(what: str) -> None:
        now = lock_counts()
        g.check(f"{what}: CLOCK_DOMAIN LOCKED/UNLOCKED unchanged on INTERNAL", now == (locks, unlocks),
                f"{locks}/{unlocks} -> {now[0]}/{now[1]}")

    locks, unlocks = lock_counts()
    g.check("INTERNAL: CLOCK_DOMAIN locked (LOCKED = UNLOCKED + 1)", locks == unlocks + 1 and locks >= 1,
            f"{locks}/{unlocks}")
    # 1. updates stop, the block stays: three stale periods
    ptp.pause()
    time.sleep(6.5)
    steady("flexptpd stopped, its block left (6.5 s)")
    g.check("flexptpd stopped: GET_AVB_INFO no longer AS_CAPABLE (gPTP still enabled)", avb_flags() == 0x2,
            f"flags {avb_flags():#x}")
    ptp.resume()
    time.sleep(1.0)
    steady("flexptpd updating again")
    g.check("flexptpd updating again: AS_CAPABLE|GPTP_ENABLED", avb_flags() == 0x3, f"flags {avb_flags():#x}")
    time.sleep(2.5)
    steady("flexptpd live for 2.5 s more")
    # 2. a writer stuck mid-copy: seq odd, every read refused
    ptp.stick_odd()
    time.sleep(4.5)
    steady("status block seq left odd (4.5 s)")
    g.check("status block seq left odd: no longer AS_CAPABLE", avb_flags() == 0x2, f"flags {avb_flags():#x}")
    ptp.unstick()
    time.sleep(1.0)
    steady("seq even and updating again")
    g.check("seq even and updating again: AS_CAPABLE|GPTP_ENABLED", avb_flags() == 0x3, f"flags {avb_flags():#x}")
    # 3. a new flexptpd's block replaces the old under its name, and updates
    ptp.replace(live=True)
    time.sleep(4.5)
    steady("a new, updating block under the name (4.5 s)")
    g.check("a new, updating block: AS_CAPABLE|GPTP_ENABLED", avb_flags() == 0x3, f"flags {avb_flags():#x}")
    # 4. a block that replaces it and never updates: not evidence of a live flexptpd
    ptp.replace(live=False)
    time.sleep(6.5)
    steady("a new block that never updates (6.5 s)")
    g.check("a new block that never updates: no longer AS_CAPABLE", avb_flags() == 0x2, f"flags {avb_flags():#x}")
    ptp.resume()
    time.sleep(1.0)
    steady("that block updating")
    g.check("that block updating: AS_CAPABLE|GPTP_ENABLED", avb_flags() == 0x3, f"flags {avb_flags():#x}")


def unbind(g: peer.Grader, wire: peer.Wire, eid: int, luid: int, tuid: int) -> None:
    t = time.monotonic()
    seq = 0x6100 + luid
    wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.UNBIND_RX_CMD, controller=peer.CONTROLLER, talker=peer.TALKER_PEER,
                                            listener=eid, tuid=tuid, luid=luid, seq=seq))
    rsp = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, peer.UNBIND_RX_RSP)(f)
                    and peer.parse_acmp(f[14:])["seq"] == seq, 1.0, t)
    g.check(f"ACMP UNBIND_RX STREAM_INPUT {luid}: SUCCESS", rsp is not None
            and peer.parse_acmp(rsp[1][14:])["status"] == 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--dp", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    probe = peer.socket.socket(peer.socket.AF_PACKET, peer.socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    # the generated image bakes the config's MAC; the DUT must have another, or a daemon that served the
    # image unchanged would pass every identity check
    yaml = (HERE.parent / "config" / "endstation_pb2_bridge.yaml").read_text()
    placeholder = bytes.fromhex(yaml.split('mac_address: "', 1)[1].split('"', 1)[0].replace(":", ""))
    g.check("identity: the DUT's MAC is not the generated image's placeholder", dut_mac != placeholder,
            f"{dut_mac.hex()} vs {placeholder.hex()}")
    a.shm = f"/milan-dp-aecp-{os.getpid()}"
    media_name = f"/milan-media-aecp-{os.getpid()}"
    gptp_name = f"flexptpd-aecp-{os.getpid()}"
    ptp = Flexptpd(gptp_name, eid)
    media = FakeMedia(media_name)
    wire = peer.Wire(a.peer, dut_mac)
    c = Controller(wire, dut_mac, eid, (peer.CONTROLLER, CONTROLLER_B))
    log = open(os.path.join(a.tmp, "ctrld-aecp.log"), "w")
    c.ctrld_pid = 0
    # the earlier image's journal at the path: a KLJ2 file (two 64 KiB slots, its magic in slot A's header)
    journal = os.path.join(a.tmp, "journal-aecp.bin")
    legacy = bytearray(b"\xff" * 0x20000)
    legacy[0:4] = struct.pack("<I", 0x324A4C4B)
    open(journal, "wb").write(legacy)
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", a.shm, "-m", media_name,
                             "-N", os.path.join(a.tmp, "journal-aecp.bin"), "-F", FIRMWARE_VERSION, "-S", SERIAL_NUMBER,
                             "-n", "-v"], stdout=log, stderr=log)
    c.ctrld_pid = proc.pid
    try:
        r = wire.wait(lambda f: peer.is_sub(peer.SUB_ADP, peer.ADP_AVAILABLE)(f)
                      and peer.parse_adp(f[14:])["gm"] == GM, 7.0)
        aside = journal + ".klj2"
        g.check("journal: the KLJ2 file moved aside, unchanged, and a KLJ3 journal of 640 KiB in its place",
                os.path.exists(aside) and open(aside, "rb").read() == bytes(legacy)
                and os.path.getsize(journal) == 0xA0000, f"{os.path.getsize(journal):#x}")
        log.flush()
        boot = [line for line in open(os.path.join(a.tmp, "ctrld-aecp.log")) if "saved state at boot" in line]
        g.check("journal: the store read the KLJ2 header as legacy and booted blank (nvm_store.c, nvm_legacy_check)",
                bool(boot) and "legacy 0x1" in boot[0] and "slot none" in boot[0], boot[0].strip() if boot else "")
        g.check("journal: the boot summary says when it was logged since boot and whether the wall clock was "
                "synchronised (no RTC: syslog stamps it in 1970 until NTP)",
                bool(boot) and re.search(r"\| \d+\.\d{3} s since boot, wall clock (not )?synchronised$",
                                         boot[0].strip()) is not None, boot[0].strip() if boot else "")
        if g.check("ADP: ENTITY_AVAILABLE (AECP open before ADP, Milan v1.2 5.6.1)", r is not None):
            p = peer.parse_adp(r[1][14:])
            g.check("ADP: entity_id is this board's, eth0's MAC expanded (the one ENTITY must carry, Table 7-2)",
                    p["entity_id"] == eid, f"{p['entity_id']:016x}")
            g.check(f"ADP: entity_model_id {MODEL_ID:#018x}, 5 sources, 5 sinks, AEM_SUPPORTED",
                    (p["entity_model_id"], p["talker_stream_sources"], p["listener_stream_sinks"])
                    == (MODEL_ID, STREAMS, STREAMS)
                    and p["entity_capabilities"] & 0x8 != 0)
        wire.wait(peer.is_sub(peer.SUB_MAAP, peer.MAAP_ANNOUNCE), 6.0)   # the talker's address, for GET_STREAM_INFO
        time.sleep(0.3)                                                    # the media block's first poll
        d = enumerate_model(g, c, eid, dut_mac)
        check_model(g, d, eid, dut_mac)
        check_milan_info(g, c)
        check_ownership(g, c)
        check_commands(g, c, d, eid, dut_mac, media)
        check_as_path(g, c, ptp, eid)
        check_settings(g, c, d, a)
        check_maps(g, c, d, a, media)
        check_presentation_offset(g, c, a, media)
        check_output_maps(g, c, a, media)
        check_notifications(g, c)
        bind(g, c, wire, eid, a, 0, 0, TALKER_STREAM_AAF)
        bind(g, c, wire, eid, a, CRF_INDEX, 1, TALKER_STREAM_CRF)
        check_bound_counters(g, c, a, media)
        unbind(g, wire, eid, 0, 0)
        unbind(g, wire, eid, CRF_INDEX, 1)
        check_gm_changes(g, c, ptp)
        check_gptp_faults(g, c, ptp)
        t = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        r = wire.wait(peer.is_sub(peer.SUB_ADP, peer.ADP_DEPARTING), 1.0, t)
        g.check("ADP: ENTITY_DEPARTING on SIGTERM", r is not None)
        rc = wait_exit(proc, 5)
        g.check("milan-ctrld exits 0", rc == 0, f"rc {rc}")
    finally:
        if proc.poll() is None:
            proc.kill()
        c.stop = True
        wire.stop = True
        ptp.close()
        media.close()
        try:
            os.unlink("/dev/shm" + a.shm)
        except OSError:
            pass
        log.close()
    print(f"aecp: {'PASS' if g.failed == 0 else 'FAIL'} ({g.failed} failed)")
    if g.failed:
        print("--- milan-ctrld log ---")
        print(open(os.path.join(a.tmp, "ctrld-aecp.log")).read())
    return 1 if g.failed else 0


if __name__ == "__main__":
    sys.exit(main())
