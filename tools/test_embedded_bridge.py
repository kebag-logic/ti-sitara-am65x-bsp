#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The embedded AVB bridge's build option and the SK's two-port device tree.

Usage: python3 tools/test_embedded_bridge.py KERNEL_DIR NEWDIR

KERNEL_DIR is a Linux tree: its device tree sources and binding headers are
read, nothing is built in it or written to it. NEWDIR must not exist; the
fixtures and the compiled trees stay there. Needs cpp, dtc, fdtget and fdtput.

1. Off by default. With EMBEDDED_BRIDGE unset, empty or 0, every step of
   scripts/lib/embedded-bridge.sh runs nothing and leaves the kernel tree as
   it was, and no list of release trees names the bridge tree. Any other
   value but 1 stops the build.
2. On. With EMBEDDED_BRIDGE=1 the steps apply the tree once, merge the switch
   mode fragment, and build and check the tree; a wrong tree stops the build.
3. The compiled tree passes res/tdm8-sk/check-embedded-bridge-dtb.sh. The
   end-station tree fails it, and so does each planted fault, for its own reason.
4. Outside its Ethernet nodes the bridge tree is the end-station tree: the two
   differ in the properties listed in EXPECTED and nowhere else.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / 'res/tdm8-sk'
CHECK = SK / 'check-embedded-bridge-dtb.sh'
FRAGMENT = 'res/kl-embedded-bridge.config'
SWITCHDEV = 'CONFIG_TI_K3_AM65_CPSW_SWITCHDEV'
STEPS = ['bridge_dts', 'bridge_config_merge', 'bridge_config_check', 'bridge_dtb']
CPSW = '/bus@f0000/ethernet@8000000'
PORT1 = CPSW + '/ethernet-ports/port@1'
PHY0 = CPSW + '/mdio@f00/ethernet-phy@0'
PHY1 = CPSW + '/mdio@f00/ethernet-phy@1'
# Every property in which the bridge tree may differ from the end-station tree.
EXPECTED = {
    '/': {'model'},
    '/aliases': {'ethernet1'},
    CPSW: {'pinctrl-0', 'kebag-logic,switch-mode'},
    PORT1: {'status', 'ti,syscon-efuse'},
    PHY0: {'status', 'compatible', 'kebag-logic,boot-training', 'eee-broken-100tx', 'eee-broken-1000t'},
}
# The steps as build-tdm8-uac2-pb2.sh runs them, its own functions recorded.
HARNESS = r'''
set -e
HERE=$1; KSRC=$2; SK_OUTDIR=$3; LOG=$4; BUILT=$5
shift 5
M() {
	echo "M $*" >> "$LOG"
	cp "$BUILT" "$KSRC/arch/arm64/boot/dts/$1"
}
config_merge() { echo "config_merge ${1#"$HERE"/}" >> "$LOG"; }
config_require() { echo "config_require $*" >> "$LOG"; }
. "$HERE/scripts/lib/embedded-bridge.sh"
for step; do "$step"; done
'''

failures = []


def check(condition, message):
    print(('PASS ' if condition else 'FAIL ') + message)
    if not condition:
        failures.append(message)


def conf(board, key):
    return subprocess.run(['sh', str(ROOT / 'tools/board-conf.sh'), board, key],
                          check=True, text=True, capture_output=True).stdout.strip()


