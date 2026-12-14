#!/usr/bin/env python3
# Usage: python3 srp.py --dut IFACE --peer IFACE --ctrld BINARY
#        --dp BINARY --entity FILE --tmp DIRECTORY
# Requires the isolated veth namespace prepared by its run-netns harness.
# Reads wire traffic and daemon state; writes receipts and reports checks.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""srp.py - milan-ctrld's MSRP and MVRP declarations, from the other end of a veth pair.

The peer plays the SRP participant of an AVB bridge port and grades what the
entity declares against IEEE 802.1Q-2018 clause 35 and Milan v1.2 4.3.3:

  Talker   none before a PROBE_TX_COMMAND or a Listener asks (Milan v1.2
           4.3.3.1); then one Talker Advertise for every STREAM_OUTPUT probed:
           stream_id the MAC then the index, destination MAAP base + n,
           VID 2, and the TSpec of Milan v1.2 Table 4.4 for its format
           (8 channels 217, CRF 29; MaxIntervalFrames 1;
           priority 3, rank 1), and the admitted idle slope in the datapath
           block; the SR class A Domain (6, 3, 2)
  licence  no source licensed before a Listener Ready; a Listener Ready
           registered for STREAM_OUTPUT 0 licenses it alone, in the datapath
           block; its Leave withdraws the licence
  Listener a STREAM_INPUT bound by ACMP to the peer's stream, whose Talker
           Advertise the peer declares, declares Listener Ready for it and
           joins its VLAN over MVRP; unbound, it leaves both
  Domain   the bridge's SR class A Domain on VID 5 is adopted: the Talkers
           are declared on it, the datapath block's streams carry it, and a
           registered controller is sent an unsolicited GET_AVB_INFO with the
           new SR class A mapping, and one with a new propagation delay
           (Milan v1.2 5.4.5.2, Table 5.22); a negative measured link delay
           (-80, -1, 0 ns) reads and is notified as 0, AS_CAPABLE kept
           (Milan v1.2 4.2.6.2.7)
  GET_STREAM_INFO's SRP words (Milan v1.2 5.4.2.10): a bound STREAM_INPUT
           reports the registered Talker Advertise's accumulated latency, then a
           Talker Failed's failure code and bridge ID; a STREAM_OUTPUT whose
           Talker SRP declares Failed (a 10 Mb/s link, milan-ctrld -L 10)
           reports MSRP_FAILURE_VALID and the code and bridge ID it declares
  maps     a STREAM_PORT_OUTPUT's map edit is taken while its stream is
           licensed, so streaming (Milan v1.2 5.3.9.1, Table 5.20)
