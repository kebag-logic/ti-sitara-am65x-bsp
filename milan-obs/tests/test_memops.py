#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""No memcpy/memmove/memset in tools/ touches the region.

The region is mapped O_SYNC: Device memory on arm64, where memcpy's wide or
unaligned accesses fault (SIGBUS; seen on the target). A host cannot
fault on it, so this keeps a list instead: every mem*( call in tools/ is
listed here with the process memory it works on. A new call fails the test
until it is reviewed and listed; a listed call that is gone fails it too.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)

# (file, the call's line, stripped): what it copies
ALLOW = {
    ("milan-obs.c", "memset(names, 0, 16 * sizeof *names);"): "name table, stack",
    ("milan-obs.c", "memset(t, 0, sizeof *t);"): "cpustated task cache entry, heap",
    ("milan-obs.c", "memcpy(t->comm, ccache[tid % TCACHE].comm, sizeof t->comm);"):
        "comm cache to task cache, both heap",
    ("milan-obs.c",
     "memcpy(&eh, data + off, sizeof eh); /* 8-byte aligned records: never split */"):
        "perf ring (normal cached mmap) to stack",
    ("milan-obs.c", "memcpy(out, data + off, first);"): "cached perf ring to stack",
    ("milan-obs.c", "memcpy((uint8_t *)out + first, data, n - first);"): "wrapped cached perf ring to stack",
    ("milan-obs.c", "memset((uint8_t *)out + n, 0, outlen - n);"): "missing perf record tail, stack",
    ("milan-obs.c", "memcpy(ccache[cr.tid % TCACHE].comm, cr.comm, 16);"):
        "perf COMM record copy to comm cache, both process memory",
    ("obs_lib.c", "memcpy(comm, r->u.comm, 16);"): "a record already copied out, to stack",
    ("obs_lib.c", "memcpy(comm, t->comm, 16);"): "a stint already copied out, to stack",
    ("obs_lib.c", "memcpy(&out->u, c, sizeof c); /* both in process memory */"):
        "obs_rec_get: the four u32 loads, to the copy",
    ("obs_lib.c", "memcpy(t->comm, c, sizeof c); /* both in process memory */"):
        "obs_stint_get: the four u32 loads, to the copy",
    ("obs_lib.c", "memmove(out, out + s, (n - s) * sizeof *out); /* process memory */"):
        "obs_copy_records / obs_copy_stints: dropping torn copies (2 calls)",
}

CALL = re.compile(r"\bmem(cpy|move|set)\s*\(")


def main():
    seen, fails = set(), []
    tools = os.path.join(TOP, "tools")
    for name in sorted(os.listdir(tools)):
        if not name.endswith((".c", ".h")):
            continue
        with open(os.path.join(tools, name)) as f:
            for no, line in enumerate(f, 1):
                if not CALL.search(line):
                    continue
                key = (name, line.strip())
                if key in ALLOW:
                    seen.add(key)
                else:
                    fails.append(f"tools/{name}:{no}: {line.strip()}:"
                                 " not listed; does it touch the region?")
    for key in ALLOW.keys() - seen:
        fails.append(f"listed but gone: {key[0]}: {key[1]}")
    for f in fails:
        print("FAIL", f)
    print(f"test_memops: {'FAIL' if fails else 'ok'} ({len(seen)} calls listed)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
