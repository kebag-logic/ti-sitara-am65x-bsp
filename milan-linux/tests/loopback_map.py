#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""Grade "Loopback 01" and "Loopback 02" mapped onto a talker stream (run-netns-loopback-map.sh).

The simulated host plays the counting ramp on NET channels (sample c of frame k is k * NET + c) and records
NET + 2: the bridge's own four streams come back on channels 0 .. NET - 1 (the self-loop), the USB loopback on
NET and NET + 1. A controller mapped the two loopback clusters onto the stream channels recorded at MAPPED and
MAPPED + 1, in place of the host's channels there. Then the host stopped playing for a while and started again.

The loopback clusters carry what the loopback returns to the host: the host's channels 0 and 1, DELAY frames
after the talker took them (the loopback's constant latency, the PTO in frames). So in the recording:

  the mapped channels   the host's channels 0 and 1 bit for bit, one fixed offset from the frame played;
                        DELAY frames later than a channel the host sends straight (REF), and PTO frames later
                        than the loopback's own channels, which they reach through the network: the same frames;
  at the stop           the frames the loopback had taken still go out, ending on the last frame it returned
                        to the host, then silence: no stale frame, from the stop to the restart and after it;
  after the restart     the same relations again, on fresh frames.

Each relation holds over the last SECONDS before the stop and the last SECONDS of the recording. And frame by
frame, from SECONDS before the stop to the end, through the stop and the restart: each mapped channel is the
loopback's own channel PTO frames earlier, silence included, so no frame comes early, late or twice.

usage: loopback_map.py WAV NET MAPPED REF DELAY PTO SECONDS
       loopback_map.py --selftest   (a clean synthetic recording passes, one replaying fresh frames early fails)
Exit 0 = pass, 1 = fail, 2 = usage.
"""

import argparse
import struct
import sys
from array import array

LOOP = 2


def read_wav(path):
    d = open(path, "rb").read()
    ch, rate, bits = struct.unpack_from("<HIxxxxxxH", d, 22)
    if bits != 32:
        sys.exit(f"loopback_map: {path}: {bits}-bit samples, not 32")
    a = array("i")
    a.frombytes(d[44:44 + (len(d) - 44) // (4 * ch) * 4 * ch])
    if sys.byteorder != "little":
        a.byteswap()
    return ch, rate, a


class Recording:
    def __init__(self, path, net, made=None):
        self.ch, self.rate, self.s = made if made is not None else read_wav(path)
        self.net = net
        self.frames = len(self.s) // self.ch

    def raw(self, m, c):
        return self.s[m * self.ch + c] & 0xFFFFFFFF

    def frame_of(self, m, c, host, width=1):
        """The host frame k whose channels host .. host + width - 1 recorded channels c .. c + width - 1 carry at
        recorded frame m, None if they are not such a frame (silence included)."""
        v = self.raw(m, c)
        k, r = divmod((v - host) & 0xFFFFFFFF, self.net)
        if v == 0 or r != 0:
            return None
        for j in range(1, width):
            if self.raw(m, c + j) != (v + j) & 0xFFFFFFFF:
                return None
        return k

    def offsets(self, first, last, c, host, width=1):
        """The offsets m - k over recorded frames first .. last - 1, and how many frames were not the host's."""
        found, bad = set(), 0
        for m in range(first, last):
            k = self.frame_of(m, c, host, width)
            if k is None:
                bad += 1
            else:
                found.add(m - k)
        return found, bad


def relations(rec, first, last, a, label, results):
    """The mapped, straight and loopback channels over first .. last - 1: each the host's at one offset, the
    mapped DELAY frames after the straight one and PTO frames after the loopback's."""
    got = {}
    for name, c, host, width in (("mapped", a.mapped, 0, LOOP), ("straight", a.ref, a.ref, 1),
                                 ("loopback", a.net, 0, LOOP)):
        found, bad = rec.offsets(first, last, c, host, width)
        ok = bad == 0 and len(found) == 1
        results.append((ok, f"{label}: {name} channels {c + 1}..{c + width}: the host's channels "
                            f"{host + 1}..{host + width} bit for bit at one offset",
                        f"{bad} frames not the host's, offsets {sorted(found)[:4]}"))
        got[name] = found.pop() if ok else None
    if None in got.values():
        return got
    lag = got["mapped"] - got["straight"]
    results.append((lag == a.delay, f"{label}: the mapped channels {a.delay} frames after the straight one (the "
                                    f"loopback's latency)", f"{lag} frames"))
    lag = got["mapped"] - got["loopback"]
    results.append((lag == a.pto, f"{label}: the mapped channels {a.pto} frames (the PTO) after the loopback's own: "
                                  f"the frames it returns to the host", f"{lag} frames"))
    return got


def main():
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    ap = argparse.ArgumentParser()
    ap.add_argument("wav")
    for name in ("net", "mapped", "ref", "delay", "pto", "seconds"):
        ap.add_argument(name, type=int)
    a = ap.parse_args()
    return grade(Recording(a.wav, a.net), a)


def grade(rec, a, quiet_print=False):
    results = []
    if rec.ch != a.net + LOOP:
        print(f"[FAIL] the recording has {rec.ch} channels, not {a.net} + {LOOP}")
        return 1
    window = a.seconds * rec.rate
    # the stop: the loopback's channels silent for half a second at least, past the first quarter (the start)
    quiet = rec.rate // 2
    stop = None
    m = rec.frames // 4
    while m < rec.frames - quiet and stop is None:
        if rec.raw(m, a.net) == 0 and all(rec.raw(m + j, a.net) == 0 for j in range(quiet)):
            stop = m
        m += 1
    restart = next((m for m in range(stop, rec.frames) if rec.raw(m, a.net) != 0), None) if stop else None
    if stop is None or restart is None or stop < window or rec.frames - restart < window + rec.rate:
        print(f"[FAIL] no stop and restart with {a.seconds} s on each side: {rec.frames} frames, stop {stop}, "
              f"restart {restart}")
        return 1
    print(f"   the loopback's channels silent from recorded frame {stop} to {restart} "
          f"({(restart - stop) / rec.rate:.2f} s)")

    before = relations(rec, stop - window, stop, a, f"the last {a.seconds} s before the stop", results)
    relations(rec, rec.frames - window, rec.frames, a, f"the last {a.seconds} s after the restart", results)

    # the stop on the mapped channels: the frames in flight, up to the loopback's last, then silence, never a
    # frame from before the stop again
    last = rec.frame_of(stop - 1, a.net, 0, LOOP)
    tail = silent = stale = 0
    tail_end = None
    state = "tail"
    for m in range(stop, rec.frames):
        zero = rec.raw(m, a.mapped) == 0 and rec.raw(m, a.mapped + 1) == 0
        k = rec.frame_of(m, a.mapped, 0, LOOP)
        if state == "tail":
            if k is not None and before.get("mapped") is not None and m - k == before["mapped"] and k <= last:
                tail += 1
                tail_end = k
                continue
            state = "silent"
        if state == "silent":
            if zero:
                silent += 1
                continue
            state = "fresh"
        if not zero and (k is None or k <= last):
            stale += 1
    results.append((tail == a.pto and tail_end == last,
                    f"at the stop: the mapped channels carry the {a.pto} frames in flight, up to the last the "
                    f"loopback returned to the host", f"{tail} frames, the last host frame {tail_end}, the "
                    f"loopback's last {last}"))
    results.append((silent >= restart - stop - a.pto, "then silence until the restart",
                    f"{silent} silent frames for {restart - stop} silent on the loopback's channels"))
    results.append((stale == 0, "no stale frame on the mapped channels after the stop, nor anything not the host's",
                    f"{stale} frames"))
    # frame by frame through the stop and the restart: the mapped channels are the loopback's PTO frames earlier
    wrong, first_wrong = 0, None
    for m in range(max(stop - window, a.pto), rec.frames):
        for c in range(LOOP):
            if rec.raw(m, a.mapped + c) != rec.raw(m - a.pto, a.net + c):
                wrong += 1
                first_wrong = m if first_wrong is None else first_wrong
    results.append((wrong == 0, f"every frame from {a.seconds} s before the stop to the end: each mapped channel is "
                                f"the loopback's own {a.pto} frames earlier, silence included",
                    f"{wrong} samples differ, the first at recorded frame {first_wrong}"))
    fail = 0
    for ok, what, detail in results:
        if not quiet_print:
            print(f"[{'PASS' if ok else 'FAIL'}] {what}: {detail}")
        fail |= not ok
    return fail


def synthetic(replay_early):
    """A recording as run-netns-loopback-map.sh makes one, at 1000 frames a second: the host stops sending from
    frame 3000 to 4500; the loopback returns its channels 0, 1 L frames after it sends them, the mapped channels
    carry them PTO frames later. replay_early: the restart's first 6 fresh frames also come out PTO frames early."""
    net, rate, n, L, pto, t1, t2 = 4, 1000, 9000, 50, 200, 3000, 4500
    mapped, ref = 2, 0
    ch = net + LOOP

    def host(t):  # the host frame sent at time t, None while it pauses
        if t < 0 or t1 <= t < t2:
            return None
        return 1000 + (t if t < t1 else t - (t2 - t1))

    s = array("i", bytes(4 * n * ch))
    for m in range(n):
        for c in range(net):
            k = host(m - L)
            s[m * ch + c] = 0 if k is None else k * net + c
        for c in range(LOOP):
            k = host(m - L)
            s[m * ch + net + c] = 0 if k is None else k * net + c
            k = host(m - L - pto)
            s[m * ch + mapped + c] = 0 if k is None else k * net + c
    if replay_early:
        for m in range(t2 + L + pto, t2 + L + pto + 6):
            for c in range(LOOP):
                s[(m - pto) * ch + mapped + c] = s[m * ch + mapped + c]
    a = argparse.Namespace(net=net, mapped=mapped, ref=ref, delay=pto, pto=pto, seconds=2)
    return Recording(None, net, (ch, rate, s)), a


def selftest():
    clean = grade(*synthetic(False), quiet_print=True)
    early = grade(*synthetic(True), quiet_print=True)
    print(f"[{'PASS' if clean == 0 else 'FAIL'}] selftest: a clean recording passes")
    print(f"[{'PASS' if early else 'FAIL'}] selftest: fresh frames replayed one PTO early fail")
    return 0 if clean == 0 and early else 1


if __name__ == "__main__":
    sys.exit(main())