"""
import argparse
import errno
import os
import socket
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peer  # noqa: E402
import aecp  # noqa: E402

MSRP, MVRP = 0x22EA, 0x88F5
MSRP_DA = bytes.fromhex("0180c200000e")
MVRP_DA = bytes.fromhex("0180c2000021")
# IEEE 802.1Q-2018 Table 35-1, attribute types
TALKER_ADVERTISE, TALKER_FAILED, LISTENER, DOMAIN = 1, 2, 3, 4
VID_ATTRIBUTE = 1
# 10.8.2.6 AttributeEvent and 35.2.2.7.2 the Listener declaration types
NEW, JOIN_IN, IN, JOIN_MT, MT, LV = range(6)
DECLARED = (NEW, JOIN_IN, JOIN_MT)
READY = 2
# the TSpec Table 4.4 gives each STREAM_OUTPUT of the 4x4 model
TSPECS = {0: 217, 1: 217, 2: 217, 3: 217, 4: 29}
PRIORITY_AND_RANK = 0x70
# the peer's Talker for STREAM_INPUT 0: the latency the bridge accumulated, and, declared Failed, its failure
PEER_LATENCY_NS = 100000
PEER_FAILURE_BRIDGE = 0x8000_0200_0000_0099
PEER_FAILURE_CODE = 3            # IEEE 802.1Q-2018 Table 35-6: no bandwidth for the stream on the bridge's port
# IEEE 802.1Q-2018 Table 35-6: the code a talker declares for a stream its link cannot carry
INSUFFICIENT_BANDWIDTH = 1


# ---- MRPDUs (IEEE 802.1Q-2018 10.8.1 and 35.2.2) ---------------------------------

def vector(first: bytes, events: list[int], declarations: list[int] | None = None, leave_all: bool = False) -> bytes:
    """One VectorAttribute: the header, FirstValue, ThreePackedEvents and, for a Listener, FourPackedEvents."""
    n = len(events)
    out = struct.pack(">H", (1 << 13 if leave_all else 0) | n) + first
    e = events + [0] * (-n % 3)
    out += bytes(((e[k] * 6) + e[k + 1]) * 6 + e[k + 2] for k in range(0, len(e), 3))
    if declarations is not None:
        d = declarations + [0] * (-n % 4)
        out += bytes(((d[k] * 4 + d[k + 1]) * 4 + d[k + 2]) * 4 + d[k + 3] for k in range(0, len(d), 4))
    return out


def msrp_message(attr: int, length: int, vectors: bytes) -> bytes:
    body = vectors + b"\0\0"
    return struct.pack(">BBH", attr, length, len(body)) + body


def msrpdu(*messages: bytes) -> bytes:
    return b"\0" + b"".join(messages) + b"\0\0"


def mvrpdu(vectors: bytes) -> bytes:
    return b"\0" + struct.pack(">BB", VID_ATTRIBUTE, 2) + vectors + b"\0\0" + b"\0\0"


def unpack3(data: bytes, n: int) -> list[int]:
    out = []
    for b in data:
        out += [b // 36, (b // 6) % 6, b % 6]
    return out[:n]


def unpack4(data: bytes, n: int) -> list[int]:
    out = []
    for b in data:
        out += [b // 64, (b // 16) % 4, (b // 4) % 4, b % 4]
    return out[:n]


def parse_msrp(pdu: bytes) -> list[dict]:
    """Every attribute value of an MSRPDU, its event and (for a Listener) its declaration type."""
    out, p = [], 1
    while p + 4 <= len(pdu) and pdu[p] != 0:
        attr, alen, llen = pdu[p], pdu[p + 1], struct.unpack_from(">H", pdu, p + 2)[0]
        q, end = p + 4, p + 4 + llen
        while q + 2 <= end:
            hdr = struct.unpack_from(">H", pdu, q)[0]
            if hdr == 0:
                break
            n, leave_all = hdr & 0x1FFF, hdr >> 13
            first = pdu[q + 2:q + 2 + alen]
            q += 2 + alen
            events = unpack3(pdu[q:q + (n + 2) // 3], n)
            q += (n + 2) // 3
            decl = [None] * n
            if attr == LISTENER:
                decl = unpack4(pdu[q:q + (n + 3) // 4], n)
                q += (n + 3) // 4
            for k in range(n):
                v = {"attr": attr, "event": events[k], "decl": decl[k], "leave_all": leave_all}
                if attr in (TALKER_ADVERTISE, TALKER_FAILED, LISTENER):
                    v["stream_id"] = int.from_bytes(first[0:8], "big") + k
                if attr in (TALKER_ADVERTISE, TALKER_FAILED):
                    v["da"] = int.from_bytes(first[8:14], "big") + k
                    v["vid"], v["max_frame"], v["interval"] = struct.unpack_from(">HHH", first, 14)
                    v["prio_rank"] = first[20]
                    v["latency"] = struct.unpack_from(">I", first, 21)[0]
                    v["failure"] = first[25:34]
                if attr == DOMAIN:
                    v["class_id"], v["priority"], v["vid"] = first[0] + k, first[1] + k, \
                        struct.unpack_from(">H", first, 2)[0] + k
                out.append(v)
        p = end
    return out


def parse_mvrp(pdu: bytes) -> list[dict]:
    out, p = [], 1
    while p + 2 <= len(pdu) and pdu[p] != 0:
        attr, alen = pdu[p], pdu[p + 1]
        q = p + 2
        while q + 2 <= len(pdu):
            hdr = struct.unpack_from(">H", pdu, q)[0]
            if hdr == 0:
                q += 2
                break
            n = hdr & 0x1FFF
            first = int.from_bytes(pdu[q + 2:q + 2 + alen], "big")
            q += 2 + alen
            events = unpack3(pdu[q:q + (n + 2) // 3], n)
            q += (n + 2) // 3
            out += [{"attr": attr, "vid": first + k, "event": events[k]} for k in range(n)]
        p = q
    return out


class Mrp:
    """Every MSRP and MVRP frame the DUT sends, timestamped, and a way to send ours."""

    def __init__(self, ifname: str, dut_mac: bytes):
        self.sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(peer.ETH_P_ALL))
        self.sock.bind((ifname, peer.ETH_P_ALL))
        self.src = self.sock.getsockname()[4]
        self.dut_mac = dut_mac
        self.frames: list[tuple[float, int, bytes]] = []
        self.lock = threading.Lock()
        self.stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        self.sock.settimeout(0.1)
        while not self.stop:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError as e:
                # a socket bound to an interface is told once that it went down
                if e.errno != errno.ENETDOWN:
                    raise
                continue
            if addr[2] == socket.PACKET_OUTGOING or len(data) < 15 or data[6:12] != self.dut_mac:
                continue
            et = struct.unpack(">H", data[12:14])[0]
            if et in (MSRP, MVRP):
                with self.lock:
                    self.frames.append((time.monotonic(), et, data[14:]))

    def send(self, et: int, pdu: bytes) -> None:
        f = (MSRP_DA if et == MSRP else MVRP_DA) + self.src + struct.pack(">H", et) + pdu
        self.sock.send(f + b"\0" * max(0, 60 - len(f)))

    def values(self, et: int, since: float) -> list[dict]:
        with self.lock:
            frames = [f for t, e, f in self.frames if e == et and t >= since]
        parse = parse_msrp if et == MSRP else parse_mvrp
        return [v for f in frames for v in parse(f)]

    def wait(self, et: int, pred, timeout: float, since: float):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            hits = [v for v in self.values(et, since) if pred(v)]
            if hits:
                return hits[-1]
            time.sleep(0.05)
        return None


def declared(v: dict) -> bool:
    return v["event"] in DECLARED


# IEEE 1722.1-2021 Table 7-147 and 7.4.16.2; Milan v1.2 Table 5.8: a STREAM_OUTPUT's GET_STREAM_INFO
DEST_MAC_VALID, REGISTERING_FAILED, REGISTERING = 0x10000000, 0x00000040, 0x00000001
MSRP_ACC_LAT_VALID, MSRP_FAILURE_VALID = 0x20000000, 0x08000000


def stream_info(c, index: int) -> tuple:
    """GET_STREAM_INFO of STREAM_OUTPUT index: (flags, stream_dest_mac, flags_ex), or None without a SUCCESS."""
    r, _ = c.command(aecp.GET_STREAM_INFO, struct.pack(">HH", aecp.D_STREAM_OUTPUT, index))
    if r is None or r["status"] != aecp.SUCCESS or len(r["payload"]) < 52:
        return None
    p = r["payload"]
    return aecp.u32(p, 4), int.from_bytes(p[28:34], "big"), aecp.u32(p, 48)


def avb_info(c):
    """GET_AVB_INFO of AVB_INTERFACE 0: (flags, the first msrp_mapping's (traffic_class, priority, vlan_id),
    msrp_mappings_count), or None without a SUCCESS (IEEE 1722.1-2021 7.4.40.2)."""
    r, _ = c.command(aecp.GET_AVB_INFO, struct.pack(">HH", aecp.D_AVB_INTERFACE, 0))
    if r is None or r["status"] != aecp.SUCCESS or len(r["payload"]) < 24:
        return None
    p = r["payload"]
    return p[17], (p[20], p[21], aecp.u16(p, 22)), aecp.u16(p, 18)


def wait_avb_delay(c, want: int, timeout: float = 3.0) -> tuple | None:
    """GET_AVB_INFO of AVB_INTERFACE 0 until its propagation_delay is `want`: (propagation_delay, flags) as last
    read, or None without a SUCCESS (IEEE 1722.1-2021 7.4.40.2)."""
    def read():
        r, _ = c.command(aecp.GET_AVB_INFO, struct.pack(">HH", aecp.D_AVB_INTERFACE, 0))
        if r is None or r["status"] != aecp.SUCCESS or len(r["payload"]) < 24:
            return None
        return aecp.u32(r["payload"], 12), r["payload"][17]
    end = time.monotonic() + timeout
    got = read()
    while time.monotonic() < end and (got is None or got[0] != want):
        time.sleep(0.1)
        got = read()
    return got


def srp_words(c, dtype: int, index: int) -> dict | None:
    """GET_STREAM_INFO's flags and SRP words (Milan v1.2 Figure 5.1), or None without a SUCCESS."""
    r, _ = c.command(aecp.GET_STREAM_INFO, struct.pack(">HH", dtype, index))
    if r is None or r["status"] != aecp.SUCCESS or len(r["payload"]) < 52:
        return None
    p = r["payload"]
    return {"flags": aecp.u32(p, 4), "latency": aecp.u32(p, 24), "code": p[34], "bridge": aecp.u64(p, 36),
            "flags_ex": aecp.u32(p, 48)}


