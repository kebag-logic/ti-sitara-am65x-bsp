#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The fixed 1.4 GHz in the compiled trees: res/tdm8-pb2/check-cpu-dtb.sh.

Usage: python3 validation/pb2-tsn/test-cpu-dtb.py KERNEL WORKDIR
Compiles the PocketBeagle 2 and SK-AM62B-P1 trees from this repository's
sources against KERNEL's (cpp and dtc, as the kernel's dtbs rule does; the
kernel tree is only read), then: every tree the images boot passes, the
PocketBeagle 2's mainline stock tree (the fallback entry, 1.25 GHz) is refused,
and each fault below, put into a passing blob with fdtput, is refused.
"""
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
kernel = Path(sys.argv[1]).resolve()
work = Path(sys.argv[2]).resolve()
work.mkdir(parents=True)
check = root / 'res/tdm8-pb2/check-cpu-dtb.sh'
ethcap_check = root / 'res/tdm8-pb2/check-ethcap-dtb.sh'
ti = kernel / 'arch/arm64/boot/dts/ti'
src = work / 'src'
src.mkdir()
for f in list((root / 'res/tdm8-pb2').glob('*.dts')) + list((root / 'res/tdm8-pb2').glob('*.dtsi')) + \
        list((root / 'res/tdm8-sk').glob('*.dts')):
    shutil.copyfile(f, src / f.name)


def board_conf(board, key):
    return subprocess.run(['sh', str(root / 'tools/board-conf.sh'), board, key],
                          check=True, text=True, capture_output=True).stdout.split()


def compile_tree(name):
    dts = src / f'{name}.dts'
    if not dts.exists():
        dts = ti / f'{name}.dts'
    pre, out = work / f'{name}.pre.dts', work / f'{name}.dtb'
    subprocess.run(['cpp', '-nostdinc', '-I', str(src), '-I', str(ti), '-I', str(kernel / 'include'),
                    '-I', str(kernel / 'scripts/dtc/include-prefixes'), '-undef', '-D__DTS__',
                    '-x', 'assembler-with-cpp', str(dts), '-o', str(pre)], check=True)
    subprocess.run(['dtc', '-q', '-@', '-I', 'dts', '-O', 'dtb', '-o', str(out), str(pre)], check=True)
    return out


def verdict(dtb, script=check, *args):
    r = subprocess.run(['sh', str(script), str(dtb), *args], text=True, capture_output=True)
    return r.returncode, r.stderr.strip()


failures = []
pb2_stock = board_conf('pb2', 'DTB_STOCK')[0]
trees = {d: 'pb2' for d in board_conf('pb2', 'KERNEL_DTBS')}
trees.update({d: 'sk' for d in board_conf('sk', 'KERNEL_DTBS')})
built = {d: compile_tree(d) for d in trees}
for d, dtb in built.items():
    rc, err = verdict(dtb)
    want = 1 if d == pb2_stock else 0
    print(f'{d}: rc {rc} {err}')
    if rc != want:
        failures.append(f'{d}: rc {rc}, want {want}: {err}')

pb2 = built[board_conf('pb2', 'DTB_ETHCAP_NAME')[0]]
sk = built[board_conf('sk', 'DTB_USB_NAME')[0]]
opp = '/opp-table/opp-1400000000'


def pmic_buck1(dtb):
    """The PocketBeagle 2's VDD_CORE node: the buck1 whose regulator-name is VDD_CORE."""
    def walk(node):
        children = subprocess.run(['fdtget', '-l', str(dtb), node], text=True,
                                  capture_output=True).stdout.split()
        for child in children:
            path = f'{node.rstrip("/")}/{child}'
            if child == 'buck1':
                r = subprocess.run(['fdtget', '-t', 's', str(dtb), path, 'regulator-name'],
                                   text=True, capture_output=True)
                if r.stdout.strip() == 'VDD_CORE':
                    return path
            found = walk(path)
            if found:
                return found
        return None
    found = walk('/')
    if not found:
        raise SystemExit(f'{dtb}: no VDD_CORE buck1 node')
    return found


