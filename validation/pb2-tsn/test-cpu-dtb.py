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
import os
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
     'main0-thermal: cpu@0: no cooling map binds the passive trip to it'),
    ('sk-no-cooling-maps', sk, [['-r', '/thermal-zones/main1-thermal/cooling-maps']],
     'main1-thermal: cpu@0: no cooling map binds the passive trip to it'),
    ('map-three-cpus', pb2, 'map-three-cpus', 'main0-thermal: cpu@3: no cooling map binds the passive trip to it'),
    ('map-critical', pb2, 'map-critical', 'main1-thermal: cpu@0: no cooling map binds the passive trip to it'),
    # bound but with no room to cool: limits <0 0> keep the cooler at state 0
    ('map-zero-limits', pb2, 'map-zero-limits', 'main0-thermal: cpu@0: the passive trip\'s first entry for it, <0 0>, gives no room'),
    ('sk-map-zero-limits', sk, 'map-zero-limits', 'main0-thermal: cpu@0: the passive trip\'s first entry for it, <0 0>, gives no room'),
    ('map-cpu3-zero', pb2, 'map-cpu3-zero', 'main1-thermal: cpu@3: the passive trip\'s first entry for it, <0 0>, gives no room'),
    ('map-lower-above', pb2, 'map-lower-above', 'main1-thermal: cpu@3: the passive trip\'s first entry for it, <3 2>, gives no room'),
    ('map-cells', pb2, 'map-cells', 'cooling-device has 11 cells, not whole'),
    # what Linux binds is the FIRST entry naming the CPU on the trip (thermal_of_cm_lookup): a later good entry
    # does not rescue an earlier <0 0>, in the same map or an earlier one; an upper above max_state (6 cooling
    # steps on grade T) makes Linux refuse the binding
    ('map-first-zero', pb2, 'map-first-zero', 'main0-thermal: cpu@0: the passive trip\'s first entry for it, <0 0>, gives no room'),
    ('sk-map-first-zero', sk, 'map-first-zero', 'main0-thermal: cpu@0: the passive trip\'s first entry for it, <0 0>, gives no room'),
    ('map-earlier-map-zero', pb2, 'map-earlier-map-zero', 'main1-thermal: cpu@0: the passive trip\'s first entry for it, <0 0>, gives no room'),
    ('map-upper-7', pb2, 'map-upper-7', 'main0-thermal: cpu@0: the passive trip\'s first entry for it, <0 7>, has upper 7 above max_state 6'),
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
    if name in ('map-first-zero', 'map-upper-7'):
        # the review's reproductions: <cpu0 0 0> before the original entries; every upper limit 7
        edits = []
        for node in maps:
            cells = fdt(dtb, '-t', 'u', node, 'cooling-device')
            new = [cells[0], '0', '0', *cells] if name == 'map-first-zero' else \
                [c for d in cells[0::3] for c in (d, '0', '7')]
            edits.append(['-t', 'u', node, 'cooling-device', *new])
        return edits
    if name == 'map-earlier-map-zero':
        # main1: a new map1 on the same trip with only <cpu0 0 0>; libfdt adds a subnode before its siblings,
        # so map1 comes first in the tree, and Linux reads it before map0's good entries
        cells = fdt(dtb, '-t', 'u', maps[1], 'cooling-device')
        trip = fdt(dtb, '-t', 'u', maps[1], 'trip')
        m1 = maps[1].replace('map0', 'map1')
        return [['-c', m1], ['-t', 'u', m1, 'trip', *trip], ['-t', 'u', m1, 'cooling-device', cells[0], '0', '0']]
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

# a later <0 0> after the good entry is never read by Linux: it passes
dtb = work / 'map-first-good.dtb'
shutil.copyfile(pb2, dtb)
for node in [f'/thermal-zones/{z}-thermal/cooling-maps/map0' for z in ('main0', 'main1')]:
    cells = fdt(dtb, '-t', 'u', node, 'cooling-device')
    put(dtb, [['-t', 'u', node, 'cooling-device', *cells, cells[0], '0', '0']])
rc, err = verdict(dtb)
print(f'map-first-good: rc {rc} {err}')
if rc != 0:
    failures.append(f'map-first-good (a later <0 0> Linux never reads) refused: {err}')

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

# The update bundle's path (build-tdm8-uac2-pb2.sh): ab_inputs, then a slot assembled by ab_slot_tree, then
# ROOT_OVERLAY, then slot_dtbs, before the slot is signed. The real functions, sourced from the script, run on a
# stand-in kernel (Image.gz, modules) and rootfs; the device trees are this suite's. A stale SK tree must stop
# ab_inputs, and any tree an overlay puts in the slot must stop slot_dtbs; the PB2 stock tree stays exempt.
bp = work / 'bundle-path'
pb2_out, sk_out, ksrc, stage = bp / 'pb2', bp / 'sk', bp / 'ksrc', bp / 'stage'
for d in (pb2_out, sk_out, ksrc / 'arch/arm64/boot', stage / 'lib/modules/7.1.0-test', bp / 'rootfs'):
    d.mkdir(parents=True)