def wait_words(c, dtype: int, index: int, pred, timeout: float = 3.0) -> dict | None:
    end = time.monotonic() + timeout
    w = srp_words(c, dtype, index)
    while time.monotonic() < end and not (w is not None and pred(w)):
        time.sleep(0.1)
        w = srp_words(c, dtype, index)
    return w


def talker_value(attr: int, stream: int, dmac: int, latency: int, failure: bytes = b"") -> bytes:
    """A Talker Advertise's or Talker Failed's FirstValue (IEEE 802.1Q-2018 35.2.2.8): the stream, its TSpec of
    8 channels, its rank, the accumulated latency, and a Talker Failed's FailureInformation."""
    return (struct.pack(">Q", stream) + dmac.to_bytes(6, "big")
            + struct.pack(">HHHBI", 2, 217, 1, PRIORITY_AND_RANK, latency) + failure)


def check_input_words(g, ctl, mrp: Mrp, domain: bytes, stream: int) -> None:
    """A STREAM_INPUT registering its bound stream's Talker reports the Talker's accumulated latency, and while the
    Talker is Failed its failure code and bridge ID (Milan v1.2 5.4.2.10.1, Table 5.9)."""
    w = wait_words(ctl, aecp.D_STREAM_INPUT, 0, lambda x: x["flags"] & MSRP_ACC_LAT_VALID != 0)
    g.check("GET_STREAM_INFO STREAM_INPUT 0 registering the Talker Advertise: MSRP_ACC_LAT_VALID, its accumulated "
            f"latency {PEER_LATENCY_NS} ns, no failure (Milan v1.2 5.4.2.10.1)", w is not None
            and w["latency"] == PEER_LATENCY_NS and w["flags"] & MSRP_FAILURE_VALID == 0 and w["code"] == 0, str(w))
    # the bridge's Talker turns Failed: declared beside the Advertise, the latest of the two registrations decides,
    # so the sink stays settled (a Talker no longer registered would send it back to probing, Milan v1.2 5.5.3.5.48)
    failure = PEER_FAILURE_BRIDGE.to_bytes(8, "big") + bytes([PEER_FAILURE_CODE])
    advertise = talker_value(TALKER_ADVERTISE, stream, peer.PEER_STREAM_DMAC, PEER_LATENCY_NS)
    failed = talker_value(TALKER_FAILED, stream, peer.PEER_STREAM_DMAC, PEER_LATENCY_NS, failure)
    end = time.monotonic() + 4.0
    w = None
    while time.monotonic() < end and not (w is not None and w["flags"] & MSRP_FAILURE_VALID):
        mrp.send(MSRP, msrpdu(domain, msrp_message(TALKER_FAILED, 34, vector(failed, [JOIN_IN]))))
        time.sleep(0.1)
        w = srp_words(ctl, aecp.D_STREAM_INPUT, 0)
    g.check("GET_STREAM_INFO STREAM_INPUT 0 registering a Talker Failed: REGISTERING_FAILED, MSRP_FAILURE_VALID, "
            "its failure code, bridge ID and accumulated latency (Milan v1.2 5.4.2.10.1, Table 5.9)", w is not None
            and w["flags"] & (REGISTERING_FAILED | MSRP_FAILURE_VALID) == REGISTERING_FAILED | MSRP_FAILURE_VALID
            and (w["code"], w["bridge"], w["latency"]) == (PEER_FAILURE_CODE, PEER_FAILURE_BRIDGE, PEER_LATENCY_NS),
            str(w))
    # and back to Advertise, the Failed withdrawn
    back = msrpdu(domain, msrp_message(TALKER_ADVERTISE, 25, vector(advertise, [JOIN_IN])),
                  msrp_message(TALKER_FAILED, 34, vector(failed, [LV])))
    end = time.monotonic() + 4.0
    while time.monotonic() < end and not (w is not None and w["flags"] & MSRP_FAILURE_VALID == 0):
        mrp.send(MSRP, back)
        time.sleep(0.1)
        w = srp_words(ctl, aecp.D_STREAM_INPUT, 0)
    g.check("GET_STREAM_INFO STREAM_INPUT 0 registering the Talker Advertise again: no failure reported",
            w is not None and w["flags"] & (REGISTERING_FAILED | MSRP_FAILURE_VALID) == 0 and w["code"] == 0
            and w["bridge"] == 0, str(w))


