#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the real image input gate and post-overlay packager blocks.

Usage: python3 validation/pb2-tsn/test-built-dtb.py WORKDIR
Uses fdtput/fdtget; retains fixtures. No kernel build, signing or hardware.
"""
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
work = Path(sys.argv[1]).resolve()
work.mkdir(parents=True, exist_ok=True)
source = (root / 'build-tdm8-uac2-pb2.sh').read_text()
definitions = source.split('case "${1:-all}" in')[0]
node = '/bus@f0000/ethernet@8000000/mdio@f00/ethernet-phy@0'
name = 'k3-am62-pocketbeagle2-ethcap.dtb'
good = root / 'res/tdm8-pb2' / name
failures = []
variants = [None, 'eee-broken-100tx', 'eee-broken-1000t', 'compatible', 'wrong-node']
for missing in variants:
    case = work / (missing or 'good')
    case.mkdir()
    dtb = case / name
    shutil.copyfile(good, dtb)
    if missing == 'wrong-node':
        subprocess.run(['fdtput', '-d', str(dtb), node, 'eee-broken-100tx'], check=True)
        subprocess.run(['fdtput', str(dtb), '/', 'eee-broken-100tx'], check=True)
    elif missing:
        subprocess.run(['fdtput', '-d', str(dtb), node, missing], check=True)
    # Run ab_inputs from the actual builder, with only kernelrelease stubbed.
    (case / 'kernel/arch/arm64/boot').mkdir(parents=True)
    (case / 'kernel/arch/arm64/boot/Image.gz').write_bytes(b'fixture')
    (case / 'modules/lib/modules/test').mkdir(parents=True)
    (case / 'rootfs.tar.gz').write_bytes(b'fixture')
    q = shlex.quote
    script = definitions + f'''
HERE={q(str(root))}
KSRC={q(str(case / 'kernel'))}
STAGE={q(str(case / 'modules'))}
OUTDIR={q(str(case))}
DTB_NAME=${{DTB_ETHCAP_NAME}}
DTB_ASYNC_NAME=${{DTB_ETHCAP_NAME}}
DTB_STOCK=${{DTB_ETHCAP_NAME}}
M() {{ echo test; }}
ab_inputs {q(str(case / 'rootfs.tar.gz'))}
'''
    result = subprocess.run(['bash', '-c', script], text=True, capture_output=True)
    print('ab_inputs', missing or 'good', 'rc', result.returncode, result.stderr.strip())
    if (result.returncode == 0) != (missing is None):
        failures.append(f'ab_inputs accepted {missing}' if missing else 'good DTB rejected')
    # Execute each real fakeroot body: a valid slot then an overlay replacing
    # its DTB. Stub ownership/image writers only; policy and copy are real.
    for action, overlay_arg in [('bundle', 4), ('abcard', 5)]:
        body = source.split(f'\n{action}() {{', 1)[1].split("fakeroot -- bash -c '\n", 1)[1]
        body = body.split("\n\t' _", 1)[0].replace("'\"'\"'", "'")
        dst = case / action
        (dst / 'slot/boot').mkdir(parents=True)
        (dst / 'content').mkdir()
        (dst / 'overlay/boot').mkdir(parents=True)
        shutil.copyfile(dtb, dst / 'overlay/boot' / name)
        shim = f'''
HERE={q(str(root))}
DTB_ETHCAP_NAME=k3-am62-pocketbeagle2-ethcap
ab_slot_tree() {{ cp {q(str(good))} "$1/boot/$DTB_ETHCAP_NAME.dtb"; }}
chown() {{ :; }}
tar() {{ echo PACKAGED; }}
mke2fs() {{ echo PACKAGED; }}
'''
        args = [str(dst), 'test', 'unused']
        if overlay_arg == 5:
            args.append('1')
        args.append(str(dst / 'overlay'))
        result = subprocess.run(['bash', '-c', shim + body, '_', *args],
                                text=True, capture_output=True)
        print(action, 'overlay', missing or 'good', 'rc', result.returncode, result.stderr.strip())
        packaged = 'PACKAGED' in result.stdout
        if packaged != (missing is None) or (missing is None and result.returncode):
            failures.append(f'{action} overlay: {missing or "good"}')
assert not failures, failures
print('PASS compiled DTB properties, PHY identity, input and final overlay gates')
