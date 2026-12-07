#!/usr/bin/env python3
# Usage: run through run-netns-maps.sh; python3 maps.py --help lists direct inputs.
# Requires two isolated bridge instances and the prepared ramp recording.
# Output: mapping/timing assertions and a nonzero failure exit.
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""maps.py - dynamic maps and presentation time offsets on a running 4x4 + CRF media path.

run-netns-maps.sh starts two bridges on a veth pair: A (veth0) sends the
32-channel counting ramp of its simulated USB host as four AAF streams, and B
(veth1), each STREAM_INPUT k bound to A's STREAM_OUTPUT k, records them. This
controller then changes the maps of both while every stream runs (Milan v1.2
5.3.9.1, 5.3.10.1; IEEE 1722.1-2021 7.4.45, 7.4.46):

  A, STREAM_PORT_OUTPUT  output 0's channels 0 and 1 swapped; output 3's
                         channel 0 from port 0's cluster 7, a mapping across
                         ports; output 2's channel 3 unmapped
  B, STREAM_PORT_INPUT   port 2's cluster 0 from input 0's channel 0, which
                         input 0 also plays to its own cluster 0

and grades what B records (ramplib.py: every sample carries the index of the
USB channel it came from, and its frame's counter):

  live      A's talkers did not start over and B's inputs counted no
            sequence error or interruption across the edits
  glitch    every channel no edit touched is bit-exact from half a second
            before the edits to the end: one counter more each frame, never
            silent
  routes    the last seconds: each recorded channel carries the USB channel
            the composed maps name, in step with the others, and a channel no
            mapping feeds is silent

Then the presentation time offset (Milan v1.2 5.3.7.6, 5.4.2.9): a
SET_STREAM_INFO of 40 ms on A's STREAM_OUTPUT 1, against the 50 ms the others
use, puts its PDUs' timestamps exactly 10 ms before output 0's of the same
slot on the wire, and GET_STREAM_INFO reports the 40 ms the talker uses.

usage (inside the namespace): maps.py --a-mac MAC --b-mac MAC --milan-dp BIN --dp-a NAME --media-a NAME
         --dp-b NAME --media-b NAME --wav FILE --mediad-b PID --ramp-dir DIR
"""

from __future__ import annotations

import argparse
import functools
import importlib.util
import os
import signal
import struct
import sys
import time
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import aecp  # noqa: E402
import peer  # noqa: E402

USB_CHANNELS = 32
RUNS = (8, 8, 8, 8)                     # the AAF streams' channels, each way
OFFSETS = (0, 8, 16, 24)                # each stream's first USB channel
DEFAULT_PTO_NS = 50000000               # run-netns-maps.sh's -o for A
SET_PTO_NS = 40000000
AAF_SUBTYPE = 0x02
SILENT = None                           # an expected source: no USB channel feeds it
RATE = 48000


# ---- the edits ------------------------------------------------------------------------

def output_edits(ctl) -> list:
    """A's STREAM_PORT_OUTPUT edits, in order: the statuses of each command."""
    out = aecp.D_STREAM_PORT_OUTPUT
    return [aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, 0, [(0, 0, 0, 0), (0, 1, 1, 0)]),
            aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, 0, [(0, 0, 1, 0), (0, 1, 0, 0)]),
            aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, 3, [(3, 0, 0, 0)]),
            aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, 0, [(3, 0, 7, 0)]),
            aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, 2, [(2, 3, 3, 0)])]


def input_edits(ctl) -> list:
    """B's STREAM_PORT_INPUT edits, in order."""
    port = aecp.D_STREAM_PORT_INPUT
    return [aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, port, 2, [(2, 0, 0, 0)]),
            aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, port, 2, [(0, 0, 0, 0)])]


def talker_sources() -> dict:
    """A's maps after its edits: (stream, channel) -> the USB channel it carries."""
    src = {(s, j): OFFSETS[s] + j for s in range(4) for j in range(RUNS[s])}
    src[(0, 0)], src[(0, 1)] = 1, 0
    src[(3, 0)] = OFFSETS[0] + 7
    src[(2, 3)] = SILENT
    return src


def recorded_sources() -> list:
    """What each of B's 32 recorded channels carries after both sides' edits: B's capture channel OFFSETS[s] + j
    plays B's input s channel j, bound to A's output s, except where B's input maps say otherwise."""
    a = talker_sources()
    played = {OFFSETS[s] + j: (s, j) for s in range(4) for j in range(RUNS[s])}
    played[OFFSETS[2] + 0] = (0, 0)
    return [a[played[k]] for k in range(USB_CHANNELS)]


# the recorded channels no edit changes the source of
UNTOUCHED = [k for k in range(USB_CHANNELS) if recorded_sources()[k] == k]


# ---- the media plane's state ----------------------------------------------------------

def key(prefix: str, k: int, field: str) -> str:
    """milan-dp's key: stream 0's is <prefix>_<field>, stream k's <prefix><k>_<field>."""
    return f"{prefix}_{field}" if k == 0 else f"{prefix}{k}_{field}"