def check_output_map_while_streaming(g, ctl, media) -> None:
    """With source 0 licensed, so streaming (Milan v1.2 5.3.7.3), its port's map edits are taken, as GET_MILAN_INFO's
    TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING says (5.3.9.1, 5.4.2.27, 5.4.2.28)."""
    media.sends_by_maps(True)
    time.sleep(0.3)
    removed = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_OUTPUT, 0, [(0, 7, 7, 0)])
    added = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, aecp.D_STREAM_PORT_OUTPUT, 0, [(0, 7, 7, 0)])
    g.check("REMOVE and ADD_AUDIO_MAPPINGS on STREAM_PORT_OUTPUT 0 while source 0 streams: SUCCESS "
            "(Milan v1.2 5.3.9.1)", (removed, added) == (aecp.SUCCESS, aecp.SUCCESS), f"{removed} {added}")
    media.sends_by_maps(False)


def check_talker_failed(g, a, wire, mrp: Mrp, gptp_name: str, eid: int, mac: int) -> None:
    """milan-ctrld on a 10 Mb/s link (-L 10): its 7.5 Mb/s for class A cannot hold STREAM_OUTPUT 0's 16.6 Mb/s, so
    a probe declares that Talker Failed, with this entity's MAC as bridge ID and code 1 (IEEE 802.1Q-2018
    35.2.2.8.7, Table 35-6), and its GET_STREAM_INFO reports both (Milan v1.2 5.4.2.10.2, Table 5.11)."""
    shm = f"/milan-dp-srp-slow-{os.getpid()}"
    log = open(os.path.join(a.tmp, "ctrld-srp-slow.log"), "w")
    ctl = aecp.Controller(wire, mac.to_bytes(6, "big"), eid, (peer.CONTROLLER,))
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm, "-L", "10",
                             "-N", os.path.join(a.tmp, "journal-srp-slow.bin"), "-v"], stdout=log, stderr=log)
    try:
        for _ in range(200):
            if peer.milan_dp(a.dp, shm).get("maap_valid") == "1":
                break
            time.sleep(0.05)
        t = time.monotonic()
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                listener=peer.LISTENER_PEER, tuid=0, luid=0, seq=0x7400))
        v = mrp.wait(MSRP, lambda x: x["attr"] == TALKER_FAILED and declared(x) and x["stream_id"] == mac << 16,
                     5.0, t)
        g.check("MSRP at 10 Mb/s: a probe of STREAM_OUTPUT 0 declares its Talker Failed (Milan v1.2 4.3.3.2, "
                "802.1Q-2018 35.2.2.8)", v is not None, str(v))
        w = wait_words(ctl, aecp.D_STREAM_OUTPUT, 0, lambda x: x["flags"] & MSRP_FAILURE_VALID != 0)
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0 declaring a Talker Failed: MSRP_FAILURE_VALID, code 1, this entity's "
                "MAC as bridge ID (Milan v1.2 5.4.2.10.2, Table 5.11)", w is not None
                and w["flags"] & MSRP_FAILURE_VALID != 0 and (w["code"], w["bridge"]) == (INSUFFICIENT_BANDWIDTH, mac),
                str(w))
    finally:
        proc.terminate()
        try:
            wait_exit(proc, 5)
        except subprocess.TimeoutExpired:
            proc.kill()
        ctl.stop = True
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass


def output_notice(f: bytes, index: int) -> tuple[int, int] | None:
    """(flags, flags_ex) of a frame that is the DUT's unsolicited GET_STREAM_INFO of STREAM_OUTPUT index to the
    registered controller, else None (Milan v1.2 5.4.5.2, Table 5.22; IEEE 1722.1-2021 7.5.2)."""
    if not aecp.is_aecp(f):
        return None
    q = aecp.parse_aecp(f[14:])
    p = q["payload"]
    if (q["msg"] != aecp.AEM_RSP or not q.get("unsolicited", False) or q["cmd"] != aecp.GET_STREAM_INFO
            or q["controller"] != peer.CONTROLLER or len(p) < 52
            or (aecp.u16(p, 0), aecp.u16(p, 2)) != (aecp.D_STREAM_OUTPUT, index)):
        return None
    return aecp.u32(p, 4), aecp.u32(p, 48)


def avb_notice(f: bytes) -> tuple[int, int, int] | None:
    """(propagation_delay, and the first msrp_mapping's priority and vlan_id) of a frame that is the DUT's
    unsolicited GET_AVB_INFO of AVB_INTERFACE 0 to the registered controller, else None (Milan v1.2 5.4.5.2,
    Table 5.22; IEEE 1722.1-2021 7.4.40.2)."""
    if not aecp.is_aecp(f):
        return None
    q = aecp.parse_aecp(f[14:])
    p = q["payload"]
    if (q["msg"] != aecp.AEM_RSP or not q.get("unsolicited", False) or q["cmd"] != aecp.GET_AVB_INFO
            or q["controller"] != peer.CONTROLLER or len(p) < 24
            or (aecp.u16(p, 0), aecp.u16(p, 2)) != (aecp.D_AVB_INTERFACE, 0)):
        return None
    return aecp.u32(p, 12), p[21], aecp.u16(p, 22)