(ksrc / 'arch/arm64/boot/Image.gz').write_text('stand-in\n')
(bp / 'rootfs/hello').write_text('stand-in\n')
subprocess.run(['tar', '-C', str(bp / 'rootfs'), '-czf', str(bp / 'rootfs.tar.gz'), '.'], check=True)
for d, b in trees.items():
    shutil.copyfile(built[d], (pb2_out if b == 'pb2' else sk_out) / f'{d}.dtb')
script = root / 'build-tdm8-uac2-pb2.sh'
harness = r"""
set -e
source <(sed -n '/^cpu_dtbs() {/,/^}/p; /^slot_dtbs() {/,/^}/p; /^ab_inputs() {/,/^}/p; /^ab_slot_tree() {/,/^}/p' "$SCRIPT")
M() { echo 7.1.0-test; }
case "$STEP" in
inputs) ab_inputs "$ROOTTAR" ;;
slot) rm -rf "$SLOT"; mkdir -p "$SLOT"; ab_slot_tree "$SLOT" 7.1.0-test "$ROOTTAR"
	[ -z "$OVERLAY_DTB" ] || cp "$OVERLAY_DTB" "$SLOT/boot/$OVERLAY_AS.dtb"
	slot_dtbs "$SLOT" ;;
esac
"""
env0 = dict(os.environ, SCRIPT=str(script), HERE=str(root), OUTDIR=str(pb2_out), SK_OUTDIR=str(sk_out),
            KSRC=str(ksrc), STAGE=str(stage), ROOTTAR=str(bp / 'rootfs.tar.gz'), SLOT=str(bp / 'slot'),
            KERNEL_DTBS=' '.join(board_conf('pb2', 'KERNEL_DTBS')), SK_DTBS=' '.join(board_conf('sk', 'KERNEL_DTBS')),
            DTB_STOCK=pb2_stock, DTB_ETHCAP_NAME=board_conf('pb2', 'DTB_ETHCAP_NAME')[0], OVERLAY_DTB='', OVERLAY_AS='')


def bundle_step(step, **env):
    r = subprocess.run(['bash', '-c', harness], env=dict(env0, STEP=step, **env), text=True, capture_output=True)
    return r.returncode, (r.stdout + r.stderr).strip()


sk_usb = board_conf('sk', 'DTB_USB_NAME')[0]
sk_other = [d for d in board_conf('sk', 'KERNEL_DTBS') if d != sk_usb][0]
for name, step, setup, env, want_rc, words in (
    ('bundle-good-inputs', 'inputs', None, {}, 0, '7.1.0-test'),
    ('bundle-good-slot', 'slot', None, {}, 0, 'slot DTB gate:'),
    # the review's reproduction: a stale SK USB tree without the 1.4 GHz OPP in the SK output directory
    ('bundle-stale-sk-usb', 'inputs', (sk_out / f'{sk_usb}.dtb', work / 'fault-sk-no-opp.dtb'), {}, 1,
     'no /opp-table/opp-1400000000'),
    # an overlay (ROOT_OVERLAY) replacing an SK tree in the assembled slot
    ('bundle-overlay-sk', 'slot', None, {'OVERLAY_DTB': str(work / 'fault-sk-no-opp.dtb'), 'OVERLAY_AS': sk_other}, 1,
     'no /opp-table/opp-1400000000'),
    # an overlay adding a tree of its own: every *.dtb in the slot is gated
    ('bundle-overlay-extra', 'slot', None, {'OVERLAY_DTB': str(work / 'fault-map-first-zero.dtb'),
                                            'OVERLAY_AS': 'extra-board'}, 1, 'gives no room to cool'),
    # the PB2 stock tree, which stops at 1.25 GHz, stays exempt in the slot
    ('bundle-stock-exempt', 'slot', None, {'OVERLAY_DTB': str(built[pb2_stock]), 'OVERLAY_AS': pb2_stock}, 0,
     'slot DTB gate:'),
):
    saved = None
    if setup:
        saved = setup[0].read_bytes()
        shutil.copyfile(setup[1], setup[0])
    rc, out = bundle_step(step, **env)
    if saved is not None:
        setup[0].write_bytes(saved)
    print(f'{name}: rc {rc} {out.splitlines()[-1] if out else ""}')
    if (rc == 0) != (want_rc == 0) or words not in out:
        failures.append(f'{name}: rc {rc}, want {"0" if want_rc == 0 else "nonzero"} with {words!r}: {out[-600:]!r}')

# both slot assemblies, the bundle's and the A/B card's, run slot_dtbs after ROOT_OVERLAY and before signing
text = script.read_text()
for fn, after, before in (('bundle', 'cp -a "$4"/.', 'version.py" stamp'), ('abcard', 'cp -a "$5"/.', 'mke2fs -q -t ext4 -L rootfs.A')):
    body = text.split(f'\n{fn}() {{', 1)[1].split('\n}\n', 1)[0]
    i = body.find('slot_dtbs "$1/slot"')
    if i < 0 or not body.find(after) < i < body.find(before) or 'export -f ab_slot_tree slot_dtbs' not in body:
        failures.append(f'{fn}(): slot_dtbs not run on the assembled slot between the overlay and {before!r}')

assert not failures, failures
print('PASS 1.4 GHz OPP, the lower OPPs and both zones\' 95 C passive trip mapped to cpu@0-3, shared table, no '
      'cpu-supply or idle state, VDD_CORE fixed at 0.85 V, in every built PocketBeagle 2 and SK tree; stock '
      'fallback and each fault refused')
