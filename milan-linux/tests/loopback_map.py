#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""The stream-port loopback on one bridge that receives its own streams (run-netns-loopback-map.sh).

"Loopback In 01" and "Loopback In 02" are the last two clusters of every STREAM_PORT_INPUT, "Loopback Out 01"
and "Loopback Out 02" the last two of every STREAM_PORT_OUTPUT (docs/avb-loopback.md). A stream input channel
mapped onto Loopback In k comes out of Loopback Out k, on every talker stream channel it is mapped onto, bit for
bit and a fixed number of frames later. Nothing mapped, or the stream that feeds it not locked: silence.

The simulated host plays the counting ramp on NET channels (sample c of frame k is k * NET + c) and records the
bridge's own four streams, received back. So a recorded channel names what it carries: a sample's low bits the
host channel, the rest the host frame. A channel the host sends straight is recorded one fixed number of frames
after it was played; the same channel through the loopback, DELAY frames more: the loopback's 96 frames and the
talker's presentation time offset once more.

drive    the controller. It reads the ports' clusters and maps, maps Loopback Out 01 and 02 onto channels 6
         and 7 of every STREAM_OUTPUT, each from that stream's own port, and then feeds the loopback from every
         STREAM_PORT_INPUT in turn, 01 and 02 from two different ports, from the port's own stream in even rounds
         and from the next port's stream in odd ones. With 01 and 02 fed, a mapping from
         another port onto either is refused (BAD_ARGUMENTS) and changes nothing. Then 02 is moved to another
         channel of the same stream: silence between the two. Last, the stream that feeds 01 is cut off the
         wire and let back. It writes what each recorded channel must hold, in order, to PLAN.
grade    the recording against PLAN: every recorded channel is the listed sources in the listed order, each
         one run of the host's frames at the one offset, with silence between them and nothing else; a
         straight channel at one offset from start to end.
persist  maps the loopback on every port and saves every port's map to FILE; restored: after milan-ctrld
         started again on the same journal, the maps are FILE's, and the loopback still takes one source.
race     TRIALS times: Loopback In 01 fed, then its mapping removed and Loopback Out 01 mapped onto STREAM_OUTPUT 0
         channel 6 at once, as a fast controller sends them. After the SUCCESS of the last, the stream's channel 6
         is silence: no frame of the removed source, whichever of the talker and the listener takes the maps first.

usage: loopback_map.py drive MILAN-DP DP MEDIA PLAN HOLD-SECONDS IN-CLUSTERS OUT-CLUSTERS
       loopback_map.py grade WAV PLAN DELAY
       loopback_map.py persist FILE | restored FILE
       loopback_map.py race TRIALS
       loopback_map.py --selftest   (a clean synthetic recording passes; a frame early, a stale frame, a
                                     missing silence and a wrong delay each fail)
