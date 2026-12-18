#!/usr/bin/env python3
# Usage: usb-ramp.py run --device DEVICE --seconds SECONDS --out RESULT.json
# Requires the selected audio device and backend; see --help for backend options.
# Plays and records a counting ramp; writes JSON and optional raw audio.
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

"""usb-ramp.py - play a counting ramp to the board's USB audio gadget, record it back, and check every frame.

The same check on Linux and on Windows, for a soak of the board's USB audio path (USB-SOAK.md):

    usb-ramp.py list                                  the audio devices this host sees (sounddevice backend)
    usb-ramp.py run --seconds 3600 --out soak.json    play and record for an hour, then the summary
        --backend sounddevice   (default on Windows; WASAPI exclusive mode there, no mixer, no conversion)
        --backend alsa          (Linux: aplay and arecord on the card's hw device, no PortAudio needed)
        --device NAME           a part of the device's name (sounddevice), or the ALSA card's id (alsa)
        --channels 32 --rate 48000
        --capture-channels N    the recording's channels when the gadget records more than it plays (its default:
                                34 capture, the 32 played plus 2 loop channels); the first --channels are checked

The ramp: frame n carries, on channel c, the 32-bit value (n mod W) * C + c, W = 2^32 / C (ramplib.py's, shift 0).
A path that is bit-exact returns every frame unchanged, in order, once. The check skips the leading silence (the
loop's latency), then holds every recorded frame to the next counter on every channel:
    a discontinuity: a frame whose counter is not the next one (frames lost or repeated);
    off the ramp: a frame with a sample that is not its channel's (a changed sample: gain, dither, a conversion);
    silence inside: zero frames between ramp frames (a gap the board or the host filled with silence).
Each defect is kept with its wall-clock time, so it can be laid against the events of the soak. The host's own
xruns (aplay and arecord's underrun/overrun, PortAudio's status flags) are counted apart: one there is the host's,
not the board's.

Exit 0 when the ramp came back bit-exact with no host xrun, and no more than --max-short seconds of it (default 10 ms)
missing from the check: the whole ramp, not most of it. 1 otherwise; 2 on a setup error.
Needs numpy; the sounddevice backend also needs sounddevice (pip install numpy sounddevice).
"""

import argparse
import json
import queue
import subprocess
import sys
import threading
import time

import numpy as np

CHUNK_S = 0.1


