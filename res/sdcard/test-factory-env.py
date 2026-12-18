#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
"""Both boards' factory U-Boot environments, as build-sdcard.py writes them onto a card.

- bootdelay 0 on both: no autoboot wait. U-Boot still reads its console once before it boots, so a key
  waiting there stops it (res/uboot/test-autoboot-sandbox.sh runs that on U-Boot's sandbox).
- Each copy (primary flag 1, redundant flag 0) has a valid CRC and holds what the A/B bootchooser starts from:
  BOOT_ORDER "A B", 3 attempts per slot, and the board's bootcmd and bootmeths, the "script" one first, which
  runs boot.scr.
- The two files differ in the variables the boards need apart and in nothing else that boots: same bootdelay,
  bootmeths, kernel_comp_addr_r/kernel_comp_size.
"""
import importlib.util
from pathlib import Path
import struct
import sys
import zlib

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("build_sdcard", HERE / "build-sdcard.py")
build_sdcard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_sdcard)

BOOTCMD = {
    "factory-env.txt": "run set_led_state_start_load; run envboot; bootflow scan -lb;run set_led_state_fail_load",
    "sk-factory-env.txt": "run findfdt; run envboot; bootflow scan -lb",
}
failures = 0


def check(what, ok, detail):
    global failures
    print(f"{'PASS' if ok else 'FAIL'} {what}: {detail}")
    failures += not ok


def parse(blob):
    crc, flag = struct.unpack_from("<IB", blob)
    data = blob[5:]
    env = dict(x.decode().split("=", 1) for x in data.split(b"\0\0", 1)[0].split(b"\0"))
    return crc == zlib.crc32(data), flag, env


envs = {}
for name, bootcmd in BOOTCMD.items():
    path = HERE / name
    copies = []
    for flag in (1, 0):
        ok, got_flag, env = parse(build_sdcard.environment(path, flag))
        check(f"{name} copy {flag}: CRC and flag", ok and got_flag == flag and len(build_sdcard.environment(path, flag))
              == 0x1f000, f"crc {'ok' if ok else 'bad'}, flag {got_flag}")
        copies.append(env)
    # U-Boot reads either copy: the checks below hold for both only if they agree
    differ = sorted(k for k in copies[0].keys() | copies[1].keys() if copies[0].get(k) != copies[1].get(k))
    check(f"{name}: both copies hold the same variables", not differ, f"differ: {differ}")
    env = copies[0]
    envs[name] = env
    check(f"{name}: bootdelay 0, no autoboot wait", env.get("bootdelay") == "0", f"bootdelay={env.get('bootdelay')}")
    check(f"{name}: the bootchooser's start, BOOT_ORDER 'A B' and 3 attempts each",
          (env.get("BOOT_ORDER"), env.get("BOOT_A_LEFT"), env.get("BOOT_B_LEFT")) == ("A B", "3", "3"),
          f"{env.get('BOOT_ORDER')!r} {env.get('BOOT_A_LEFT')} {env.get('BOOT_B_LEFT')}")
    check(f"{name}: its bootcmd, bootstd's script bootmeth first (boot.scr)",
          env.get("bootcmd") == bootcmd and env.get("bootmeths", "").split()[:1] == ["script"],
          f"bootcmd={env.get('bootcmd')!r} bootmeths={env.get('bootmeths')!r}")

pb2, sk = envs["factory-env.txt"], envs["sk-factory-env.txt"]
same = ["bootdelay", "bootmeths", "kernel_comp_addr_r", "kernel_comp_size", "BOOT_ORDER", "BOOT_A_LEFT", "BOOT_B_LEFT"]
differ = [k for k in same if pb2.get(k) != sk.get(k)]
check("both boards boot alike: " + ", ".join(same), not differ, f"differ: {differ}")
print(f"test-factory-env: {'FAIL (%d)' % failures if failures else 'PASS'}")
sys.exit(1 if failures else 0)
