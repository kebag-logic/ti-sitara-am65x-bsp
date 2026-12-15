#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Desk test of usb-ramp.py's ALSA backend with fake aplay and arecord on PATH: a gadget that
records 34 channels and plays 32 (--capture-channels).

Usage: python3 validation/pb2-tsn/test-usb-ramp.py WORKDIR

usb-ramp.py needs numpy: without it this test prints SKIP and exits 0 (the CI image has no numpy).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

RAMP = Path(__file__).resolve().parent / "usb-ramp.py"

APLAY_SRC = '''
import os
import sys

with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("aplay " + " ".join(sys.argv[1:]) + "\\n")
while sys.stdin.buffer.read(1 << 20):
    pass
sys.exit(0)
'''

ARECORD_SRC = '''
import os
import sys

import numpy as np

width = int(os.environ["FAKE_CAPTURE"])
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("arecord " + " ".join(args) + "\\n")
got = args[args.index("-c") + 1] if "-c" in args else ""
if got != os.environ["FAKE_CAPTURE"]:
    print("arecord: Channels count non available", file=sys.stderr)
    sys.exit(1)
C, W = 32, (1 << 32) // 32
silence = np.zeros((4800, width), dtype="<u4")
try:
    out = sys.stdout.buffer
    out.write(silence.tobytes())
    total, n = int(float(os.environ["FAKE_SECONDS"]) * 48000), 0
    while n < total:
        k = min(4800, total - n)
        block = np.full((k, width), 7, dtype=np.uint64)
        block[:, :C] = ((np.arange(n, n + k, dtype=np.uint64) % W)[:, None] * C
                        + np.arange(C, dtype=np.uint64))
        out.write(block.astype("<u4").tobytes())
        n += k
    out.write(silence.tobytes())
except BrokenPipeError:
    pass
sys.exit(0)
'''


def make_fakes(bin_dir):
    for name, src in (("aplay", APLAY_SRC), ("arecord", ARECORD_SRC)):
        p = bin_dir / name
        p.write_text(f"#!{sys.executable}\n" + src.lstrip("\n"))
        p.chmod(0o755)


def run(workdir, name, extra_args, recorded="2"):
    env = os.environ.copy()
    env["PATH"] = str(workdir / "bin") + os.pathsep + env.get("PATH", "")
    env["FAKE_LOG"] = str(workdir / (name + ".log"))
    env["FAKE_CAPTURE"] = "34"
    env["FAKE_SECONDS"] = recorded
    return subprocess.run([sys.executable, str(RAMP), "run", "--backend", "alsa", "--device", "fake",
                           "--seconds", "2", "--tail", "0.5", "--progress",
                           str(workdir / (name + ".progress")), "--out", str(workdir / (name + ".json")),
                           *extra_args],
                          capture_output=True, text=True, timeout=60, env=env)


def main():
    workdir = Path(sys.argv[1])
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        import numpy  # noqa: F401
    except ImportError:
        print("SKIP test-usb-ramp.py: no numpy")
        return 0
    bin_dir = workdir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    make_fakes(bin_dir)
    failures = []

    name = "capture-34"
    p = run(workdir, name, ["--channels", "32", "--capture-channels", "34"])
    want = "rc 0, bit_exact true, capture_channels 34, channels 32, log lines '-c 34' and '-c 32'"
    good = p.returncode == 0
    if good:
        summary = json.loads((workdir / (name + ".json")).read_text())
        good = summary.get("bit_exact") is True and summary.get("capture_channels") == 34
        good = good and summary.get("channels") == 32
    if good:
        lines = (workdir / (name + ".log")).read_text().splitlines()
        good = any(l.startswith("arecord ") and "-c 34" in l for l in lines)
        good = good and any(l.startswith("aplay ") and "-c 32" in l for l in lines)
    if not good:
        failures.append(f"{name}: rc {p.returncode} stderr {p.stderr[-400:]!r} -- expected {want}")

    name = "capture-default"
    p = run(workdir, name, ["--channels", "32"])
    if p.returncode != 1:
        failures.append(f"{name}: rc {p.returncode} stderr {p.stderr[-400:]!r}"
                        " -- expected rc 1 (the gadget refuses -c 32)")

    name = "capture-below"
    p = run(workdir, name, ["--channels", "32", "--capture-channels", "30"])
    if p.returncode != 2:
        failures.append(f"{name}: rc {p.returncode} stderr {p.stderr[-400:]!r} -- expected rc 2")

    # the whole ramp, not most of it: 1.1 s of a 2 s ramp is a FAIL, with its shortfall in the summary
    name = "short"
    p = run(workdir, name, ["--channels", "32", "--capture-channels", "34"], recorded="1.1")
    summary = json.loads((workdir / (name + ".json")).read_text()) if (workdir / (name + ".json")).exists() else {}
    if p.returncode != 1 or summary.get("short_frames") != 43200 or summary.get("pass") is not False:
        failures.append(f"{name}: rc {p.returncode} short_frames {summary.get('short_frames')} pass "
                        f"{summary.get('pass')} -- expected rc 1, short_frames 43200, pass false")
    name = "short-tolerated"
    p = run(workdir, name, ["--channels", "32", "--capture-channels", "34", "--max-short", "1"], recorded="1.1")
    if p.returncode != 0:
        failures.append(f"{name}: rc {p.returncode} -- expected rc 0 (0.9 s short within --max-short 1)")

    assert not failures, failures
    print("PASS usb-ramp.py: --capture-channels 34 records the gadget's 34 channels and checks the 32 played; "
          "a ramp short by more than --max-short fails")
    return 0


if __name__ == "__main__":
    sys.exit(main())