def unsolicited_output(c, index: int, pred, since: float, timeout: float = 3.0):
    """The first output_notice of STREAM_OUTPUT index since `since` whose (flags, flags_ex) meet pred, or None."""
    def match(f: bytes) -> bool:
        n = output_notice(f, index)
        return n is not None and pred(*n)
    return c.wire.wait(match, timeout, since)


# IEEE 1722.1-2021 Table 8-1 and 8.2.1.17; Milan v1.2 5.5.4.3, Table 5.47: GET_TX_STATE and its REGISTERING_FAILED
GET_TX_STATE_CMD, GET_TX_STATE_RSP, ACMP_REGISTERING_FAILED = 4, 5, 0x0040


def tx_state_flags(wire, eid: int, uid: int, seq: int) -> int | None:
    """The flags of the DUT's GET_TX_STATE_RESPONSE for its source uid, or None without a SUCCESS."""
    t = time.monotonic()
    wire.send(peer.ADP_ACMP_MC, peer.acmpdu(GET_TX_STATE_CMD, controller=peer.CONTROLLER, talker=eid, tuid=uid,
                                            seq=seq))
    r = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, GET_TX_STATE_RSP)(f) and peer.parse_acmp(f[14:])["seq"] == seq,
                  1.0, t)
    if r is None or peer.parse_acmp(r[1][14:])["status"] != 0:
        return None
    return peer.parse_acmp(r[1][14:])["flags"]


