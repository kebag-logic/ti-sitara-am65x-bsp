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
builder = root / 'build-tdm8-uac2-pb2.sh'
source = builder.read_text()
definitions = source.split('case "${1:-all}" in')[0]
sk_dtbs = subprocess.run(['sh', str(root / 'tools/board-conf.sh'), 'sk', 'KERNEL_DTBS'],
                         check=True, text=True, capture_output=True).stdout.split()
node = '/bus@f0000/ethernet@8000000/mdio@f00/ethernet-phy@0'
name = 'k3-am62-pocketbeagle2-ethcap.dtb'
good = root / 'res/tdm8-pb2' / name
failures = []
# The SK-AM62B-P1's trees, which ab_inputs and the slot gate (slot_dtbs) also check at 1.4 GHz: a stand-in, the
# good tree under the SK's root compatible (this test has no kernel; test-cpu-dtb.py checks the real SK trees)
sk_standin = work / 'sk-standin.dtb'
shutil.copyfile(good, sk_standin)
subprocess.run(['fdtput', '-t', 's', str(sk_standin), '/', 'compatible', 'ti,am625-sk', 'ti,am625'], check=True)
slot_dtbs_fn = '\n'.join(['slot_dtbs() {', source.split('\nslot_dtbs() {\n', 1)[1].split('\n}\n', 1)[0], '}'])
cpsw = '/bus@f0000/ethernet@8000000'
# strict TX DMA priority at probe: dropping a property or widening the channels fails
strict = ['ti,tx-dma-strict-priority', 'ti,host-port-fixed-priority', 'ti,tx-dma-channels', 'tx-dma-channels=8',
          'ti,dma-bus-priority-levels', 'ti,rx-dma-bus-priority', 'rx-dma-bus-priority=0']
# the security accelerator enabled again: a packet DMA TX channel in class A's bin;
# the CPU's 1.4 GHz OPP gone (check-cpu-dtb.sh, through the ethcap gate)
variants = [None, 'eee-broken-100tx', 'eee-broken-1000t', 'compatible', 'wrong-node'] + strict + ['crypto-okay',
                                                                                                  'opp-1400']
for missing in variants:
    case = work / (missing or 'good').replace(',', '-')
    case.mkdir()
    dtb = case / name
    shutil.copyfile(good, dtb)
    if missing == 'wrong-node':
        subprocess.run(['fdtput', '-d', str(dtb), node, 'eee-broken-100tx'], check=True)
        subprocess.run(['fdtput', str(dtb), '/', 'eee-broken-100tx'], check=True)
    elif missing == 'opp-1400':
        subprocess.run(['fdtput', '-r', str(dtb), '/opp-table/opp-1400000000'], check=True)
    elif missing == 'crypto-okay':
        subprocess.run(['fdtput', '-t', 's', str(dtb), '/bus@f0000/crypto@40900000', 'status', 'okay'], check=True)
    elif missing == 'rx-dma-bus-priority=0':
        subprocess.run(['fdtput', '-t', 'u', str(dtb), cpsw, 'ti,rx-dma-bus-priority', '0'], check=True)
    elif missing == 'tx-dma-channels=8':
        subprocess.run(['fdtput', '-t', 'u', str(dtb), cpsw, 'ti,tx-dma-channels', '8'], check=True)
    elif missing in strict:
        subprocess.run(['fdtput', '-d', str(dtb), cpsw, missing], check=True)
    elif missing:
        subprocess.run(['fdtput', '-d', str(dtb), node, missing], check=True)
    # Run ab_inputs from the actual builder, with only kernelrelease stubbed.
    (case / 'kernel/arch/arm64/boot').mkdir(parents=True)
    (case / 'kernel/arch/arm64/boot/Image.gz').write_bytes(b'fixture')
    (case / 'modules/lib/modules/test').mkdir(parents=True)
    (case / 'rootfs.tar.gz').write_bytes(b'fixture')
    # the SK-AM62B-P1's trees, which ab_inputs also requires: stand-ins here
    (case / 'sk').mkdir()
    for sk in sk_dtbs:
        shutil.copyfile(sk_standin, case / 'sk' / f'{sk}.dtb')
    q = shlex.quote
    script = definitions + f'''
SK_OUTDIR={q(str(case / 'sk'))}
KSRC={q(str(case / 'kernel'))}
STAGE={q(str(case / 'modules'))}
OUTDIR={q(str(case))}
KERNEL_DTBS=${{DTB_ETHCAP_NAME}}
M() {{ echo test; }}
ab_inputs {q(str(case / 'rootfs.tar.gz'))}
'''
    # $0 is the builder, so the HERE it derives is the BSP wherever this runs.
    result = subprocess.run(['bash', '-c', script, str(builder)], text=True, capture_output=True)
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
        packaged = dst / 'packaged'
        shim = f'''
HERE={q(str(root))}
DTB_ETHCAP_NAME=k3-am62-pocketbeagle2-ethcap
KERNEL_DTBS=$DTB_ETHCAP_NAME
SK_DTBS={q(' '.join(sk_dtbs))}
DTB_STOCK=k3-am62-pocketbeagle2
{slot_dtbs_fn}
ab_slot_tree() {{ cp {q(str(good))} "$1/boot/$DTB_ETHCAP_NAME.dtb"; for d in $SK_DTBS; do cp {q(str(sk_standin))} "$1/boot/$d.dtb"; done; }}
chown() {{ :; }}
tar() {{ touch {q(str(packaged))}; }}
mke2fs() {{ touch {q(str(packaged))}; }}
'''
        args = [str(dst), 'test', 'unused']
        if overlay_arg == 5:
            args.append('1')
        args.append(str(dst / 'overlay'))
        result = subprocess.run(['bash', '-c', shim + body, str(builder), *args],
                                text=True, capture_output=True)
        print(action, 'overlay', missing or 'good', 'rc', result.returncode, result.stderr.strip())
        if packaged.exists() != (missing is None) or (missing is None and result.returncode):
            failures.append(f'{action} overlay: {missing or "good"}')
assert not failures, failures
print('PASS compiled DTB properties, PHY identity, strict TX DMA properties, DMA bus levels, security accelerator disabled, 1.4 GHz OPP, input and final overlay gates')
