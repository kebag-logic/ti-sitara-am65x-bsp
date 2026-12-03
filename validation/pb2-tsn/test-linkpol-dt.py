#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Desk regression: /proc/device-tree is a symlink, DT booleans are empty.

Usage: python3 validation/pb2-tsn/test-linkpol-dt.py WORKDIR
Fixtures are retained in WORKDIR for inspection.
"""
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
work = Path(sys.argv[1]).resolve()
work.mkdir(parents=True, exist_ok=True)
phy = work / 'sys/firmware/devicetree/base/bus/ethernet/mdio/ethernet-phy@0'
phy.mkdir(parents=True)
for prop in ('eee-broken-100tx', 'eee-broken-1000t'):
    (phy / prop).touch()
(phy / 'compatible').write_bytes(b'ethernet-phy-id2000.a231\0')
(work / 'proc').mkdir()
(work / 'proc/device-tree').symlink_to('../sys/firmware/devicetree/base')
(work / 'bin').mkdir()
(work / 'usr/sbin').mkdir(parents=True)
(work / 'etc/init.d').mkdir(parents=True)
for name in ('bin/dmesg', 'usr/sbin/milan-phyreg', 'usr/sbin/avb-link.sh'):
    p = work / name
    p.write_text('#!/bin/sh\nexit 0\n')
    p.chmod(0o755)
(work / 'etc/init.d/S95avb').write_text('avb-link.sh check\n')
(work / 'link-check').write_text('avb-link: RESULT: PASS\n')
env = dict(os.environ, LINKPOL_ROOT=str(work), LINKPOL_RUN=str(work / 'link-check'),
           PATH=str(work / 'bin') + ':' + os.environ['PATH'])
for name in ('sys/firmware/devicetree/base', 'proc/device-tree'):
    result = subprocess.run(['sh', str(root / 'validation/pb2-tsn/board-linkpol-check.sh')],
                            env=dict(env, LINKPOL_DT=str(work / name)), text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(result.stdout, end='')
    assert result.returncode == 0, f'checker rejects valid DT through {name}'
    print('PASS valid DT:', name)