def counts(v: dict, prefix: str, field: str) -> list:
    """`field` of the four AAF streams of a milan-dp view."""
    return [v.get(key(prefix, k, field)) for k in range(4)]


# ---- the recording ----------------------------------------------------------------------

def load_wav(path: str) -> array:
    """The samples of a 32-channel, 32-bit WAV file, interleaved."""
    data = Path(path).read_bytes()
    channels, bits = struct.unpack_from("<H", data, 22)[0], struct.unpack_from("<H", data, 34)[0]
    if (channels, bits) != (USB_CHANNELS, 32):
        raise ValueError(f"{path}: {channels} channels of {bits} bits, not {USB_CHANNELS} of 32")
    samples = array("I", data[44:44 + (len(data) - 44) // 4 * 4])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def continuous(ch: array, start: int, step: int) -> tuple[bool, str]:
    """Whether a channel counts up by one frame from `start` to its end, never silent."""
    for n in range(start, len(ch) - 1):
        if ch[n] == 0 or (ch[n + 1] - ch[n]) & 0xFFFFFFFF != step:
            return False, f"frame {n - start}: {ch[n]:#x} then {ch[n + 1]:#x}"
    return True, f"{len(ch) - start} frames"


def tail_matches(samples: array, ramp, ref_k: int, frames: int) -> tuple[bool, str]:
    """The last `frames` frames: channel k carries recorded_sources()[k]'s ramp in step with channel ref_k, or 0."""
    want = recorded_sources()
    total = len(samples) // USB_CHANNELS
    ref = samples[ref_k::USB_CHANNELS]
    for k in range(USB_CHANNELS):
        ch = samples[k::USB_CHANNELS]
        for n in range(total - frames, total):
            expect = 0 if want[k] is SILENT else (ref[n] - (ref_k << ramp.shift) + (want[k] << ramp.shift)) & 0xFFFFFFFF
            if ch[n] != expect:
                return False, f"channel {k + 1} frame {n}: {ch[n]:#x}, want {expect:#x} (source {want[k]})"
    return True, f"{frames} frames of {USB_CHANNELS} channels"


# ---- the presentation time offset on the wire ---------------------------------------------

def aaf_timestamps(ifname: str, talker_mac: bytes, seconds: float) -> list:
    """(stream_id, avtp_timestamp) of every AAF PDU talker_mac sends, in order, for `seconds`: the two fields are
    adjacent, at octets 4 and 12 (IEEE 1722-2016 7.2)."""
    return [struct.unpack_from(">QI", pdu, 4) for pdu in peer.avtpdus(ifname, talker_mac, seconds)
            if pdu[0] == AAF_SUBTYPE]


def offset_gap(pdus: list, first: int, second: int) -> int | None:
    """The most frequent timestamp difference from a PDU of stream `first` to the next of stream `second` sent right
    after it, in ns (the talker sends a slot's PDUs together, output 0 first), or None without such a pair."""
    gaps = {}
    for (s0, t0), (s1, t1) in zip(pdus, pdus[1:]):
        if s0 == first and s1 == second:
            gap = (t1 - t0 + (1 << 31)) % (1 << 32) - (1 << 31)
            gaps[gap] = gaps.get(gap, 0) + 1
    return max(gaps, key=gaps.get) if gaps else None


# ---- the test ---------------------------------------------------------------------------

def mac_bytes(text: str) -> bytes:
    return bytes.fromhex(text.replace(":", ""))


def controller(ifname: str, mac: bytes):
    """A controller of the bridge at `mac` and its wire, on `ifname`: the other end of the pair, since a bridge's
    daemons never see their own frames. The bridge's entity ID is its MAC with FF-FE in the middle."""
    wire = peer.Wire(ifname, mac)
    wire.control_only()
    entity_id = peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:])
    return wire, aecp.Controller(wire, mac, entity_id, (peer.CONTROLLER,))


def load_ramp(ramp_dir: str):
    """The validation kit's ramp (ramplib.py) of the 32 USB channels."""
    spec = importlib.util.spec_from_file_location("ramplib", Path(ramp_dir) / "ramplib.py")
    ramplib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ramplib)
    return ramplib.Ramp(USB_CHANNELS)