class Checker:
    """The ramp check, fed chunks of recorded frames (uint32, frames x channels) with their arrival times."""

    def __init__(self, channels, rate):
        self.C, self.rate = channels, rate
        self.wrap = (1 << 32) // channels
        self.chan = np.arange(channels, dtype=np.uint64)
        self.frames = 0
        self.started = None
        self.start_time = None
        self.expect = None
        self.checked = 0
        self.counts = {"discontinuities": 0, "frames_off_ramp": 0, "silent_inside": 0}
        self.defects = []        # [wall time, recorded frame, kind, detail]
        self.pending_silence = 0
        self.pending_at = None

    def _defect(self, t, at, kind, detail):
        # discontinuities: detail is the step; off the ramp: the mask of the channels off; silence: its frames
        self.counts[kind] += detail if kind == "silent_inside" else 1
        if len(self.defects) < 10000:
            self.defects.append([round(t, 3), at, kind, detail])

    def feed(self, x, t):
        x = x.astype(np.uint64)
        n = x.shape[0]
        base = self.frames
        self.frames += n
        silent = ~x.any(axis=1)
        k = x // self.C
        ok = ((x % self.C) == self.chan).all(axis=1) & (k == k[:, :1]).all(axis=1) & ~silent
        k0 = k[:, 0].astype(np.int64)
        i = 0
        if self.started is None:
            idx = np.flatnonzero(ok)
            if idx.size == 0:
                return
            i = int(idx[0])
            self.started, self.start_time = base + i, t
            self.expect = int(k0[i])
        m = n - i
        exp = (self.expect + np.arange(m, dtype=np.int64)) % self.wrap
        good = ok[i:] & (k0[i:] == exp)
        if good.all():
            if self.pending_silence:
                self._defect(self.pending_at[0], self.pending_at[1], "silent_inside", self.pending_silence)
                self.pending_silence = 0
            self.checked += m
            self.expect = int((self.expect + m) % self.wrap)
            return
        for j in range(m):
            at = base + i + j
            if silent[i + j]:
                if not self.pending_silence:
                    self.pending_at = (t, at)
                self.pending_silence += 1
                continue
            if self.pending_silence:
                self._defect(self.pending_at[0], self.pending_at[1], "silent_inside", self.pending_silence)
                self.pending_silence = 0
            if not ok[i + j]:
                # the channels off their expected sample, as a mask: they name the stream that lost the frame
                want = self.expect * self.C + self.chan
                self._defect(t, at, "frames_off_ramp", int(sum(1 << int(c) for c in np.flatnonzero(x[i + j] != want))))
                self.expect = (self.expect + 1) % self.wrap
                continue
            got = int(k0[i + j])
            if got != self.expect:
                # frames lost (positive) or repeated (negative), modulo the ramp's wrap
                step = (got - self.expect + self.wrap // 2) % self.wrap - self.wrap // 2
                self._defect(t, at, "discontinuities", step)
            self.expect = (got + 1) % self.wrap
            self.checked += 1

    def summary(self):
        return {"channels": self.C, "rate": self.rate, "frames_recorded": self.frames,
                "ramp_start_frame": self.started, "checked_frames": self.checked,
                "checked_seconds": round(self.checked / self.rate, 3), **self.counts,
                "trailing_silent_frames": self.pending_silence,
                "bit_exact": self.started is not None and not any(self.counts.values()),
                "defects": self.defects}


def ramp_chunks(seconds, C, rate, chunk):
    wrap = (1 << 32) // C
    chan = np.arange(C, dtype=np.uint64)
    total, n = int(seconds * rate), 0
    while n < total:
        k = min(chunk, total - n)
        yield ((np.arange(n, n + k, dtype=np.uint64) % wrap)[:, None] * C + chan).astype("<u4")
        n += k


def run_alsa(a, chk, report):
    """aplay and arecord on the card's hw device: what the Linux host's own tools give, with no mixer in between."""
    dev = f"hw:CARD={a.device},DEV=0" if a.device else "hw:0,0"
    fmt = ["-f", "S32_LE", "-c", str(a.channels), "-r", str(a.rate), "-t", "raw", "-D", dev]
    rfmt = ["-f", "S32_LE", "-c", str(a.capture_channels), "-r", str(a.rate), "-t", "raw", "-D", dev]
    rec = subprocess.Popen(["arecord", "-q", *rfmt], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    xruns = {"host_underruns": 0, "host_overruns": 0}

    def count(stream, key):
        for line in stream:
            if b"underrun" in line.lower() or b"overrun" in line.lower():
                xruns[key] += 1

    threading.Thread(target=count, args=(rec.stderr, "host_overruns"), daemon=True).start()
    started = threading.Event()
    player = {}

    def feeder():
        # the recording is read from its first moment (a pipe left unread fills in milliseconds and arecord
        # overruns); the ramp starts 1 s later, so the check sees silence first
        time.sleep(1.0)
        play = player["p"] = subprocess.Popen(["aplay", "-q", *fmt], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=lambda: count(play.stderr, "host_underruns"), daemon=True).start()
        started.set()
        try:
            for c in ramp_chunks(a.seconds, a.channels, a.rate, int(a.rate * CHUNK_S)):
                play.stdin.write(c.tobytes())
            play.stdin.close()
        except BrokenPipeError:
            pass

    threading.Thread(target=feeder, daemon=True).start()
    width = 4 * a.capture_channels
    step = width * int(a.rate * CHUNK_S)
    end = time.time() + 1.0 + a.seconds + a.tail
    rest = b""
    while time.time() < end:
        b = rec.stdout.read(step)
        if not b:
            break
        b = rest + b
        n = len(b) // width
        rest = b[n * width:]
        x = np.frombuffer(b[: n * width], dtype="<u4").reshape(n, a.capture_channels)
        chk.feed(x[:, : a.channels], time.time())
        report()
    # the counts while the recording was read: arecord may overrun between the last read and its end
    seen = dict(xruns)
    started.wait(timeout=5)
    if "p" in player:
        player["p"].wait(timeout=30)
    # arecord blocks writing to a pipe nobody reads, and finishes that write before it heeds SIGTERM: close the
    # pipe first, so the write fails and it ends
    rec.stdout.close()
    rec.terminate()
    try:
        rec.wait(timeout=10)
    except subprocess.TimeoutExpired:
        rec.kill()
        rec.wait(timeout=10)
    return seen


def run_sounddevice(a, chk, report):
    """One duplex PortAudio stream: on Windows, WASAPI in exclusive mode, so no mixer converts or resamples."""
    import sounddevice as sd
    extra = None
    if sys.platform == "win32":
        hostapis = [h["name"] for h in sd.query_hostapis()]
        if "Windows WASAPI" not in hostapis:
            raise SystemExit("no WASAPI host API: a bit-exact check needs WASAPI exclusive mode")
        extra = sd.WasapiSettings(exclusive=True)
    device = a.device
    if device is not None:
        names = [(i, d["name"]) for i, d in enumerate(sd.query_devices())
                 if a.device.lower() in d["name"].lower()
                 and (sys.platform != "win32" or "WASAPI" in sd.query_hostapis(d["hostapi"])["name"])]
        if not names:
            raise SystemExit(f"no audio device matches {a.device!r}: see usb-ramp.py list")
        ins = [i for i, _ in names if sd.query_devices(i)["max_input_channels"] >= a.capture_channels]
        outs = [i for i, _ in names if sd.query_devices(i)["max_output_channels"] >= a.channels]
        if not ins or not outs:
            raise SystemExit(f"{a.device!r}: no device with {a.capture_channels} channels in and {a.channels} out:"
                             f" {names}")
        device = (ins[0], outs[0])
    wrap = (1 << 32) // a.channels       # the ramp is made in the callback, a block at a time
    chan = np.arange(a.channels, dtype=np.uint64)
    played = [0]
    total = int(a.seconds * a.rate)
    q = queue.Queue()
    xruns = {"host_underruns": 0, "host_overruns": 0}

    def callback(indata, outdata, frames, tinfo, status):
        if status.output_underflow:
            xruns["host_underruns"] += 1
        if status.input_overflow:
            xruns["host_overruns"] += 1
        n = played[0]
        k = max(0, min(frames, total - n))
        if k:
            outdata[:k] = ((np.arange(n, n + k, dtype=np.uint64) % wrap)[:, None] * a.channels
                           + chan).astype(np.uint32).view(np.int32)
        outdata[k:] = 0
        played[0] = n + k
        q.put((indata[:, : a.channels].copy().view(np.uint32), time.time()))

    with sd.Stream(samplerate=a.rate, channels=(a.capture_channels, a.channels), dtype="int32", device=device, latency="high",
                   extra_settings=extra, callback=callback):
        end = time.time() + a.seconds + a.tail
        while time.time() < end:
            try:
                x, t = q.get(timeout=1.0)
            except queue.Empty:
                continue
            chk.feed(x, t)
            report()
    while not q.empty():
        x, t = q.get()
        chk.feed(x, t)
    return xruns


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("--seconds", type=float, default=60.0)
    r.add_argument("--tail", type=float, default=2.0, help="seconds recorded after the ramp ends (the latency)")
    r.add_argument("--channels", type=int, default=32, help="the ramp's channels, played and checked")
    r.add_argument("--capture-channels", type=int,
                   help="channels recorded (default --channels); the first --channels of them are checked")
    r.add_argument("--rate", type=int, default=48000)
    r.add_argument("--max-short", type=float, default=0.01,
                   help="seconds of the ramp that may be missing from the check for a pass (default 0.01)")
    r.add_argument("--device")
    r.add_argument("--backend", choices=("sounddevice", "alsa"),
                   default="alsa" if sys.platform.startswith("linux") else "sounddevice")
    r.add_argument("--out", help="the JSON summary, with every defect and its time")
    r.add_argument("--progress", default="-", help="a line every 10 s (- for stderr)")
    r.add_argument("--dump", help="the first 2 s recorded after the leading silence, raw S32_LE, for a look")
    a = ap.parse_args()
    if a.cmd == "list":
        import sounddevice as sd
        print(sd.query_hostapis())
        print(sd.query_devices())
        return 0
    if a.cmd == "run" and a.capture_channels is None:
        a.capture_channels = a.channels
    if a.capture_channels < a.channels:
        print("usb-ramp: --capture-channels below --channels", file=sys.stderr)
        return 2
    chk = Checker(a.channels, a.rate)
    if a.dump:
        dump, feed = {"f": open(a.dump, "wb"), "left": 2 * a.rate}, chk.feed

        def feed_dumping(x, t):
            if dump["left"] > 0:
                nz = np.flatnonzero(x.any(axis=1))
                if nz.size or dump["left"] < 2 * a.rate:
                    y = x[int(nz[0]) if dump["left"] == 2 * a.rate else 0:][: dump["left"]]
                    dump["f"].write(np.ascontiguousarray(y).astype("<u4").tobytes())
                    dump["left"] -= y.shape[0]
            feed(x, t)
        chk.feed = feed_dumping
    prog = sys.stderr if a.progress == "-" else open(a.progress, "w")
    last = [time.time()]

    def report():
        if time.time() - last[0] >= 10:
            last[0] = time.time()
            c = chk.counts
            print(f"{time.strftime('%H:%M:%S')} checked {chk.checked / a.rate:.0f} s, discontinuities "
                  f"{c['discontinuities']}, off ramp {c['frames_off_ramp']}, silent inside {c['silent_inside']}",
                  file=prog, flush=True)

    t0 = time.time()
    try:
        xruns = run_alsa(a, chk, report) if a.backend == "alsa" else run_sounddevice(a, chk, report)
    except (OSError, SystemExit) as e:
        print(f"usb-ramp: {e}", file=sys.stderr)
        return 2
    s = chk.summary()
    s.update(xruns)
    s.update({"capture_channels": a.capture_channels, "backend": a.backend, "device": a.device, "seconds_asked": a.seconds, "started": t0,
              "latency_s": round(s["ramp_start_frame"] / a.rate, 3) if s["ramp_start_frame"] is not None else None})
    s["ramp_frames"] = int(a.seconds * a.rate)
    s["short_frames"] = max(0, s["ramp_frames"] - s["checked_frames"])
    s["pass"] = s["bit_exact"] and not xruns["host_underruns"] and not xruns["host_overruns"] \
        and s["short_frames"] <= int(a.max_short * a.rate)
    text = json.dumps(s, indent=1)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
    print(json.dumps({k: v for k, v in s.items() if k != "defects"}))
    return 0 if s["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
