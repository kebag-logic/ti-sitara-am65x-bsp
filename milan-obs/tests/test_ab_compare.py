#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""Host test of tests/board/ab-compare.py on synthetic blocks."""
import contextlib
import importlib.util
import io
import os
import random
import re
import sys
import tempfile

sys.dont_write_bytecode = True  # no __pycache__ in the source tree
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("ab", os.path.join(HERE, "board", "ab-compare.py"))
ab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ab)

fails = 0


def check(ok, what):
    global fails
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}")
    fails += not ok


def refused(fn, what):
    try:
        fn()
        check(False, what)
    except SystemExit:
        check(True, what)


def cell(rnd, offset, n=2000):
    """one cell of exponential-ish round trips, its own offset added"""
    return sorted((round(200 + offset + rnd.expovariate(1 / 60), 1), 1) for _ in range(n))


def blocks(rnd, shift, cell_sd, nblocks=5):
    """each cell gets its own offset: cells are minutes apart, not simultaneous"""
    return {b: cell(rnd, shift + rnd.gauss(0, cell_sd)) for b in range(1, nblocks + 1)}


rnd = random.Random(7)
c = [(1, 1), (2, 1), (3, 1), (4, 1)]
check(ab.cell_value(c, "p50") == 3 and ab.cell_value(c, "p999") == 4
      and ab.cell_value(c, "mean") == 2.5,
      "cell quantiles match aecp-like-client.py's, and the mean")
h = [(10, 3), (20, 1)]
check(ab.cell_value(h, "p50") == 10 and ab.cell_value(h, "p90") == 20,
      "quantiles from histogram counts")
check(ab.t975(4) == 2.776 and ab.t975(9) == 2.262 and ab.t975(1000) == 1.96, "t quantiles")
m, lo, hi = ab.interval([1.0, 2.0, 3.0, 4.0, 5.0])
check(m == 3 and abs(hi - 3 - 2.776 * (2.5 ** 0.5) / 5 ** 0.5) < 1e-9,
      "t interval of block differences")

# the reason for the cell as the unit (REVIEW-2 MA1): no effect, independent
# per-cell offsets; the 95 % interval must hold 0 in about 95 % of experiments
for sd in (0, 25):
    hold = {m: 0 for m in ("p50", "p99")}
    r = random.Random(100 + sd)
    for _ in range(100):
        base, cond = blocks(r, 0, sd), blocks(r, 0, sd)
        for m in hold:
            _, _, lo, hi = ab.compare(base, cond, m)
            hold[m] += lo <= 0 <= hi
    check(all(h >= 90 for h in hold.values()),
          f"coverage, no effect, cell sd {sd} us: 0 held in {hold['p50']}/100 (p50),"
          f" {hold['p99']}/100 (p99)")

r = random.Random(3)
base, slow = blocks(r, 0, 5), blocks(r, 100, 5)
diffs, m, lo, hi = ab.compare(base, slow, "p50")
check(lo <= 100 <= hi and lo > 50 and len(diffs) == 5,
      "100 us shift: p50 interval holds 100, clear of 50")
check(ab.verdict(*ab.interval(diffs)[1:], 50) == "exceeds", "100 us shift against tol 50: exceeds")
check(ab.verdict(-5, 30, 50) == "within" and ab.verdict(60, 90, 50) == "exceeds" and
      ab.verdict(10, 80, 50) == "inconclusive" and ab.verdict(0, 1, None) == "",
      "verdicts")
refused(lambda: ab.compare(base, {1: base[1], 2: base[2]}, "p50"), "unpaired blocks refused")

check(ab.parse_tol("p99=50,p999=100") == {"p99": (0, 50.0), "p999": (0, 100.0)},
      "absolute tolerances")
check(ab.parse_tol("p90=10%,mean=10%+1") == {"p90": (0.1, 0), "mean": (0.1, 1.0)},
      "relative tolerances")
check(ab.tolerance((0.1, 1.0), {1: [(20, 1)], 2: [(40, 1)]}, "mean") == 4.0,
      "relative to the base's mean")
for bad in ("max=5", "p99", "p99=", "p99=x", "p99=5%%"):
    refused(lambda: ab.parse_tol(bad), f"tolerance {bad} refused")

with tempfile.TemporaryDirectory() as d:
    for cond, data in (("off", base), ("obs", slow)):
        for b, cl in data.items():
            with open(os.path.join(d, f"{cond}.b{b}.rtt"), "w") as f:
                f.writelines(f"{v}\n" for v, n in cl for _ in range(n))
    with open(os.path.join(d, "off.b1.hist"), "w") as f:
        f.write("000010 3 0\n000020 0 1\n000030 0 0\n")
    out = io.StringIO()
    files = sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith(".rtt"))
    with contextlib.redirect_stdout(out):
        ab.main(["--tol", "p50=50"] + files)
    o = out.getvalue()
    check("off: blocks=5" in o and "obs: blocks=5" in o, "files grouped by name")
    m = re.search(r"p50 shift \+(\d+)\.\d \[.*\] per block( [+-]\d+){5} tol 50\.0: (\w+)", o)
    check(m and 90 <= int(m.group(1)) <= 110 and m.group(3) == "exceeds",
          "end to end: shift, per-block shifts, verdict")
    check(ab.read_cell(os.path.join(d, "off.b1.hist")) == [(10.0, 3), (20.0, 1)],
          "histogram file read")
    refused(lambda: ab.load([os.path.join(d, "x.rtt")]), "a badly named file refused")
    refused(lambda: ab.load([os.path.join(d, "off.b1.rtt"), os.path.join(d, "off.b1.hist")]),
            "a block given twice refused")
    open(os.path.join(d, "obs.b9.rtt"), "w").close()
    refused(lambda: ab.read_cell(os.path.join(d, "obs.b9.rtt")), "an empty cell refused")

print(f"test_ab_compare: {'ok' if not fails else 'FAIL'} ({fails} failures)")
sys.exit(1 if fails else 0)
