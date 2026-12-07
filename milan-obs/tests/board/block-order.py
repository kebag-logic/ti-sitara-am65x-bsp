#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""The condition order of each block of an A/B run, balanced.

usage: block-order.py <seed> <blocks> <condition>...

A Williams design: over one full cycle of sequences, every condition holds
every position equally often, and follows every other condition equally
often, so neither "first after boot" nor "right after cps" lands on one
condition. One cycle is k sequences for k conditions when k is even, 2k when
it is odd. The seed relabels the conditions and orders the sequences; blocks
beyond one cycle start the cycle again. Prints "b<n> <condition>..." per
block; record the seed and the output before the run.
"""
import random
import sys


def williams(k):
    """sequences of 0..k-1: each position and each ordered neighbour pair balanced"""
    first, lo, hi = [0], 1, k - 1
    while len(first) < k:
        first.append(lo)
        lo += 1
        if len(first) < k:
            first.append(hi)
            hi -= 1
    rows = [[(x + i) % k for x in first] for i in range(k)]
    if k % 2:
        rows += [r[::-1] for r in rows]
    return rows


def orders(seed, blocks, conds):
    rnd = random.Random(seed)
    label = list(conds)
    rnd.shuffle(label)
    rows = williams(len(conds))
    rnd.shuffle(rows)
    return [[label[x] for x in rows[b % len(rows)]] for b in range(blocks)]


def main(argv):
    if len(argv) < 4:
        raise SystemExit(__doc__.split("\n\n")[1])
    seed, blocks, conds = int(argv[1]), int(argv[2]), argv[3:]
    if len(set(conds)) != len(conds):
        raise SystemExit("block-order: a condition is named twice")
    for b, row in enumerate(orders(seed, blocks, conds), 1):
        print(f"b{b} " + " ".join(row))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
