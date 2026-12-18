#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fixtures for owner-only NTP, honest priority readback and strict-priority (Q8) readiness.
Retain fixtures; no board and no host clock adjustment.
"""
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

root = Path(__file__).resolve().parents[2]
kit = root / 'validation/pb2-tsn'
overlay = root / 'br2-external/board/bb-pocketbeagle2/rootfs-overlay'
tmp = Path(tempfile.mkdtemp(prefix='board-findings-'))
bin = tmp / 'bin'; bin.mkdir()
env = dict(os.environ, PATH=str(bin) + ':' + os.environ['PATH'], AVB_ENV='/dev/null')

def script(name, text):
    p = bin / name; p.write_text('#!/bin/sh\n' + text + '\n'); p.chmod(0o755)

def run(path, *args, want=0):
    p = sp.run(['sh', str(path), *map(str, args)], env=env, text=True, capture_output=True)
    assert p.returncode == want, (path, args, p.returncode, p.stdout[-2000:], p.stderr)
    return p.stdout

# No peer means no daemon. Explicit peers become individual -p arguments;
# lowest scheduler policy is installed before exec, never ntpd -N or -S.
cfg = tmp / 'local.env'; argv = tmp / 'ntp-argv'
env.update(NTP_ENV=str(cfg), NTP_PIDFILE=str(tmp / 'ntp.pid'))
script('start-stop-daemon', f'''printf "%s\\n" "$@" > "{argv}"
python3 -c 'import os; assert os.sched_getscheduler(0)==os.SCHED_IDLE; assert os.getpriority(os.PRIO_PROCESS,0)==19' ''')
ntp = overlay / 'etc/init.d/S49ntp'
assert 'off' in run(ntp, 'start') and not argv.exists()
cfg.write_text('NTP_SERVERS="192.0.2.1 ntp.owner.invalid"\n')
run(ntp, 'start')
args = argv.read_text().splitlines()
assert args[-6:] == ['ntpd', '-n', '-p', '192.0.2.1', '-p', 'ntp.owner.invalid']
assert '-N' not in args and '-S' not in args
cfg.write_text('NTP_SERVERS="-N"\n'); run(ntp, 'start', want=1)
print('PASS NTP disabled/default, owner peers, SCHED_IDLE/nice19, argument refusal')

# The supported iproute2 channel-mode readback replaces the absent marker.
sample = tmp / 'prio'; shutil.copytree(kit / 'samples/prio-q8-pass', sample)
qdisc = sample / 'qdisc.txt'; original = qdisc.read_text()
qdisc.write_text(original.replace(' offloaded', '').replace('\nqdisc cbs', '\n mode:channel\nqdisc cbs'))
napi = sample / 'napi.txt'; orig_napi = napi.read_text()
lines = []
for line in orig_napi.splitlines():
    if line.startswith('irq '):
        parts = line.split(); parts[7] = 'unavailable'; line = ' '.join(parts) + ' chip MSI-INTA'
    lines.append(line)
napi.write_text('\n'.join(lines) + '\n')
run(kit / 'check-prio.sh', '--files', sample)
qdisc.write_text(original.replace(' offloaded', '')); run(kit / 'check-prio.sh', '--files', sample, want=1)
qdisc.write_text(original)
napi.write_text(napi.read_text().replace('chip MSI-INTA', 'chip GIC')); run(kit / 'check-prio.sh', '--files', sample, want=1)
napi.write_text(orig_napi.replace('cpu 2', 'cpu 0')); run(kit / 'check-prio.sh', '--files', sample, want=1)
print('PASS mqprio hardware evidence, INTA-only unavailable masks, wrong NAPI rejected')
# Class A's TX thread alone at AVB_NAPI_A_TX_PRIO when set (71: above milan-talker), its RX flow's at AVB_NAPI_PRIO;
# empty, as shipped, both at AVB_NAPI_PRIO.
napi.write_text(orig_napi.replace('tx 3 pid 613 policy 1 prio 68 ', 'tx 3 pid 613 policy 1 prio 71 '))
assert napi.read_text() != orig_napi
run(kit / 'check-prio.sh', '--files', sample, want=1)
env['AVB_NAPI_A_TX_PRIO'] = '71'
run(kit / 'check-prio.sh', '--files', sample)
napi.write_text(orig_napi); run(kit / 'check-prio.sh', '--files', sample, want=1)
env['AVB_NAPI_A_TX_PRIO'] = ''
run(kit / 'check-prio.sh', '--files', sample)
del env['AVB_NAPI_A_TX_PRIO']
run(kit / 'check-prio.sh', '--files', sample)
print('PASS class A TX NAPI at AVB_NAPI_A_TX_PRIO alone (71 wrong without it, 68 wrong with it, empty is 68)')

# Exercise the producer of IRQ rows, including the formerly empty column.
proc = tmp / 'proc'; proc.mkdir(); sysfs = tmp / 'sys'; sysfs.mkdir()
(proc / 'interrupts').write_text('165: 3 0 0 0 MSI-INTA 1 Edge 8000000.ethernet-tx0\n')
irq = proc / 'irq/165'; irq.mkdir(parents=True)
(irq / 'smp_affinity_list').write_text('0\n'); (irq / 'effective_affinity_list').write_text('\n')
chip = sysfs / 'kernel/irq/165'; chip.mkdir(parents=True); (chip / 'chip_name').write_text('MSI-INTA\n')
env.update(AVB_PROC=str(proc), AVB_SYSFS=str(sysfs), AVB_NAPI_LIST='true')
# The fixture has no NAPI queue and no usb0: readback prints its rows, then
# fails on what it cannot resolve.
out = run(overlay / 'usr/sbin/avb-irq.sh', 'readback', want=1)
assert 'requested 0 effective unavailable threads none chip MSI-INTA' in out
assert 'unresolved: eth0 has no RX or TX queue in sysfs' in out, out
print('PASS empty IRQ mask retains field positions and actual chip provenance')

# Delayed reservation causes polling; zero CIR or mismatch cannot pass,
# regardless of elapsed time. The fixture completes without a fixed delay.
carrier = sysfs / 'class/net/eth0'; carrier.mkdir(parents=True); (carrier / 'carrier').write_text('1\n')
count = tmp / 'poll-count'; count.write_text('0')
script('milan-dp', f'''n=$(cat '{count}'); n=$((n+1)); echo "$n" > '{count}'
echo link_up=1; echo maap_valid=1
if [ "$n" -lt 3 ]; then echo idle_slope_bps=0; else echo idle_slope_bps=59648000; fi''')
script('tc', "echo 'qdisc cbs 8001: parent 100:4 idleslope 59648 offload 1'")
raw = tmp / 'registers.bin'
import struct
words = (kit / 'samples/prio-q8-pass/registers.txt').read_text().split()
raw.write_bytes(struct.pack('<' + 'I'*len(words), *map(int, words)))
script('ethtool', f"cat '{raw}'")
ready = tmp / 'ready'; run(kit / 'wait-q8-ready.sh', 'eth0', ready, 2)
assert 'ready=no' in (ready / 'readiness.txt').read_text()
assert (ready / 'readiness.txt').read_text().splitlines()[-1].endswith('ready=yes')
script('tc', "echo 'qdisc cbs 8001: parent 100:4 idleslope 0 offload 1'")
run(kit / 'wait-q8-ready.sh', 'eth0', tmp / 'timeout', 0, want=1)
script('tc', "echo 'qdisc cbs 8001: parent 100:4 idleslope 59648 offload 1'")
raw.write_bytes(b'')
run(kit / 'wait-q8-ready.sh', 'eth0', tmp / 'bad-registers', 0, want=1)
print(f'PASS reservation/qdisc/CIR readiness, timeout and missing hardware rejected; fixtures {tmp}')
