#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure feedback over the media window, not at one USB microframe phase."""
import subprocess
import sys
import time

binary, dp, media, seconds = sys.argv[1:]
start = time.monotonic()
end = start + float(seconds)
samples = []
missing = 0
while True:
    before = time.monotonic()
    status = subprocess.check_output([binary, dp, media], text=True)
    after = time.monotonic()
    fields = dict(line.split("=", 1) for line in status.splitlines() if "=" in line)
    if "playout_pitch" in fields:
        samples.append(((before + after) / 2, int(fields["playout_pitch"])))
    else:
        # milan-dp exits successfully without media fields when its seqlock
        # snapshot is busy. Keep the original window and record the omission.
        missing += 1
    if after >= end:
        break
    time.sleep(min(.05, end - after))
# Trapezoidal time weighting prevents a delayed sampler from over-weighting
# the closely spaced reads when it next runs. The +/-50 ppm bound is unchanged.
assert len(samples) >= 2, "no feedback measurement window"
span = samples[-1][0] - samples[0][0]
gap = max(b[0]-a[0] for a,b in zip(samples,samples[1:]))
assert span > 0 and samples[0][0]-start <= .25 and end-samples[-1][0] <= .25 and gap <= .25, \
    "feedback measurement has a gap exceeding 250 ms"
mean = sum((b[0]-a[0]) * (a[1]+b[1])/2 for a,b in zip(samples,samples[1:])) / span
print(f"[INFO] playback feedback: {len(samples)} samples over {span:.6f} s, "
      f"missing {missing}, max gap {gap:.6f} s, min {min(p for _,p in samples)}, max {max(p for _,p in samples)}, mean {mean:.3f}", file=sys.stderr)
print(round(mean))
