#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""Host test of tests/board/block-order.py: the Williams balance."""
import importlib.util
import itertools
import os
import sys

sys.dont_write_bytecode = True  # no __pycache__ in the source tree
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("bo", os.path.join(HERE, "board", "block-order.py"))
bo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bo)

fails = 0


def check(ok, what):
    global fails
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}")
    fails += not ok


for k in (2, 3, 4, 5):
    rows = bo.williams(k)
    n = len(rows)
    pos = all(sorted(r[p] for r in rows) == sorted(list(range(k)) * (n // k)) for p in range(k))
    pairs = {}
    for r in rows:
        for a, b in zip(r, r[1:]):
            pairs[a, b] = pairs.get((a, b), 0) + 1
    want = n * (k - 1) // (k * (k - 1))
    nb = all(pairs.get(p, 0) == want for p in itertools.permutations(range(k), 2))
    check(n == (k if k % 2 == 0 else 2 * k) and pos and nb and len({tuple(r) for r in rows}) == n,
          f"{k} conditions: {n} distinct sequences, positions and neighbours balanced")

o = bo.orders(1, 10, ["off", "obs", "cps"])
check(len(o) == 10 and len({tuple(r) for r in o[:6]}) == 6 and o[6:] == o[:4],
      "3 conditions, 10 blocks: the 6 sequences once, then the cycle again")
check(bo.orders(1, 10, ["off", "obs", "cps"]) == o and bo.orders(2, 10, ["off", "obs", "cps"]) != o,
      "a seed repeats, another seed differs")
check(all(sorted(r) == ["cps", "obs", "off"] for r in o), "every block runs every condition once")

print(f"test_block_order: {'ok' if not fails else 'FAIL'} ({fails} failures)")
sys.exit(1 if fails else 0)