Exit 0 = pass, 1 = fail, 2 = usage.
"""

import json
import os
import struct
import subprocess
import sys
import time
from array import array

NET = 32                # the host's channels, 8 to a stream
PORTS = 4
LOOP_CH = (6, 7)        # the stream channels Loopback Out 01 and 02 are mapped onto, on every stream
SWAP_CH = 3             # the channel of the same stream that takes Loopback In 02 over in the last round
NAMES_IN = ["Loopback In 01", "Loopback In 02"]
NAMES_OUT = ["Loopback Out 01", "Loopback Out 02"]
DUT = bytes.fromhex("020000000001")

fail = 0


def check(ok, what, detail=""):
    global fail
    print(f"[{'PASS' if ok else 'FAIL'}] {what}" + (f": {detail}" if detail != "" else ""))
    fail |= not ok
    return ok


# ---- the controller -------------------------------------------------------------------------------------

def controller():
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import aecp
    peer = aecp.peer
    wire = peer.Wire("veth1", DUT)
    wire.control_only()
    return aecp, aecp.Controller(wire, DUT, peer.mac_int(DUT[:3] + b"\xff\xfe" + DUT[3:]), (peer.CONTROLLER,))


def port_clusters(aecp, ctl, dtype, p):
    """A stream port's cluster count and its clusters' names."""
    r = ctl.read(dtype, p)
    port = r["payload"][4:] if r is not None and r["status"] == aecp.SUCCESS else b""
    n, base = (aecp.u16(port, 12), aecp.u16(port, 14)) if len(port) >= 16 else (0, 0)
    names = []
    for k in range(n):
        r = ctl.read(aecp.D_AUDIO_CLUSTER, base + k)
        names.append(aecp.cstr(r["payload"][8:72]) if r is not None and r["status"] == aecp.SUCCESS else None)
    return n, names


def audio_map(aecp, ctl, dtype, p):
    """Every mapping of a port, over all the pages GET_AUDIO_MAP serves (IEEE 1722.1-2021 7.4.44); None when
    one fails."""
    rows, index, pages = [], 0, 1
    while index < pages:
        r, _ = ctl.command(aecp.GET_AUDIO_MAP, struct.pack(">HHHH", dtype, p, index, 0))
        if r is None or r["status"] != aecp.SUCCESS:
            return None
        payload = r["payload"]
        pages = aecp.u16(payload, 6)
        rows += [struct.unpack_from(">HHHH", payload, 12 + 8 * k) for k in range(aecp.u16(payload, 8))]
        index += 1
    return rows


def all_maps(aecp, ctl):
    return {f"{name}{p}": sorted(audio_map(aecp, ctl, dtype, p) or [])
            for name, dtype in (("in", aecp.D_STREAM_PORT_INPUT), ("out", aecp.D_STREAM_PORT_OUTPUT))
            for p in range(PORTS)}


def source(r, k):
    """Round r: the STREAM_PORT_INPUT and the stream channel that feed Loopback In k. Every port feeds 01 once
    and 02 once, the two never from one port, never from a channel the loopback comes back on."""
    return (r, r) if k == 0 else ((r + 1) % PORTS, 5 - r)


def stream(r, p):
    """Round r: the STREAM_INPUT whose channel STREAM_PORT_INPUT p maps onto Loopback In. Even rounds the port's
    own, odd rounds the next port's: a port's map names any STREAM_INPUT (docs/avb-loopback.md)."""
    return p if r % 2 == 0 else (p + 1) % PORTS


def drive(dp_tool, dp, media, plan_path, hold, want_in, want_out):
    aecp, ctl = controller()
    pin, pout = aecp.D_STREAM_PORT_INPUT, aecp.D_STREAM_PORT_OUTPUT
    add, remove, ok, bad = aecp.ADD_AUDIO_MAPPINGS, aecp.REMOVE_AUDIO_MAPPINGS, aecp.SUCCESS, aecp.BAD_ARGUMENTS

    def block(key):
        text = subprocess.run([dp_tool, dp, media], capture_output=True, text=True).stdout
        return next((line.split("=", 1)[1] for line in text.splitlines() if line.startswith(key + "=")), None)

    # 1 the model: the loopback's clusters on every port, named, not mapped
    lin, lout = [], []
    for p in range(PORTS):
        n, names = port_clusters(aecp, ctl, pin, p)
        check(n == want_in[p] and names[-2:] == NAMES_IN,
              f"1 STREAM_PORT_INPUT {p}: {want_in[p]} clusters, the last two 'Loopback In 01' and 'Loopback In 02'",
              f"{n}: {names[8:]}")
        lin.append(n - 2)
        n, names = port_clusters(aecp, ctl, pout, p)
        check(n == want_out[p] and names[-2:] == NAMES_OUT,
              f"1 STREAM_PORT_OUTPUT {p}: {want_out[p]} clusters, the last two 'Loopback Out 01' and "
              f"'Loopback Out 02'", f"{n}: {names[8:]}")
        lout.append(n - 2)
    maps = all_maps(aecp, ctl)
    identity = all(maps[f"{d}{p}"] == [(p, c, c, 0) for c in range(8)] for d in ("in", "out") for p in range(PORTS))
    check(identity, "1 at the first start every port's map is its stream's 8 channels: no loopback cluster mapped",
          "" if identity else str(maps))
    counts = [block(f"input_clusters{p}") for p in range(PORTS)] + [block(f"output_clusters{p}") for p in range(PORTS)]
    check(counts == [str(n) for n in want_in + want_out], "1 the datapath block has each port's cluster count",
          " ".join(str(c) for c in counts))
    time.sleep(max(hold / 2, 1.0))

    # 2 Loopback Out 01 and 02 onto channels 6 and 7 of every stream, from the stream's own port
    for q in range(PORTS):
        s1 = aecp.map_edit(ctl, remove, pout, q, [(q, c, c, 0) for c in LOOP_CH])
        rows = [(q, c, lout[q] + k, 0) for k, c in enumerate(LOOP_CH)]
        s2 = aecp.map_edit(ctl, add, pout, q, rows)
        got = audio_map(aecp, ctl, pout, q) or []
        check(s1 == ok and s2 == ok and set(rows) <= set(got) and len(got) == 8,
              f"2 STREAM_PORT_OUTPUT {q}: Loopback Out 01 and 02 mapped onto STREAM_OUTPUT {q} channels 6 and 7, "
              f"read back", f"{s1} {s2} {got}")
    time.sleep(1.5)

    # 3 Loopback In 01 and 02 from every STREAM_PORT_INPUT in turn
    states = {(q, k): [("own", 8 * q + LOOP_CH[k], 0.3), ("zero", None, 1.0)] for q in range(PORTS) for k in (0, 1)}
    for r in range(PORTS):
        rows = []
        for k in (0, 1):
            p, c = source(r, k)
            row = (stream(r, p), c, lin[p] + k, 0)
            s = aecp.map_edit(ctl, add, pin, p, [row])
            got = audio_map(aecp, ctl, pin, p) or []
            check(s == ok and row in got,
                  f"3.{r} STREAM_PORT_INPUT {p}: STREAM_INPUT {stream(r, p)} channel {c} mapped onto Loopback In "
                  f"0{k + 1}",
                  f"{s} {got[8:]}")
            rows.append((p, row))
            for q in range(PORTS):
                states[(q, k)].append(("src", 8 * stream(r, p) + c, hold - 0.5))
        # one source at a time: another port's mapping onto a fed Loopback In is refused, and changes nothing
        for k in (0, 1):
            p, _ = source(r, k)
            other = (p + 2) % PORTS
            before = audio_map(aecp, ctl, pin, other)
            s = aecp.map_edit(ctl, add, pin, other, [(other, 4, lin[other] + k, 0)])
            check(s == bad and audio_map(aecp, ctl, pin, other) == before,
                  f"3.{r} STREAM_PORT_INPUT {other}: a mapping onto Loopback In 0{k + 1}, which STREAM_PORT_INPUT {p} "
                  f"feeds: BAD_ARGUMENTS, its map as it was", str(s))
        if r == 0:
            # with a row that would be taken, a command's other rows are not added either
            before = audio_map(aecp, ctl, pin, 3)
            free = (3, 5, 5, 0)     # a channel this test does not grade
            s = aecp.map_edit(ctl, remove, pin, 3, [free])
            s2 = aecp.map_edit(ctl, add, pin, 3, [free, (3, 4, lin[3], 0)])
            got = audio_map(aecp, ctl, pin, 3)
            s3 = aecp.map_edit(ctl, add, pin, 3, [free])
            check(s == ok and s2 == bad and got == [row for row in before if row != free] and s3 == ok and
                  audio_map(aecp, ctl, pin, 3) is not None and sorted(audio_map(aecp, ctl, pin, 3)) == sorted(before),
                  "3.0 STREAM_PORT_INPUT 3: a command with a free row and a row onto the fed Loopback In 01: "
                  "BAD_ARGUMENTS, neither added", f"{s} {s2} {s3} {got}")
        time.sleep(hold)
        if r == PORTS - 1:
            # another channel of the same stream onto Loopback In 02 in place of the one mapped, one command after
            # the other: what the line held of the first is void at once, so silence comes between the two and no
            # frame of the first after the second began, as for a source on another stream
            p, c = source(r, 1)
            x = stream(r, p)
            s1 = aecp.map_edit(ctl, remove, pin, p, [(x, c, lin[p] + 1, 0)])
            s2 = aecp.map_edit(ctl, add, pin, p, [(x, SWAP_CH, lin[p] + 1, 0)])
            got = audio_map(aecp, ctl, pin, p) or []
            check(s1 == ok and s2 == ok and (x, SWAP_CH, lin[p] + 1, 0) in got and (x, c, lin[p] + 1, 0) not in got,
                  f"3.{r} STREAM_PORT_INPUT {p}: Loopback In 02 moved from STREAM_INPUT {x} channel {c} to its "
                  f"channel {SWAP_CH}", f"{s1} {s2} {got[8:]}")
            for q in range(PORTS):
                states[(q, 1)] += [("zero", None, 0.0), ("src", 8 * x + SWAP_CH, hold - 0.5)]
            time.sleep(hold)
            break
        for p, row in rows:
            s = aecp.map_edit(ctl, remove, pin, p, [row])
            check(s == ok and row not in (audio_map(aecp, ctl, pin, p) or [row]),
                  f"3.{r} STREAM_PORT_INPUT {p}: the mapping removed", str(s))
        for key in states:
            states[key].append(("zero", None, 0.2))
        time.sleep(0.5)

    # 4 the stream that feeds Loopback In 01 goes: silence on Loopback Out 01, and the same delay when it is back
    cut = stream(PORTS - 1, source(PORTS - 1, 0)[0])
    kept = stream(PORTS - 1, source(PORTS - 1, 1)[0])
    mac = (block(f"source{cut}") or "").split("dest_mac:")[-1].split()[0]
    mac = ":".join(mac[i:i + 2] for i in range(0, 12, 2))
    locked = "listener_locked" if cut == 0 else f"listener{cut}_locked"
    tc = ["tc", "filter", "add", "dev", "veth1", "parent", "ffff:", "protocol", "802.1Q", "prio", "1", "flower",
          "dst_mac", mac, "action", "drop"]
    rc = subprocess.run(tc, capture_output=True, text=True)
    end = time.monotonic() + 5
    while time.monotonic() < end and block(locked) != "0":
        time.sleep(0.1)
    check(rc.returncode == 0 and block(locked) == "0",
          f"4 STREAM_OUTPUT {cut} ({mac}) dropped on the wire: STREAM_INPUT {cut} no longer locked", rc.stderr.strip())
    time.sleep(1.5)
    rc = subprocess.run(["tc", "filter", "del", "dev", "veth1", "parent", "ffff:", "prio", "1"], capture_output=True,
                        text=True)
    end = time.monotonic() + 15
    while time.monotonic() < end and block(locked) != "1":
        time.sleep(0.1)
    check(rc.returncode == 0 and block(locked) == "1", f"4 let through again: STREAM_INPUT {cut} locked",
          rc.stderr.strip())
    for (q, k), run in states.items():
        if k == 0 or q == cut:
            run += [("zero", None, 1.0), run[-1]]
    time.sleep(hold)

    # 5 nothing mapped onto Loopback In: silence
    for k in (0, 1):
        p, c = source(PORTS - 1, k)
        c = SWAP_CH if k == 1 else c
        s = aecp.map_edit(ctl, remove, pin, p, [(stream(PORTS - 1, p), c, lin[p] + k, 0)])
        check(s == ok, f"5 STREAM_PORT_INPUT {p}: the mapping onto Loopback In 0{k + 1} removed", str(s))
    for key in states:
        states[key].append(("zero", None, 1.0))
    time.sleep(1.5)

    plan = {"loop": [{"rec": 8 * q + LOOP_CH[k], "what": f"STREAM_OUTPUT {q} channel {LOOP_CH[k]} (Loopback Out 0{k + 1})",
                      "states": run} for (q, k), run in sorted(states.items())],
            "straight": [8 * q + 1 for q in range(PORTS) if q != cut],
            "cut": 8 * cut + 1, "kept": kept}
    with open(plan_path, "w") as f:
        json.dump(plan, f)
    return fail


def persist(path):
    aecp, ctl = controller()
    pin, pout = aecp.D_STREAM_PORT_INPUT, aecp.D_STREAM_PORT_OUTPUT
    lin = [port_clusters(aecp, ctl, pin, p)[0] - 2 for p in range(PORTS)]
    lout = [port_clusters(aecp, ctl, pout, p)[0] - 2 for p in range(PORTS)]
    done = [aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, pin, 2, [(2, 1, lin[2], 0)]),
            aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, pin, 1, [(1, 0, lin[1] + 1, 0)])]
    maps = all_maps(aecp, ctl)
    looped = (all((q, c, lout[q] + k, 0) in maps[f"out{q}"] for q in range(PORTS) for k, c in enumerate(LOOP_CH))
              and (2, 1, lin[2], 0) in maps["in2"] and (1, 0, lin[1] + 1, 0) in maps["in1"])
    check(done == [aecp.SUCCESS] * 2 and looped,
          "6 Loopback In 01 fed from STREAM_PORT_INPUT 2 and 02 from STREAM_PORT_INPUT 1, Loopback Out on every "
          "STREAM_PORT_OUTPUT", str(done))
    with open(path, "w") as f:
        json.dump(maps, f)
    time.sleep(1.5)         # the journal's write
    return fail


def restored(path):
    aecp, ctl = controller()
    pin = aecp.D_STREAM_PORT_INPUT
    with open(path) as f:
        saved = {key: [tuple(row) for row in rows] for key, rows in json.load(f).items()}
    maps = all_maps(aecp, ctl)
    check(maps == saved, "6 after milan-ctrld starts again on its journal: every port's map as it was, the "
                         "loopback's mappings included", "" if maps == saved else f"{maps} for {saved}")
    lin = [port_clusters(aecp, ctl, pin, p)[0] - 2 for p in range(PORTS)]
    s = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, pin, 0, [(0, 3, lin[0], 0)])
    check(s == aecp.BAD_ARGUMENTS, "6 and Loopback In 01 still takes one source: STREAM_PORT_INPUT 0's mapping "
                                   "BAD_ARGUMENTS", str(s))
    s = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, pin, 2, [(2, 1, lin[2], 0)])
    s2 = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, pin, 0, [(0, 3, lin[0], 0)])
    check(s == aecp.SUCCESS and s2 == aecp.SUCCESS,
          "6 STREAM_PORT_INPUT 2's removed, STREAM_PORT_INPUT 0's is taken", f"{s} {s2}")
    return fail


def race(trials):
    import socket
    aecp, ctl = controller()
    aecp.peer.Wire.poll = 0.0001    # each command right after the last one's response
    pin, pout = aecp.D_STREAM_PORT_INPUT, aecp.D_STREAM_PORT_OUTPUT
    add, remove, ok = aecp.ADD_AUDIO_MAPPINGS, aecp.REMOVE_AUDIO_MAPPINGS, aecp.SUCCESS
    lin = port_clusters(aecp, ctl, pin, 0)[0] - 2
    lout = port_clusters(aecp, ctl, pout, 0)[0] - 2
    feed = (0, 1, lin, 0)           # STREAM_INPUT 0 channel 1 (host channel 1) onto Loopback In 01
    out = (0, LOOP_CH[0], lout, 0)  # Loopback Out 01 onto STREAM_OUTPUT 0 channel 6
    sid = DUT + b"\x00\x00"         # STREAM_OUTPUT 0
    # what the bridge sends: its AECP responses and its stream PDUs, in the order they leave
    cap = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    cap.bind(("veth0", 0))
    cap.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
    cap.setblocking(False)

    def scan():
        seen = []
        while True:
            try:
                frame, addr = cap.recvfrom(2048)
            except BlockingIOError:
                return seen
            if addr[2] != socket.PACKET_OUTGOING:
                continue
            pos = 18 if frame[12:14] == b"\x81\x00" else 14
            x = frame[pos:]
            if frame[pos - 2:pos] != b"\x22\xf0" or len(x) < 24:
                continue
            if x[0] == 0xFB and x[1] & 0x0F == 1:
                seen.append(("response", struct.unpack_from(">H", x, 22)[0] & 0x7FFF, x[2] >> 3))
            elif x[0] == 0x02 and x[4:12] == sid and len(x) >= 24 + 6 * 32:
                seen.append(("pdu", [struct.unpack_from(">I", x, 24 + 32 * j + 4 * LOOP_CH[0])[0] for j in range(6)]))

    def after_add(seen):
        """Channel 6's samples in the PDUs sent after the ADD_AUDIO_MAPPINGS response; None without one."""
        at = next((i for i, e in enumerate(seen) if e[0] == "response" and e[1] == add), None)
        return None if at is None else [v for e in seen[at + 1:] if e[0] == "pdu" for v in e[1]]

    s = aecp.map_edit(ctl, remove, pout, 0, [(0, LOOP_CH[0], LOOP_CH[0], 0)])
    check(s == ok, "7 STREAM_OUTPUT 0 channel 6 freed for Loopback Out 01", str(s))
    leaked, quiet, results = [], 0, []
    for i in range(trials):
        s1 = aecp.map_edit(ctl, add, pin, 0, [feed])
        time.sleep(0.041 + 0.001 * (i % 10))    # the listener writes the line; the talker reads none of it
        scan()
        s2 = aecp.map_edit(ctl, remove, pin, 0, [feed])
        s3 = aecp.map_edit(ctl, add, pout, 0, [out])
        time.sleep(0.018)
        samples = after_add(scan())
        s4 = aecp.map_edit(ctl, remove, pout, 0, [out])
        results.append((s1, s2, s3, s4))
        if samples is None or not samples:
            continue
        quiet += 1
        bad = [v for v in samples if v != 0]
        if bad:
            leaked.append((i, len(bad), bad[0] % NET))
            quiet -= 1
    check(all(r == (ok, ok, ok, ok) for r in results), f"7 {trials} times: Loopback In 01 fed, removed, Loopback Out 01 "
          "mapped: every command SUCCESS", "" if all(r == (ok,) * 4 for r in results) else str(results))
    check(not leaked and quiet == trials,
          f"7 after Loopback In 01's mapping removed, Loopback Out 01 mapped at once: STREAM_OUTPUT 0 channel 6 "
          f"silent after the SUCCESS, {trials} of {trials} times",
          f"{quiet} silent, {len(leaked)} with samples (trial, samples, host channel): {leaked[:5]}")
    # the same capture sees the loopback when it is fed: the check above can fail
    s1 = aecp.map_edit(ctl, add, pout, 0, [out])
    s2 = aecp.map_edit(ctl, add, pin, 0, [feed])
    scan()
    time.sleep(0.3)
    seen = scan()
    fed = [v for e in seen if e[0] == "pdu" for v in e[1] if v != 0]
    check(s1 == ok and s2 == ok and fed and all(v % NET == 1 for v in fed),
          "7 Loopback In 01 fed with Loopback Out 01 mapped: channel 6 carries host channel 1, in the same capture",
          f"{s1} {s2}: {len(fed)} samples, host channels {sorted({v % NET for v in fed})}")
    aecp.map_edit(ctl, remove, pin, 0, [feed])
    aecp.map_edit(ctl, remove, pout, 0, [out])
    aecp.map_edit(ctl, add, pout, 0, [(0, LOOP_CH[0], LOOP_CH[0], 0)])
    return fail


