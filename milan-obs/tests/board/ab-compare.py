#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""Observer on vs off, block by block, with the cell as the unit.

usage: ab-compare.py [--base off] [--tol SPEC] FILE...

Each FILE is one cell: one condition in one block of an interleaved run,
named <condition>.b<block>.<ext>, e.g. obs.b3.rtt. A file whose <ext> is
"hist" holds histogram rows "<value> <count> [<count>...]" (cyclictest -h;
the counts of a row are summed, i.e. its threads are pooled). Any other file
holds one sample per line (round trips, login times, a per-cell count).

For each metric, each cell gives one number, and each block one difference:
the condition's cell minus the base's cell in the same block. The interval
is the 95 % Student-t interval of the mean of those differences, over the
blocks: a cell's own state (a busy minute, a slow start) is part of the
variance, not mistaken for an effect. Every condition must have exactly the
base's blocks.

SPEC is a comma list of <metric>=<tolerance>, metrics mean, p50, p90, p99,
p999. A tolerance is absolute ("50"), relative to the base's mean of that
metric over the blocks ("10%"), or both added ("10%+1"). Verdict, on the
interval: "within" when its upper end is at or under the tolerance, "exceeds"
when its lower end is over it, "inconclusive" otherwise.
"""
import argparse
import math
import os
import re
import sys

QUANTS = {"p50": 0.5, "p90": 0.9, "p99": 0.99, "p999": 0.999}
METRICS = ("mean",) + tuple(QUANTS)
DEFAULT = ("p50", "p99", "p999")
# two-sided 95 %: Student t quantile 0.975 for 1..30 degrees of freedom
T975 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
        2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
        2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


def t975(df):
    if df <= len(T975):
        return T975[df - 1]
    return 2.021 if df <= 40 else 2.000 if df <= 60 else 1.980 if df <= 120 else 1.960


def cell_value(cell, metric):
    """cell: sorted [(value, count)]. Quantiles as aecp-like-client.py takes
    them: the value at 0-based rank int(p * n)."""
    n = sum(c for _, c in cell)
    if metric == "mean":
        return sum(v * c for v, c in cell) / n
    k, seen = min(n - 1, int(QUANTS[metric] * n)), 0
    for v, c in cell:
        seen += c
        if seen > k:
            return v
    raise AssertionError("rank past the end")


def read_cell(path):
    counts = {}
    with open(path) as f:
        for ln in f:
            w = ln.split()
            if not w:
                continue
            if path.endswith(".hist"):
                v, c = float(w[0]), sum(int(x) for x in w[1:])
            else:
                v, c = float(w[0]), 1
            if c:
                counts[v] = counts.get(v, 0) + c
    if not counts:
        raise SystemExit(f"ab-compare: {path}: no samples")
    return sorted(counts.items())


def load(paths):
    """{condition: {block: cell}}; refuses a repeated cell"""
    data = {}
    for p in paths:
        m = re.match(r"([^.]+)\.b(\d+)\.", os.path.basename(p))
        if not m:
            raise SystemExit(f"ab-compare: {p}: not <condition>.b<block>.<ext>")
        cond, block = m.group(1), int(m.group(2))
        if block in data.get(cond, {}):
            raise SystemExit(f"ab-compare: {p}: {cond} block {block} given twice")
        data.setdefault(cond, {})[block] = read_cell(p)
    return data


def interval(diffs):
    """(mean, lo, hi) of the per-block differences; no interval under 2 blocks"""
    n = len(diffs)
    mean = sum(diffs) / n
    if n < 2:
        return mean, -math.inf, math.inf
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1))
    half = t975(n - 1) * sd / math.sqrt(n)
    return mean, mean - half, mean + half


def compare(base, cond, metric):
    """per-block differences and their interval, cond minus base"""
    if sorted(base) != sorted(cond):
        raise SystemExit(f"ab-compare: blocks differ: base {sorted(base)}, "
                         f"condition {sorted(cond)}")
    diffs = [cell_value(cond[b], metric) - cell_value(base[b], metric) for b in sorted(base)]
    return (diffs,) + interval(diffs)


def verdict(lo, hi, tol):
    if tol is None:
        return ""
    if hi <= tol:
        return "within"
    if lo > tol:
        return "exceeds"
    return "inconclusive"


def parse_tol(s):
    """{metric: (relative fraction, absolute)}"""
    tol = {}
    for item in filter(None, (s or "").split(",")):
        k, _, v = item.partition("=")
        m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)%)?(?:\+?(\d+(?:\.\d+)?))?", v)
        if k not in METRICS or not v or not m:
            raise SystemExit(f"ab-compare: --tol {item}: want <metric>=<abs>|<pct>%|<pct>%+<abs>,"
                             f" metric one of {', '.join(METRICS)}")
        tol[k] = (float(m.group(1) or 0) / 100, float(m.group(2) or 0))
    return tol


def tolerance(spec, base, metric):
    rel, absolute = spec
    ref = sum(cell_value(c, metric) for c in base.values()) / len(base)
    return rel * ref + absolute


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="off")
    ap.add_argument("--tol", default="")
    ap.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    tol, data = parse_tol(a.tol), load(a.files)
    if a.base not in data:
        raise SystemExit(f"ab-compare: no {a.base}.b<block> files")
    metrics = [m for m in METRICS if m in DEFAULT or m in tol]
    base = data[a.base]
    n = len(base)
    print(f"vs {a.base}: {n} blocks, cell = unit, 95 % t interval over the blocks (t({n - 1}))")
    for cond in sorted(data, key=lambda k: (k != a.base, k)):
        cells = data[cond]
        print(f"{cond}: blocks={len(cells)} " + " ".join(
            f"{m}={sum(cell_value(c, m) for c in cells.values()) / len(cells):.1f}"
            for m in metrics) + " (mean over cells)")
        if cond == a.base:
            continue
        for m in metrics:
            diffs, mean, lo, hi = compare(base, cells, m)
            t = tolerance(tol[m], base, m) if m in tol else None
            v = verdict(lo, hi, t)
            print(f"  {m} shift {mean:+.1f} [{lo:+.1f}, {hi:+.1f}] per block "
                  + " ".join(f"{d:+.0f}" for d in diffs)
                  + (f" tol {t:.1f}: {v}" if v else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