buck1 = pmic_buck1(pb2)
# (name, blob, fdtput argument lists, the refusal's words)
faults = [
    ('no-opp', pb2, [['-r', opp]], 'no /opp-table/opp-1400000000'),
    ('sk-no-opp', sk, [['-r', opp]], 'no /opp-table/opp-1400000000'),
    ('opp-hz', pb2, [['-t', 'u', opp, 'opp-hz', '0', '1250000000']], 'no /opp-table/opp-1400000000'),
    ('supported-hw', pb2, [['-t', 'u', opp, 'opp-supported-hw', '1', '2']], 'speed grade T'),
    ('disabled', pb2, [['-t', 's', opp, 'status', 'disabled']], 'disabled'),
    ('turbo', sk, [['-t', 'u', opp, 'turbo-mode', '']], 'turbo-mode'),
    ('above', pb2, [['-c', '/opp-table/opp-1600000000'],
                    ['-t', 'u', '/opp-table/opp-1600000000', 'opp-hz', '0', '1600000000']], 'above 1.4 GHz'),
    ('microvolt', pb2, [['-t', 'u', '/opp-table/opp-200000000', 'opp-microvolt', '750000']], 'carries a voltage'),
    ('not-shared', pb2, [['-d', '/opp-table', 'opp-shared']], 'opp-shared'),
    ('cpu-supply', sk, [['-t', 'u', '/cpus/cpu@2', 'cpu-supply', '1']], 'cpu-supply'),
    ('idle-state', pb2, [['-t', 'u', '/cpus/cpu@1', 'cpu-idle-states', '1']], 'cpu-idle-states'),
    ('own-table', pb2, [['-t', 'u', '/cpus/cpu@3', 'operating-points-v2', '1']], 'does not use /opp-table'),
    ('vdd-min', pb2, [['-t', 'u', buck1, 'regulator-min-microvolt', '750000']], 'not fixed at 0.85 V'),
    ('vdd-max', pb2, [['-t', 'u', buck1, 'regulator-max-microvolt', '900000']], 'not fixed at 0.85 V'),
    ('vdd-off', pb2, [['-d', buck1, 'regulator-always-on']], 'not always on'),
    ('vdd-gone', pb2, [['-t', 's', buck1, 'regulator-name', 'BUCK1']], 'regulators named VDD_CORE, not 1'),
    ('sk-vdd-750', sk, 'sk-vdd-750', 'not fixed at 0.85 V'),
    ('other-board', pb2, [['-t', 's', '/', 'compatible', 'ti,am62a7-sk']], 'not a PocketBeagle 2 or SK'),
    # the thermal protection: the lower OPPs, both zones' trips and their CPU cooling maps
    ('no-lower-opps', pb2, [['-r', f'/opp-table/opp-{m}000000'] for m in (200, 400, 600, 800, 1000, 1250)],
     'needs the lower OPPs'),
    ('no-1250', sk, [['-r', '/opp-table/opp-1250000000']], 'no /opp-table/opp-1250000000'),
    ('lower-disabled', pb2, [['-t', 's', '/opp-table/opp-800000000', 'status', 'disabled']],
     'opp-800000000 is disabled'),
    ('no-zone', pb2, [['-r', '/thermal-zones/main1-thermal']], 'no /thermal-zones/main1-thermal'),
    ('zone-disabled', sk, [['-t', 's', '/thermal-zones/main0-thermal', 'status', 'disabled']],
     'main0-thermal is disabled'),
    ('no-cooling-maps', pb2, [['-r', '/thermal-zones/main0-thermal/cooling-maps']],
     'main0-thermal: no cooling map binds the passive trip'),
    ('sk-no-cooling-maps', sk, [['-r', '/thermal-zones/main1-thermal/cooling-maps']],
     'main1-thermal: no cooling map binds the passive trip'),
    ('map-three-cpus', pb2, 'map-three-cpus', 'main0-thermal: no cooling map binds the passive trip'),
    ('map-critical', pb2, 'map-critical', 'main1-thermal: no cooling map binds the passive trip'),
    # bound but with no room to cool: limits <0 0> keep the cooler at state 0
    ('map-zero-limits', pb2, 'map-zero-limits', 'main0-thermal: no cooling map binds the passive trip to cpu@0-3 with room'),
    ('sk-map-zero-limits', sk, 'map-zero-limits', 'main0-thermal: no cooling map binds the passive trip to cpu@0-3 with room'),
    ('map-cpu3-zero', pb2, 'map-cpu3-zero', 'main1-thermal: no cooling map binds the passive trip to cpu@0-3 with room'),
    ('map-lower-above', pb2, 'map-lower-above', 'main1-thermal: no cooling map binds the passive trip to cpu@0-3 with room'),
    ('map-cells', pb2, 'map-cells', 'cooling-device has 11 cells, not whole'),
    ('passive-115', pb2, [['-t', 'u', '/thermal-zones/main0-thermal/trips/main0-alert', 'temperature', '115000']],
     'passive trip not at 95 C'),
    ('no-passive', sk, [['-r', '/thermal-zones/main1-thermal/trips/main1-alert'],
                        ['-r', '/thermal-zones/main1-thermal/cooling-maps']], 'main1-thermal: no passive trip'),
    ('critical-120', pb2, [['-t', 'u', '/thermal-zones/main1-thermal/trips/main1-crit', 'temperature', '120000']],
     'critical trip not at 105 C'),
]


def fdt(dtb, *args):
    return subprocess.run(['fdtget', str(dtb), *args], text=True, capture_output=True, check=True).stdout.split()