# ---- the recording --------------------------------------------------------------------------------------

def read_wav(path):
    d = open(path, "rb").read()
    ch, rate, bits = struct.unpack_from("<HIxxxxxxH", d, 22)
    if bits != 32:
        sys.exit(f"loopback_map: {path}: {bits}-bit samples, not 32")
    a = array("I")
    a.frombytes(d[44:44 + (len(d) - 44) // (4 * ch) * 4 * ch])
    if sys.byteorder != "little":
        a.byteswap()
    return ch, rate, a


def extent(a, m, step):
    """The first index past m where a stops counting up by step from a[m] (0: stays 0)."""
    n, v, size, j = len(a), a[m], 64, m
    while j < n:
        chunk = a[j:j + size]
        first = v + step * (j - m)
        want = array("I", range(first, first + step * len(chunk), step)) if step else array("I", bytes(4 * len(chunk)))
        if chunk != want:
            return next(j + i for i in range(len(chunk)) if chunk[i] != want[i])
        j += len(chunk)
        size = min(size * 2, 65536)
    return n


def runs(a):
    """A recorded channel as runs: (None, first, end) of silence, ((host channel, offset), first, end) of the
    host's frames, the offset the recorded frame less the host's."""
    out, m = [], 0
    while m < len(a):
        v = a[m]
        if v == 0:
            end = extent(a, m, 0)
            out.append((None, m, end))
        else:
            end = extent(a, m, NET)
            out.append(((v % NET, m - v // NET), m, end))
        m = end
    return out


def show(rate, got):
    return " ".join(f"{'silence' if key is None else f'ch{key[0] + 1}@{key[1]}'}x{(end - first) / rate:.3f}s"
                    for key, first, end in got[:12]) + (" ..." if len(got) > 12 else "")


def grade(ch, rate, s, plan, delay, quiet=False):
    results = []
    if ch != NET:
        results.append((False, f"the recording has {NET} channels (no loopback channel on USB)", f"{ch}"))
    else:
        straight = {c: runs(s[c::ch]) for c in plan["straight"] + [plan["cut"]]}
        # the straight channels: one offset, from before the first map change to the end
        first = straight[plan["straight"][0]][-1]
        d0 = first[0][1] if first[0] is not None else None
        begin = 0
        for c in plan["straight"]:
            key, start, end = straight[c][-1]
            results.append((key == (c, d0), f"recorded channel {c + 1}, sent straight: the host's channel {c + 1} bit for "
                                             f"bit at one offset to the end", show(rate, straight[c][-3:])))
            begin = max(begin, start)
        # the cut stream's straight channel: the same offset before and after
        tail = straight[plan["cut"]][-3:]
        c = plan["cut"]
        results.append((len(tail) == 3 and tail[0][0] == (c, d0) and tail[1][0] is None and tail[2][0] == (c, d0)
                        and tail[1][2] - tail[1][1] >= rate and tail[0][1] <= begin + rate,
                        f"recorded channel {c + 1}, of the stream cut and let back: the straight offset before and "
                        f"after", show(rate, tail)))
        for entry in plan["loop"]:
            c, want = entry["rec"], entry["states"]
            got = runs(s[c::ch])
            # what came before the last run of the channel's own samples is the start, not this test's
            own = max((i for i, (key, _, _) in enumerate(got) if key == (c, d0)), default=None)
            got = got[own:] if own is not None else got
            ok = own is not None and len(got) == len(want)
            detail = ""
            for (kind, src, least), (key, start, end) in zip(want, got):
                expect = None if kind == "zero" else (c, d0) if kind == "own" else (src, d0 + delay)
                if key != expect or end - start < least * rate:
                    ok = False
                    detail = (f"wanted {'silence' if expect is None else f'ch{expect[0] + 1}@{expect[1]}'} for "
                              f"{least} s at least; ")
                    break
            if ok and got[0][1] > begin + rate:
                ok, detail = False, "its own samples begin after the straight channels'; "
            results.append((ok, f"{entry['what']}: {sum(1 for w in want if w[0] == 'src')} runs of the mapped source, "
                                f"each the host's frames {delay} after a straight channel's, silence between and "
                                f"after them, nothing else", detail + show(rate, got)))
    bad = 0
    for ok, what, detail in results:
        if not quiet:
            print(f"[{'PASS' if ok else 'FAIL'}] {what}: {detail}")
        bad |= not ok
    return bad


def synthetic(fault=None):
    """A recording as the bridge makes one, at 1000 frames a second, 2 streams' worth of plan: channel 6 goes
    own, silence, source 3, silence, source 9, silence. Faults: 'early' one frame of a source a frame early,
    'stale' a frame of the first source after the second began, 'no-silence' the silence at the end missing,
    'delay' the second source one frame off."""
    rate, n, d0, delay = 1000, 12000, 137, 250
    marks = [2000, 4000, 6000, 7000, 9000]            # own | zero | src 3 | zero | src 9 | zero
    s = array("I", bytes(4 * n * NET))
    for m in range(n):
        k = m - d0
        for c in range(NET):
            s[m * NET + c] = (k * NET + c) if k > 0 else 0
        k = m - d0 - delay
        v = 0
        if m < marks[0]:
            continue
        if marks[1] <= m < marks[2]:
            v = k * NET + 3
        elif marks[3] <= m < marks[4] or (fault == "no-silence" and m >= marks[4]):
            v = (k - (fault == "delay")) * NET + 9
        s[m * NET + 6] = v
    if fault == "early":
        s[5000 * NET + 6] += NET
    if fault == "stale":
        s[8000 * NET + 6] = (5000 - d0 - delay) * NET + 3
    plan = {"loop": [{"rec": 6, "what": "channel 7", "states": [("own", 6, 0.3), ("zero", None, 1.0), ("src", 3, 1.5),
                                                               ("zero", None, 0.2), ("src", 9, 1.5),
                                                               ("zero", None, 1.0)]}],
            "straight": [1, 9], "cut": 17}
    # the cut stream's channel: silent for 1.5 s
    for m in range(9500, 11000):
        s[m * NET + 17] = 0
    return (NET, rate, s, plan, delay)


def selftest():
    clean = grade(*synthetic(), quiet=True)
    print(f"[{'PASS' if clean == 0 else 'FAIL'}] selftest: a clean recording passes")
    bad = clean
    for fault in ("early", "stale", "no-silence", "delay"):
        caught = grade(*synthetic(fault), quiet=True)
        print(f"[{'PASS' if caught else 'FAIL'}] selftest: a recording with the fault '{fault}' fails")
        bad |= not caught
    return 1 if bad else 0


def main():
    a = sys.argv[1:]
    if a == ["--selftest"]:
        return selftest()
    if len(a) == 8 and a[0] == "drive":
        return drive(a[1], a[2], a[3], a[4], float(a[5]), [int(n) for n in a[6].split(",")],
                     [int(n) for n in a[7].split(",")])
    if len(a) == 4 and a[0] == "grade":
        ch, rate, s = read_wav(a[1])
        with open(a[2]) as f:
            return grade(ch, rate, s, json.load(f), int(a[3]))
    if len(a) == 2 and a[0] == "persist":
        return persist(a[1])
    if len(a) == 2 and a[0] == "restored":
        return restored(a[1])
    if len(a) == 2 and a[0] == "race":
        return race(int(a[1]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