def tree_hash(top):
    """One hash over every file's path and bytes below TOP."""
    digest = hashlib.sha256()
    for path in sorted(p for p in top.rglob('*') if p.is_file()):
        digest.update(str(path.relative_to(top)).encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def compile_tree(kernel, name, work):
    """NAME.dts of res/tdm8-sk as a blob and as sorted source, with the kernel's includes."""
    dts = kernel / 'arch/arm64/boot/dts'
    source = work / f'{name}.pp.dts'
    with source.open('w') as out:
        subprocess.run(['cpp', '-nostdinc', '-undef', '-D__DTS__', '-x', 'assembler-with-cpp', '-P',
                        f'-I{kernel}/include', f'-I{dts}', f'-I{dts}/ti', str(SK / f'{name}.dts')],
                       check=True, stdout=out)
    blob, text = work / f'{name}.dtb', work / f'{name}.sorted.dts'
    subprocess.run(['dtc', '-q', '-I', 'dts', '-O', 'dtb', '-o', str(blob), str(source)], check=True)
    subprocess.run(['dtc', '-q', '-s', '-I', 'dts', '-O', 'dts', '-o', str(text), str(source)], check=True)
    return blob, text


def properties(text):
    """{node path: {property: value}} of dtc's source output, references by label."""
    nodes, stack = {}, []
    for line in text.read_text().splitlines():
        line = line.strip()
        if line.endswith('{'):
            stack.append(line[:-1].split()[-1])
            nodes['/' + '/'.join(stack[1:])] = {}
        elif line == '};':
            stack.pop()
        elif line.endswith(';') and stack:
            name, _, value = line[:-1].partition(' = ')
            nodes['/' + '/'.join(stack[1:])][name] = value
    return nodes


def differences(bridge, station):
    """{node path: properties} that differ; a phandle is dtc's own numbering of a referenced node."""
    found = {}
    for path in sorted(set(bridge) | set(station)):
        a, b = bridge.get(path), station.get(path)
        if a is None or b is None:
            found[path] = {'(node)'}
            continue
        names = {n for n in set(a) | set(b) if n != 'phandle' and a.get(n, None) != b.get(n, None)}
        if names:
            found[path] = names
    return found


def steps(work, value, kernel, built, names=None, log='steps.log'):
    """Run the steps with EMBEDDED_BRIDGE=VALUE (None: unset); (exit status, stderr, recorded calls)."""
    env = {'PATH': os.environ['PATH']}
    if value is not None:
        env['EMBEDDED_BRIDGE'] = value
    record = work / log
    record.write_text('')
    result = subprocess.run(['bash', '-c', HARNESS, 'steps', str(ROOT), str(kernel), str(work / 'sk-out'),
                             str(record), str(built)] + (names or STEPS),
                            env=env, text=True, capture_output=True)
    return result.returncode, result.stderr, record.read_text() if record.exists() else ''


def fake_kernel(top):
    """A kernel tree as far as the apply scripts look: the two Makefiles and mainline's SK tree."""
    ti = top / 'arch/arm64/boot/dts/ti'
    ti.mkdir(parents=True)
    (top / 'Makefile').write_text('# fixture\n')
    (ti / 'Makefile').write_text('dtb-$(CONFIG_ARCH_K3) += k3-am625-sk.dtb\n')
    (ti / 'k3-am625-sk.dts').write_text('/dts-v1/;\n/ { };\n')
    return ti


def fault(blob, work, name, expect, *fdtput, extra=()):
    """A copy of BLOB with one property changed; the checker must refuse it for the reason EXPECT."""
    copy = work / f'fault-{len(list(work.glob("fault-*.dtb")))}.dtb'
    shutil.copyfile(blob, copy)
    for args in (fdtput, *extra):
        subprocess.run(['fdtput', *args[:-1], str(copy), *args[-1]], check=True)
    result = subprocess.run(['sh', str(CHECK), str(copy)], text=True, capture_output=True)
    check(result.returncode != 0 and f'embedded bridge DTB policy: {copy}: {expect}' in result.stderr,
          f'the checker refuses the tree with {name}')


def main():
    kernel, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    work.mkdir(parents=True)
    bridge_name, station_name = conf('sk', 'DTB_BRIDGE_NAME'), conf('sk', 'DTB_USB_NAME')
    bridge_blob, bridge_text = compile_tree(kernel, bridge_name, work)
    station_blob, station_text = compile_tree(kernel, station_name, work)

    # 1. off by default
    for board in ('sk', 'pb2'):
        check(bridge_name not in conf(board, 'KERNEL_DTBS').split(), f"{board}.conf's KERNEL_DTBS does not name the bridge tree")
    check(bridge_name not in (SK / 'apply-tdm8-sk-dts.sh').read_text(), "the SK's release trees are applied without the bridge tree")
    for fragment in ('res/kl-tdm8-uac2.config', 'res/kl-pb2-am62.config'):
        check(SWITCHDEV not in (ROOT / fragment).read_text(), f'{fragment} does not set the switch mode')
    ti = fake_kernel(work / 'kernel-off')
    before = tree_hash(work / 'kernel-off')
    for value in (None, '', '0'):
        status, _, calls = steps(work, value, work / 'kernel-off', bridge_blob)
        check(status == 0 and not calls and tree_hash(work / 'kernel-off') == before and not (work / 'sk-out').exists(),
              f'EMBEDDED_BRIDGE {"unset" if value is None else repr(value)}: every step is a no-op')
    for value in ('yes', 'true', '2', '01'):
        status, stderr, calls = steps(work, value, work / 'kernel-off', bridge_blob)
        check(status != 0 and 'not 0 or 1' in stderr and not calls and tree_hash(work / 'kernel-off') == before,
              f'EMBEDDED_BRIDGE={value} stops the build')

    # 2. on
    ti = fake_kernel(work / 'kernel-on')
    status, stderr, _ = steps(work, '1', work / 'kernel-on', bridge_blob, ['bridge_dts'])
    check(status != 0 and 'apply-tdm8-sk-dts.sh first' in stderr, "the bridge tree is refused before the SK's own trees")
    subprocess.run(['sh', str(SK / 'apply-tdm8-sk-dts.sh'), str(work / 'kernel-on')], check=True, capture_output=True)
    registration = f'dtb-$(CONFIG_ARCH_K3) += {bridge_name}.dtb'
    for run in ('first', 'second'):
        status, _, calls = steps(work, '1', work / 'kernel-on', bridge_blob, STEPS[:3])
        check(status == 0 and (ti / f'{bridge_name}.dts').read_bytes() == (SK / f'{bridge_name}.dts').read_bytes()
              and (ti / 'Makefile').read_text().splitlines().count(registration) == 1,
              f'{run} run: the tree is in the kernel source and registered once')
    check(f'config_merge {FRAGMENT}\n' in calls and f'config_require y must be =y (embedded bridge) {SWITCHDEV} ' in calls,
          'the switch mode fragment is merged and required')
    check(f'{SWITCHDEV}=y' in (ROOT / FRAGMENT).read_text().splitlines(), 'the fragment sets the switch mode')
    status, _, calls = steps(work, '1', work / 'kernel-on', bridge_blob, ['bridge_dtb'])
    built = work / 'sk-out' / f'{bridge_name}.dtb'
    check(status == 0 and calls == f'M ti/{bridge_name}.dtb\n' and built.read_bytes() == bridge_blob.read_bytes(),
          "the tree is built into the SK's folder and passes its check")
    status, stderr, _ = steps(work, '1', work / 'kernel-on', station_blob, ['bridge_dtb'])
    check(status != 0 and 'embedded bridge DTB policy' in stderr, 'a tree that fails its check stops the build')

    # 3. the checker
    result = subprocess.run(['sh', str(CHECK), str(bridge_blob)], text=True, capture_output=True)
    check(result.returncode == 0, 'the compiled bridge tree passes its check')
    result = subprocess.run(['sh', str(CHECK), str(station_blob)], text=True, capture_output=True)
    check(result.returncode != 0 and 'port 1 is not enabled' in result.stderr, 'the end-station tree fails it: port 1 is off')
    link = 'the PHY at MDIO address {} fails the link policy'
    fault(bridge_blob, work, 'port 1 disabled', 'CPSW port 1 is not enabled', '-t', 's', [PORT1, 'status', 'disabled'])
    fault(bridge_blob, work, 'port 1 missing', 'CPSW port 1 is not enabled', '-r', [PORT1])
    for node in (CPSW, CPSW + '/mdio@f00', CPSW + '/ethernet-ports'):
        fault(bridge_blob, work, f'{node} disabled', f'{node} is not enabled',
              '-t', 's', [node, 'status', 'disabled'])
    fault(bridge_blob, work, 'swapped PHY addresses', f'{PHY0} has the wrong reg',
          '-t', 'x', [PHY0, 'reg', '1'], extra=[('-t', 'x', [PHY1, 'reg', '0'])])
    fault(bridge_blob, work, 'wrong port address', f'{PORT1} has the wrong reg',
          '-t', 'x', [PORT1, 'reg', '2'])
    other_phy = subprocess.check_output(['fdtget', '-t', 'x', str(bridge_blob), PHY1, 'phandle'], text=True).strip()
    first_phy = subprocess.check_output(['fdtget', '-t', 'x', str(bridge_blob), PHY0, 'phandle'], text=True).strip()
    fault(bridge_blob, work, 'swapped PHY handles', 'port 1 has the wrong PHY',
          '-t', 'x', [PORT1, 'phy-handle', other_phy],
          extra=[('-t', 'x', [CPSW + '/ethernet-ports/port@2', 'phy-handle', first_phy])])
    pin = subprocess.check_output(['fdtget', '-t', 'x', str(bridge_blob), CPSW, 'pinctrl-0'], text=True).split()[0]
    fault(bridge_blob, work, 'duplicated pin group', f'{CPSW}: pinctrl-0 does not name both RGMII groups',
          '-t', 'x', [CPSW, 'pinctrl-0', pin, pin])
    (ti / 'Makefile').write_text('# no registration anchor\n')
    status, stderr, _ = steps(work, '1', work / 'kernel-on', bridge_blob, ['bridge_dts'])
    check(status != 0 and 'registration anchor' in stderr, 'missing SK registration fails the apply phase')
    fault(bridge_blob, work, 'the RGMII1 PHY disabled', 'the PHY at MDIO address 0 is not enabled',
          '-t', 's', [PHY0, 'status', 'disabled'])
    fault(bridge_blob, work, 'EEE allowed on the RGMII1 PHY', link.format(0), '-d', [PHY0, 'eee-broken-1000t'])
    fault(bridge_blob, work, 'EEE allowed on the RGMII2 PHY', link.format(1), '-d', [PHY1, 'eee-broken-100tx'])
    fault(bridge_blob, work, 'no boot training on the RGMII1 PHY', 'the PHY at MDIO address 0 lacks kebag-logic,boot-training',
          '-d', [PHY0, 'kebag-logic,boot-training'])
    fault(bridge_blob, work, 'no switch mode', f'{CPSW} lacks kebag-logic,switch-mode', '-d', [CPSW, 'kebag-logic,switch-mode'])
    fault(bridge_blob, work, "one port's pins only", f'{CPSW}: pinctrl-0 does not name both RGMII groups',
          '-t', 'x', [CPSW, 'pinctrl-0', '1'])
    fault(bridge_blob, work, 'the eFuse address on both ports', 'CPSW port 1 names the eFuse address too',
          '-t', 'x', [PORT1, 'ti,syscon-efuse', '1', '0'])
    fault(bridge_blob, work, 'no eFuse address on port 2', 'CPSW port 2 lacks the eFuse address',
          '-d', [CPSW + '/ethernet-ports/port@2', 'ti,syscon-efuse'])
    fault(bridge_blob, work, 'no strict DMA priority', link.format(0), '-d', [CPSW, 'ti,tx-dma-strict-priority'])
    fault(bridge_blob, work, 'the security accelerator enabled', link.format(0),
          '-t', 's', ['/bus@f0000/crypto@40900000', 'status', 'okay'])

    # 4. the end station's tree, outside the Ethernet nodes
    found = differences(properties(bridge_text), properties(station_text))
    check(found == EXPECTED, 'the bridge tree differs from the end-station tree in the listed properties only')
    if found != EXPECTED:
        for path in sorted(set(found) | set(EXPECTED)):
            if found.get(path) != EXPECTED.get(path):
                print(f'  {path}: differs in {sorted(found.get(path, []))}, listed {sorted(EXPECTED.get(path, []))}')

    print(f'embedded bridge build option: {"FAIL" if failures else "OK"} ({len(failures)} failures)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