def map_edit(dtb, name):
    """cpu@3 dropped from main0's map; main1's map moved to the critical trip; limits that forbid cooling."""
    maps = [f'/thermal-zones/{z}-thermal/cooling-maps/map0' for z in ('main0', 'main1')]
    if name == 'map-zero-limits':
        edits = []
        for node in maps:
            cells = fdt(dtb, '-t', 'u', node, 'cooling-device')
            edits.append(['-t', 'u', node, 'cooling-device', *[c for d in cells[0::3] for c in (d, '0', '0')]])
        return edits
    if name in ('map-cpu3-zero', 'map-lower-above', 'map-cells'):
        cells = fdt(dtb, '-t', 'u', maps[1], 'cooling-device')
        if name == 'map-cpu3-zero':
            cells[10:12] = ['0', '0']
        elif name == 'map-lower-above':
            cells[10:12] = ['3', '2']
        else:
            cells = cells[:11]
        return [['-t', 'u', maps[1], 'cooling-device', *cells]]
    if name == 'map-three-cpus':
        node = '/thermal-zones/main0-thermal/cooling-maps/map0'
        cells = fdt(dtb, '-t', 'u', node, 'cooling-device')[:9]
        return [['-t', 'u', node, 'cooling-device', *cells]]
    crit = fdt(dtb, '-t', 'u', '/thermal-zones/main1-thermal/trips/main1-crit', 'phandle')
    return [['-t', 'u', '/thermal-zones/main1-thermal/cooling-maps/map0', 'trip', *crit]]


def put(dtb, edits):
    """fdtput each edit: [-r|-c|-d, node...] or [-t, TYPE, node, property, value...]."""
    for e in edits:
        n = 1 if e[0] in ('-r', '-c', '-d') else 2
        subprocess.run(['fdtput', *e[:n], str(dtb), *e[n:]], check=True)


def sk_vdd_core(uv):
    return [['-c', '/vdd-core'], ['-t', 's', '/vdd-core', 'regulator-name', 'VDD_CORE'],
            ['-t', 'u', '/vdd-core', 'regulator-min-microvolt', str(uv)],
            ['-t', 'u', '/vdd-core', 'regulator-max-microvolt', str(uv)],
            ['-t', 'u', '/vdd-core', 'regulator-always-on', '']]


for name, base, edits, words in faults:
    dtb = work / f'fault-{name}.dtb'
    shutil.copyfile(base, dtb)
    if edits == 'sk-vdd-750':
        edits = sk_vdd_core(750000)
    elif isinstance(edits, str):
        edits = map_edit(dtb, edits)
    put(dtb, edits)
    rc, err = verdict(dtb)
    print(f'fault {name}: rc {rc} {err}')
    if rc == 0 or words not in err:
        failures.append(f'fault {name}: rc {rc}, {err!r} lacks {words!r}')

# limits that leave room to cool pass: <0 1> on every CPU in both zones
dtb = work / 'map-limited.dtb'
shutil.copyfile(pb2, dtb)
for node in [f'/thermal-zones/{z}-thermal/cooling-maps/map0' for z in ('main0', 'main1')]:
    cells = fdt(dtb, '-t', 'u', node, 'cooling-device')
    put(dtb, [['-t', 'u', node, 'cooling-device', *[c for d in cells[0::3] for c in (d, '0', '1')]]])
rc, err = verdict(dtb)
print(f'map-limited: rc {rc} {err}')
if rc != 0:
    failures.append(f'map-limited (limits 0 1) refused: {err}')

# the SK with a VDD_CORE described and fixed at 0.85 V passes
dtb = work / 'sk-vdd-850.dtb'
shutil.copyfile(sk, dtb)
put(dtb, sk_vdd_core(850000))
rc, err = verdict(dtb)
print(f'sk-vdd-850: rc {rc} {err}')
if rc != 0:
    failures.append(f'sk-vdd-850 refused: {err}')

# the ethcap gate every bundle and card runs refuses a tree without the OPP
for name, base, args in [('pb2', pb2, []), ('sk', sk, ['1'])]:
    rc, err = verdict(base, ethcap_check, *args)
    if rc != 0:
        failures.append(f'ethcap gate refused the good {name} tree: {err}')
    rc, err = verdict(work / f'fault-{"no-opp" if name == "pb2" else "sk-no-opp"}.dtb', ethcap_check, *args)
    print(f'ethcap gate {name} no-opp: rc {rc} {err.splitlines()[-1] if err else ""}')
    if rc == 0 or 'CPU policy' not in err:
        failures.append(f'ethcap gate accepted the {name} tree without the 1.4 GHz OPP')

assert not failures, failures
print('PASS 1.4 GHz OPP, the lower OPPs and both zones\' 95 C passive trip mapped to cpu@0-3, shared table, no '
      'cpu-supply or idle state, VDD_CORE fixed at 0.85 V, in every built PocketBeagle 2 and SK tree; stock '
      'fallback and each fault refused')