def wait_info(c, index: int, pred, timeout: float = 3.0):
    end = time.monotonic() + timeout
    info = stream_info(c, index)
    while time.monotonic() < end and not (info is not None and pred(info)):
        time.sleep(0.1)
        info = stream_info(c, index)
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--dut", "--peer", "--ctrld", "--dp", "--entity", "--tmp"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    probe = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    probe.bind((a.dut, 0))
    dut_mac = probe.getsockname()[4]
    probe.close()
    mac = peer.mac_int(dut_mac)
    eid = peer.mac_int(dut_mac[:3] + b"\xff\xfe" + dut_mac[3:])
    shm = f"/milan-dp-srp-{os.getpid()}"
    gptp_name = f"flexptpd-srp-{os.getpid()}"
    ptp = peer.FakeFlexptpd(gptp_name, eid)
    media_name = f"/milan-media-srp-{os.getpid()}"
    media = aecp.FakeMedia(media_name)
    wire = peer.Wire(a.peer, dut_mac)
    mrp = Mrp(a.peer, dut_mac)
    ctl = aecp.Controller(wire, dut_mac, eid, (peer.CONTROLLER,))
    log = open(os.path.join(a.tmp, "ctrld-srp.log"), "w")
    t0 = time.monotonic()
    proc = subprocess.Popen([a.ctrld, "-i", a.dut, "-e", a.entity, "-g", gptp_name, "-d", shm, "-m", media_name,
                             "-N", os.path.join(a.tmp, "journal-srp.bin"), "-v"], stdout=log, stderr=log)
    try:
        dp = {}
        for _ in range(200):
            dp = peer.milan_dp(a.dp, shm)
            if dp.get("maap_valid") == "1":
                break
            time.sleep(0.05)
        g.check("datapath: SRP attached (srp=1)", dp.get("srp") == "1", str(dp.get("srp")))
        if not g.check("MAAP: a range of five addresses", dp.get("maap_valid") == "1" and dp.get("maap_count") == "5",
                       f"{dp.get('maap_valid')}/{dp.get('maap_count')}"):
            return 1
        base = int(dp["maap_base"], 16)
        g.check("no source licensed before any Listener Ready",
                all("licensed:0" in dp.get(f"source{n}", "") for n in range(5)),
                str([dp.get(f"source{n}") for n in range(5)]))

        # Milan v1.2 4.3.3.1: no Talker before its destination is valid, which needs a probe or a Listener
        time.sleep(1.5)
        early = [v for v in mrp.values(MSRP, t0) if v["attr"] in (TALKER_ADVERTISE, TALKER_FAILED) and declared(v)]
        g.check("MSRP: no Talker declared while no PROBE_TX_COMMAND or Listener asks for one (Milan v1.2 4.3.3.1)",
                not early, str([hex(v["stream_id"]) for v in early]))
        av = avb_info(ctl)
        g.check("GET_AVB_INFO with SRP attached: SRP_ENABLED and one SR class A mapping, priority 3 VID 2 "
                "(IEEE 1722.1-2021 Table 7-150)", av is not None and av[0] & 0x04 != 0 and av[2] == 1
                and av[1][1:] == (3, 2), str(av))
        info = stream_info(ctl, 0)
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0 undeclared: STREAM_DEST_MAC_VALID clear, not REGISTERING "
                "(Milan v1.2 4.3.3.1, Table 5.8)", info is not None and info[0] & DEST_MAC_VALID == 0
                and info[2] & REGISTERING == 0, str(info and (hex(info[0]), hex(info[1]), hex(info[2]))))
        want = {(mac << 16) | n: n for n in range(5)}
        got = {}
        tp = time.monotonic()
        for n in range(5):
            wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                    listener=peer.LISTENER_PEER, tuid=n, luid=0, seq=0x7000 + n))
        end = time.monotonic() + 5.0
        while time.monotonic() < end and len(got) < 5:
            for v in mrp.values(MSRP, tp):
                if v["attr"] == TALKER_ADVERTISE and declared(v) and v["stream_id"] in want:
                    got[v["stream_id"]] = v
            time.sleep(0.05)
        g.check("MSRP: a PROBE_TX_COMMAND to each STREAM_OUTPUT declares its Talker Advertise (Milan v1.2 4.3.3.1, "
                "5.3.7.4)", len(got) == 5, f"{sorted(want[s] for s in got)}")
        for sid, n in sorted(want.items(), key=lambda x: x[1]):
            v = got.get(sid)
            g.check(f"MSRP Talker {n}: destination MAAP base + {n}, VID 2", v is not None and v["da"] == base + n
                    and v["vid"] == 2, str(v and (hex(v["da"]), v["vid"])))
            g.check(f"MSRP Talker {n}: TSpec MaxFrameSize {TSPECS[n]}, MaxIntervalFrames 1, priority 3 rank 1 "
                    "(Milan v1.2 Table 4.4)", v is not None and (v["max_frame"], v["interval"], v["prio_rank"])
                    == (TSPECS[n], 1, PRIORITY_AND_RANK), str(v and (v["max_frame"], v["interval"], hex(v["prio_rank"]))))
        info = wait_info(ctl, 0, lambda x: x[0] & DEST_MAC_VALID != 0)
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0 probed: STREAM_DEST_MAC_VALID, MAAP base + 0, not REGISTERING",
                info is not None and info[0] & DEST_MAC_VALID != 0 and info[1] == base and info[2] & REGISTERING == 0,
                str(info and (hex(info[0]), hex(info[1]), hex(info[2]))))
        dp = peer.milan_dp(a.dp, shm)
        g.check("datapath: every probed source declared, none licensed without a Listener Ready",
                all("declared:1 " in dp.get(f"source{n}", "") + " " and "licensed:0" in dp.get(f"source{n}", "")
                    for n in range(5)), str([dp.get(f"source{n}") for n in range(5)]))
        g.check("datapath: the idle slope of the five declared talkers, Milan v1.2 4.3.3.2 (4 x 16576 "
                "+ 5632 kb/s)", dp.get("idle_slope_bps") == str(4 * 16576000 + 5632000),
                str(dp.get("idle_slope_bps")))
        dom = mrp.wait(MSRP, lambda v: v["attr"] == DOMAIN and declared(v), 3.0, t0)
        g.check("MSRP: the SR class A Domain declared (class 6, priority 3, VID 2; 802.1Q-2018 35.2.2.8.7)",
                dom is not None and (dom["class_id"], dom["priority"], dom["vid"]) == (6, 3, 2), str(dom))

        # a Listener Ready for STREAM_OUTPUT 0 licenses it, and it alone; each change of the Listener it registers is
        # notified to a registered controller
        r, _ = ctl.command(aecp.REGISTER_UNSOL, b"\0" * 4)
        g.check("REGISTER_UNSOLICITED_NOTIFICATION: SUCCESS", r is not None and r["status"] == aecp.SUCCESS,
                str(r and r["status"]))
        domain = msrp_message(DOMAIN, 4, vector(struct.pack(">BBH", 6, 3, 2), [JOIN_IN]))
        ready = msrp_message(LISTENER, 8, vector(struct.pack(">Q", mac << 16), [JOIN_IN], [READY]))
        t1 = time.monotonic()
        licensed = ""
        for _ in range(60):
            mrp.send(MSRP, msrpdu(domain, ready))
            time.sleep(0.05)
            dp = peer.milan_dp(a.dp, shm)
            licensed = "".join("1" if "licensed:1" in dp.get(f"source{n}", "") else "0" for n in range(5))
            if licensed != "00000":
                break
        g.check("a Listener Ready for STREAM_OUTPUT 0 licenses source 0 alone", licensed == "10000",
                f"{licensed} after {time.monotonic() - t1:.2f} s")
        info = wait_info(ctl, 0, lambda x: x[2] & REGISTERING != 0)
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0 with a Listener Ready: REGISTERING, not REGISTERING_FAILED "
                "(Milan v1.2 Table 5.8)", info is not None and info[2] & REGISTERING != 0
                and info[0] & REGISTERING_FAILED == 0, str(info and (hex(info[0]), hex(info[2]))))
        n = unsolicited_output(ctl, 0, lambda f, x: x & REGISTERING != 0 and f & REGISTERING_FAILED == 0, t1)
        g.check("the Listener Ready registered: an unsolicited GET_STREAM_INFO STREAM_OUTPUT 0, REGISTERING (Milan "
                "v1.2 5.4.5.2, Table 5.22)", n is not None)
        fl = tx_state_flags(wire, eid, 0, 0x7180)
        g.check("GET_TX_STATE of source 0 with a Listener Ready: SUCCESS, REGISTERING_FAILED clear (Milan v1.2 "
                "Table 5.47)", fl is not None and fl & ACMP_REGISTERING_FAILED == 0, str(fl))
        check_output_map_while_streaming(g, ctl, media)
        failed = msrp_message(LISTENER, 8, vector(struct.pack(">Q", mac << 16), [JOIN_IN], [1]))
        info = None
        t_failed = time.monotonic()
        end = time.monotonic() + 3.0
        while time.monotonic() < end and not (info is not None and info[0] & REGISTERING_FAILED):
            mrp.send(MSRP, msrpdu(domain, failed))
            time.sleep(0.1)
            info = stream_info(ctl, 0)
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0 with a Listener Asking Failed: REGISTERING and REGISTERING_FAILED "
                "(802.1Q-2018 35.2.2.7.2)", info is not None and info[2] & REGISTERING != 0
                and info[0] & REGISTERING_FAILED != 0, str(info and (hex(info[0]), hex(info[2]))))
        ready_notices = [t for t, _ in ctl.wire.all(lambda f: output_notice(f, 0) is not None, t1) if t < t_failed]
        g.check("while the Listener Ready stood: at most 3 unsolicited GET_STREAM_INFO STREAM_OUTPUT 0, one a change, "
                "not one a pass", 1 <= len(ready_notices) <= 3, str(len(ready_notices)))
        n = unsolicited_output(ctl, 0, lambda f, x: x & REGISTERING != 0 and f & REGISTERING_FAILED != 0, t_failed)
        g.check("the Listener turned Asking Failed: an unsolicited GET_STREAM_INFO STREAM_OUTPUT 0, REGISTERING_FAILED "
                "(Milan v1.2 5.4.5.2, Table 5.22)", n is not None)
        fl = tx_state_flags(wire, eid, 0, 0x7181)
        g.check("GET_TX_STATE of source 0 with a Listener Asking Failed: SUCCESS, REGISTERING_FAILED, as its "
                "GET_STREAM_INFO (Milan v1.2 5.5.4.3, Table 5.47)", fl is not None and fl & ACMP_REGISTERING_FAILED != 0,
                str(fl))
        leave =msrp_message(LISTENER, 8, vector(struct.pack(">Q", mac << 16), [LV], [READY]))
        t_leave = time.monotonic()
        for _ in range(60):
            mrp.send(MSRP, msrpdu(domain, leave))
            time.sleep(0.05)
            dp = peer.milan_dp(a.dp, shm)
            if "licensed:0" in dp.get("source0", ""):
                break
        g.check("the Listener's Leave withdraws source 0's licence", "licensed:0" in dp.get("source0", ""),
                str(dp.get("source0")))
        info = wait_info(ctl, 0, lambda x: x[2] & REGISTERING == 0 and x[0] & REGISTERING_FAILED == 0)
        g.check("GET_STREAM_INFO STREAM_OUTPUT 0 after the Leave: neither REGISTERING nor REGISTERING_FAILED",
                info is not None and info[2] & REGISTERING == 0 and info[0] & REGISTERING_FAILED == 0,
                str(info and (hex(info[0]), hex(info[2]))))
        n = unsolicited_output(ctl, 0, lambda f, x: x & REGISTERING == 0 and f & REGISTERING_FAILED == 0, t_leave)
        g.check("the Listener left: an unsolicited GET_STREAM_INFO STREAM_OUTPUT 0, neither REGISTERING nor "
                "REGISTERING_FAILED (Milan v1.2 5.4.5.2, Table 5.22)", n is not None)
        fl = tx_state_flags(wire, eid, 0, 0x7182)
        g.check("GET_TX_STATE of source 0 after the Leave: SUCCESS, REGISTERING_FAILED clear (Milan v1.2 Table 5.47)",
                fl is not None and fl & ACMP_REGISTERING_FAILED == 0, str(fl))
        ctl.command(aecp.DEREGISTER_UNSOL, b"")

        # STREAM_INPUT 0 bound to the peer's stream: its Listener and its VLAN
        stream = peer.PEER_STREAM
        talker = msrp_message(TALKER_ADVERTISE, 25, vector(
            talker_value(TALKER_ADVERTISE, stream, peer.PEER_STREAM_DMAC, PEER_LATENCY_NS), [JOIN_IN]))
        mrp.send(MSRP, msrpdu(domain, talker))
        t2 = time.monotonic()
        seq = 0x7100
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.BIND_RX_CMD, controller=peer.CONTROLLER,
                                                talker=peer.TALKER_PEER, listener=eid, tuid=0, luid=0, seq=seq))
        probe = wire.wait(lambda f: peer.is_sub(peer.SUB_ACMP, peer.PROBE_TX_CMD)(f)
                          and peer.parse_acmp(f[14:])["luid"] == 0, 2.0, t2)
        if g.check("ACMP: BIND_RX on STREAM_INPUT 0 probes the peer's talker", probe is not None):
            q = peer.parse_acmp(probe[1][14:])
            wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_RSP, stream_id=stream, controller=q["controller"],
                                                    talker=peer.TALKER_PEER, listener=eid, tuid=q["tuid"],
                                                    luid=q["luid"], dmac=peer.PEER_STREAM_DMAC, seq=q["seq"], vlan=2))
        lst = None
        end = time.monotonic() + 4.0
        while time.monotonic() < end and lst is None:
            mrp.send(MSRP, msrpdu(domain, talker))
            lst = mrp.wait(MSRP, lambda v: v["attr"] == LISTENER and v["stream_id"] == stream and declared(v)
                           and v["decl"] == READY, 0.3, t2)
        g.check("MSRP: a Listener Ready declared for the bound STREAM_INPUT's stream (Milan v1.2 4.3.3.2)",
                lst is not None, str(lst))
        vid = mrp.wait(MVRP, lambda v: v["vid"] == 2 and declared(v), 3.0, t2)
        g.check("MVRP: VID 2 joined for the bound STREAM_INPUT (802.1Q-2018 11.2)", vid is not None, str(vid))
        dp = peer.milan_dp(a.dp, shm)
        g.check("datapath: sink 0 listening to the peer's stream", f"stream_id:{stream:016x}" in dp.get("sink0", "")
                and "listening:1" in dp.get("sink0", ""), str(dp.get("sink0")))
        check_input_words(g, ctl, mrp, domain, stream)

        t3 = time.monotonic()
        wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.UNBIND_RX_CMD, controller=peer.CONTROLLER,
                                                talker=peer.TALKER_PEER, listener=eid, tuid=0, luid=0, seq=seq + 1))
        gone = mrp.wait(MSRP, lambda v: v["attr"] == LISTENER and v["stream_id"] == stream and v["event"] == LV,
                        4.0, t3)
        g.check("MSRP: the unbound STREAM_INPUT's Listener leaves", gone is not None, str(gone))

        # the bridge's SR class A Domain on another VID: adopted, the Talkers declared on it, the streams with it,
        # and the change notified to a registered controller
        r, _ = ctl.command(aecp.REGISTER_UNSOL, b"\0" * 4)
        g.check("REGISTER_UNSOLICITED_NOTIFICATION before the Domain moves: SUCCESS",
                r is not None and r["status"] == aecp.SUCCESS, str(r and r["status"]))
        t4 = time.monotonic()
        other = msrp_message(DOMAIN, 4, vector(struct.pack(">BBH", 6, 3, 5), [JOIN_IN]))
        for n in range(5):
            wire.send(peer.ADP_ACMP_MC, peer.acmpdu(peer.PROBE_TX_CMD, controller=peer.CONTROLLER, talker=eid,
                                                    listener=peer.LISTENER_PEER, tuid=n, luid=0, seq=0x7300 + n))
        adopted = None
        end = time.monotonic() + 5.0
        while time.monotonic() < end and adopted is None:
            mrp.send(MSRP, msrpdu(other))
            adopted = mrp.wait(MSRP, lambda v: v["attr"] == DOMAIN and declared(v) and v["vid"] == 5, 0.3, t4)
        g.check("MSRP: the bridge's Domain on VID 5 adopted and declared (802.1Q-2018 35.2.4.3)", adopted is not None,
                str(adopted))
        moved = mrp.wait(MSRP, lambda v: v["attr"] == TALKER_ADVERTISE and declared(v) and v["vid"] == 5
                         and v["stream_id"] == mac << 16, 3.0, t4)
        g.check("MSRP: Talker 0 declared on the adopted VID 5", moved is not None, str(moved))
        dp = {}
        for _ in range(30):
            dp = peer.milan_dp(a.dp, shm)
            if dp.get("sr_adopted") == "1" and "vlan:5 " in dp.get("source0", ""):
                break
            time.sleep(0.1)
        av = avb_info(ctl)
        g.check("GET_AVB_INFO after the adoption: the SR class A mapping on the adopted VID 5", av is not None
                and av[1][1:] == (3, 5) and av[2] == 1, str(av))
        n = ctl.wire.wait(lambda f: (avb_notice(f) or (0,))[1:] == (3, 5), 3.0, t4)
        g.check("the adoption notified: an unsolicited GET_AVB_INFO with the SR class A mapping (3, 5) (Milan v1.2 "
                "Table 5.22)", n is not None, "none in 3 s" if n is None else "sent")
        t5 = time.monotonic()
        ptp.link_delay_ns = 350
        n = ctl.wire.wait(lambda f: (avb_notice(f) or (0,))[0] == 350, 3.0, t5)
        g.check("a new propagation delay notified: an unsolicited GET_AVB_INFO with 350 ns (Milan v1.2 Table 5.22)",
                n is not None, "none in 3 s" if n is None else "sent")
        # flexptpd publishes a negative measured link delay signed (Milan v1.2 4.2.6.2.7; owner ruling 2026-11-24,
        # FPGA-gPTP #109): the propagation_delay a controller reads is 0, and AS_CAPABLE stays. Each case follows
        # a positive delay, so the 0 read and notified is the case's own.
        for delay in (-80, -1, 0):
            ptp.link_delay_ns = 120
            before = wait_avb_delay(ctl, 120)
            t6 = time.monotonic()
            ptp.link_delay_ns = delay
            got = wait_avb_delay(ctl, 0)
            n = ctl.wire.wait(lambda f: (avb_notice(f) or (1,))[0] == 0, 3.0, t6)
            g.check(f"a measured link delay of {delay} ns: GET_AVB_INFO propagation_delay 0, AS_CAPABLE kept, "
                    "notified as 0", before is not None and before[0] == 120 and got is not None and got[0] == 0
                    and bool(got[1] & 0x01) and n is not None,
                    f"before {before}, (propagation_delay, flags) {got}, notice {'sent' if n else 'none in 3 s'}")
        ptp.link_delay_ns = 200
        ctl.command(aecp.DEREGISTER_UNSOL, b"")
        g.check("datapath: the adopted Domain (VID 5) and every source's stream on it, for the talker's frames and "
                "ACMP's answers", dp.get("sr_adopted") == "1" and dp.get("sr_vid") == "5"
                and all("vlan:5 " in dp.get(f"source{n}", "") for n in range(5)),
                f"{dp.get('sr_adopted')} {dp.get('sr_vid')} {[dp.get(f'source{n}') for n in range(5)]}")
        proc.terminate()
        wait_exit(proc, 5)
        check_talker_failed(g, a, wire, mrp, gptp_name, eid, mac)
    finally:
        if proc.poll() is None:
            proc.kill()
        mrp.stop = True
        ctl.stop = True
        wire.stop = True
        ptp.close()
        media.close()
        log.close()
        try:
            os.unlink("/dev/shm" + shm)
        except OSError:
            pass
    print(open(os.path.join(a.tmp, "ctrld-srp.log")).read()[-3000:] if g.failed else "", end="")
    print(f"srp: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