def grade_edits(g, ctl_a, ctl_b, view_a, view_b) -> float:
    """The edits on both bridges with every stream running, and that the streams ran on through them. Returns the
    CLOCK_MONOTONIC time from which the recording is graded, half a second before the edits."""
    before_a, before_b = view_a(), view_b()
    g.check("A's talker and B's listener route by the maps (talker_maps_supported, maps_supported)",
            (before_a.get("talker_maps_supported"), before_b.get("maps_supported")) == ("1", "1"),
            f"{before_a.get('talker_maps_supported')} {before_b.get('maps_supported')}")
    time.sleep(1.0)
    mark = time.monotonic() - 0.5
    out_st, in_st = output_edits(ctl_a), input_edits(ctl_b)
    g.check("A's STREAM_PORT_OUTPUT edits while every stream runs: each SUCCESS", out_st == [aecp.SUCCESS] * 5,
            str(out_st))
    g.check("B's STREAM_PORT_INPUT edits while every stream runs: each SUCCESS", in_st == [aecp.SUCCESS] * 2,
            str(in_st))
    time.sleep(0.5)
    after_a, after_b = view_a(), view_b()
    g.check("A's talker sends by the new maps: talker_map_seq is the datapath's map_seq",
            after_a.get("talker_map_seq") == after_a.get("map_seq"),
            f"{after_a.get('talker_map_seq')} {after_a.get('map_seq')}")
    starts_before, starts_after = counts(before_a, "talker", "starts"), counts(after_a, "talker", "starts")
    g.check("A's talkers ran on through the edits: no STREAM_START or STREAM_STOP",
            None not in starts_after and starts_after == starts_before
            and counts(after_a, "talker", "stops") == counts(before_a, "talker", "stops"),
            f"{starts_before} -> {starts_after}")
    for field in ("seq_mismatch", "stream_interrupted", "jumps"):
        g.check(f"B's inputs counted no {field} across the edits",
                counts(after_b, "listener", field) == counts(before_b, "listener", field),
                f"{counts(before_b, 'listener', field)} -> {counts(after_b, 'listener', field)}")
    return mark


def grade_recording(g, ramp, wav: str, mediad_b: int, mark: float) -> None:
    """B's recording, from `mark` on, once B's milan-mediad has stopped and closed it: the untouched channels
    bit-exact through the edits, and the last second as the composed maps say."""
    time.sleep(3.0)
    os.kill(mediad_b, signal.SIGTERM)
    window = int((time.monotonic() - mark) * RATE)
    time.sleep(0.5)
    samples = load_wav(wav)
    start = len(samples) // USB_CHANNELS - window
    for k in UNTOUCHED:
        ok, detail = continuous(samples[k::USB_CHANNELS], start, USB_CHANNELS << ramp.shift)
        g.check(f"recorded channel {k + 1}, no edit's: bit-exact through the edits", ok, detail)
    ok, detail = tail_matches(samples, ramp, UNTOUCHED[0], RATE)
    g.check("the last second: every recorded channel carries the source the composed maps name, in step, and "
            "the unmapped one is silent", ok, detail)


def grade_pto(g, ctl_a, a_mac: bytes, view_a) -> None:
    """A's STREAM_OUTPUT 1 set to SET_PTO_NS while the others keep DEFAULT_PTO_NS: on the wire, in GET_STREAM_INFO
    and in A's media block."""
    r = aecp.set_presentation_offset(ctl_a, 1, SET_PTO_NS)
    g.check("SET_STREAM_INFO A's STREAM_OUTPUT 1 to a 40 ms presentation time offset: SUCCESS",
            r is not None and r["status"] == aecp.SUCCESS)
    time.sleep(0.5)
    pdus = aaf_timestamps("veth1", a_mac, 0.3)
    gap = offset_gap(pdus, peer.mac_int(a_mac) << 16 | 0, peer.mac_int(a_mac) << 16 | 1)
    g.check("on the wire: STREAM_OUTPUT 1's timestamps 10 ms before STREAM_OUTPUT 0's of the same slot "
            "(Milan v1.2 5.3.7.6)", gap == SET_PTO_NS - DEFAULT_PTO_NS, f"{gap} ns over {len(pdus)} PDUs")
    r, _ = ctl_a.command(aecp.GET_STREAM_INFO, struct.pack(">HH", aecp.D_STREAM_OUTPUT, 1))
    g.check("GET_STREAM_INFO A's STREAM_OUTPUT 1: the 40 ms the talker uses (Milan v1.2 5.4.2.10.2)",
            r is not None and r["status"] == aecp.SUCCESS and aecp.u32(r["payload"], 24) == SET_PTO_NS,
            str(r and aecp.u32(r["payload"], 24)))
    v = view_a()
    in_use = (v.get(key("talker", 1, "pto_ns")), v.get(key("talker", 0, "pto_ns")))
    g.check("A's media block: talker 1 at 40 ms, talker 0 at 50 ms", in_use == (str(SET_PTO_NS), str(DEFAULT_PTO_NS)),
            str(in_use))


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--a-mac", "--b-mac", "--milan-dp", "--dp-a", "--media-a", "--dp-b", "--media-b", "--wav",
              "--mediad-b", "--ramp-dir"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    g = peer.Grader()
    a_mac, b_mac = mac_bytes(a.a_mac), mac_bytes(a.b_mac)
    wire_a, ctl_a = controller("veth1", a_mac)
    wire_b, ctl_b = controller("veth0", b_mac)
    view_a = functools.partial(peer.milan_dp, a.milan_dp, a.dp_a, a.media_a)
    view_b = functools.partial(peer.milan_dp, a.milan_dp, a.dp_b, a.media_b)
    try:
        mark = grade_edits(g, ctl_a, ctl_b, view_a, view_b)
        grade_recording(g, load_ramp(a.ramp_dir), a.wav, int(a.mediad_b), mark)
        grade_pto(g, ctl_a, a_mac, view_a)
    finally:
        for x in (ctl_a, ctl_b, wire_a, wire_b):
            x.stop = True
    print(f"maps: {'FAIL (%d failed)' % g.failed if g.failed else 'PASS'}")
    return 1 if g.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
