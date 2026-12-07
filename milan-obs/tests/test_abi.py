#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""Every offset and constant fw/pru/obs_pru.S hard-codes equals the C header's
(include/milan_obs.h), which the M4F and the Linux tool are built from."""
import os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)

def asm_equs():
    out = {}
    for line in open(os.path.join(TOP, "fw/pru/obs_pru.S")):
        m = re.match(r"\s*\.equ\s+(\w+),\s*(0x[0-9A-Fa-f]+|\d+)", line)
        if m:
            out.setdefault(m.group(1), []).append(int(m.group(2), 0))
    return out

def c_values():
    with tempfile.TemporaryDirectory() as d:
        exe = os.path.join(d, "abi")
        cc = os.environ.get("HOSTCC", "cc")
        subprocess.check_call([cc, "-std=c11", "-I", os.path.join(TOP, "include"),
                               "-o", exe, os.path.join(HERE, "abi_offsets.c")])
        out = subprocess.check_output([exe], text=True)
    return {k: int(v) for k, v in (l.split() for l in out.splitlines())}

def main():
    a, c = asm_equs(), c_values()
    fails = []
    for name, val in c.items():
        if name.startswith("SEQ_"):
            if val != 1:
                fails.append(f"{name}: a multi-word lbbo in obs_pru.S no longer matches the struct")
            continue
        if name in ("MAGIC0", "MAGIC1"):
            if val not in a.get("MAGIC", []):
                fails.append(f"{name}: 0x{val:08x} not among obs_pru.S MAGIC {a.get('MAGIC')}")
            continue
        if name not in a:
            fails.append(f"{name}: not defined in obs_pru.S")
        elif a[name] != [val]:
            fails.append(f"{name}: obs_pru.S {a[name]} != header {val}")
    for f in fails:
        print("FAIL", f)
    print(f"test_abi: {'FAIL' if fails else 'ok'} ({len(c)} values)")
    return 1 if fails else 0

if __name__ == "__main__":
    sys.exit(main())
