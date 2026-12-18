#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""avb-management.sh with the real avb-irq.sh and avb-cgroup.sh behind it, on
procfs, sysfs and cgroup2 trees of their own (Q8: 8 RX flows, 8 TX channels):

- setup on the tree as 3.96.11's kernel leaves it (every TX NAPI thread
  "napi/eth0-0", milan-napi naming no TX queue's NAPI) fails closed: exit
  non-zero, the unresolved queues and threads on stderr, no thread's policy,
  priority or nice touched, no cgroup weight changed, no bulk group made
  (3.96.11's setup exited 1 silently after it had made bulk);
- setup on the tree of the TX NAPI ID patch (each TX queue names its NAPI)
  puts exactly the best effort's threads, found by queue (RX 0 1 3, TX 0 2 3),
  at SCHED_OTHER nice 19 (renice 19, absolute) and every other at its
  SCHED_FIFO tier, sessions at cpu.weight 100, bulk at 10 on every CPU;
- setup on four TX channels with the eight-channel profile fails closed
  before any thread or group is touched;
- the shipped profile, the strict layout (avb.env's NAPI keys): setup on four
  TX channels puts the best effort's RX flows (0 1 3) at SCHED_OTHER nice 19,
  the shared TX channel 0 at SCHED_FIFO 38 and every other at its tier; on
  eight TX channels it fails closed, nothing touched;
- setup with AVB_CGROUPS=no places the NAPI threads but says the groups are
  not made and exits non-zero; exec without a bulk group says so;
- check runs avb-irq.sh napi-verify and avb-cgroup.sh check, and fails when
  either does;
- exec moves itself into bulk at SCHED_OTHER nice 19 before the command.
"""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
sbin = root / 'br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin'
script = sbin / 'avb-management.sh'
tmp = Path(tempfile.mkdtemp(prefix='cpu0-management-'))


def tree(tx_rows, ntx=8):
    """the board before setup: cgroups as S51cgroups leaves them on 3.96.11, every NAPI thread time-shared"""
    for sub in ('cg', 'proc', 'sys'):
        subprocess.run(['rm', '-rf', str(tmp/sub)], check=True)
    cg, proc, sys_ = tmp/'cg', tmp/'proc', tmp/'sys'
    (cg/'sessions').mkdir(parents=True)
    (cg/'system').mkdir()
    (cg/'cgroup.subtree_control').write_text('cpuset cpu memory pids\n')
    (cg/'cpuset.cpus.effective').write_text('0-3\n')
    (cg/'cpuset.mems.effective').write_text('0\n')
    (cg/'sessions/cpu.weight').write_text('20\n')
    proc.mkdir()
    (proc/'mounts').write_text(f'cgroup2 {cg} cgroup2 rw,nsdelegate 0 0\n')
    (proc/'meminfo').write_text('MemTotal:         491520 kB\n')
    (sys_/'class/net/eth0').mkdir(parents=True)
    (sys_/'class/net/eth0/threaded').write_text('1\n')
    rows = []
    for kind, base in (('rx', 600), ('tx', 700)):
        for q in range(8):
            if kind == 'tx' and q >= ntx:
                continue
            (sys_/f'class/net/eth0/queues/{kind}-{q}').mkdir(parents=True)
            pid = base + (q * 3) % 8
            d = proc/str(pid)
            d.mkdir()
            napi_id = (519 if kind == 'rx' else 527) + q
            (d/'comm').write_text(f'napi/eth0-{napi_id if kind == "rx" or tx_rows else 0}\n')
            (d/'stat').write_text(f'{pid} (napi) S ' + ' '.join(['0'] * 49) + '\n')
            (d/'status').write_text('Cpus_allowed_list:\t0-3\n')
            (d/'cgroup').write_text('0::/\n')
            if kind == 'rx' or tx_rows:
                rows.append(f'{kind} {q} napi {napi_id} pid {pid}')
    (tmp/'rows').write_text('\n'.join(rows) + '\n')
    for f in ('calls', 'syslog'):
        (tmp/f).write_text('')


(tmp/'napi').write_text(f'#!/bin/sh\ncat "{tmp}/rows"\n')
for name in ('chrt', 'renice', 'taskset', 'logger'):
    (tmp/name).write_text(f'#!/bin/sh\nprintf "%s %s\\n" {name} "$*" >> "{tmp}/calls"\n')
# chrt, renice and taskset also change the thread in the fake proc as the real
# tools do (avb-irq.sh napi reads each thread back): stat's fields 40
# (rt_priority), 41 (policy) and 19 (nice), status's Cpus_allowed_list
FAKE_STATE = {
    'chrt': """case "$1" in -f) pol=1 ;; -o) pol=0 ;; *) exit 0 ;; esac
f="@P@/$4/stat"; [ -f "$f" ] || exit 0
s=$(awk -v p="$3" -v pol="$pol" '{ $40 = p; $41 = pol; print }' "$f") && printf '%s\\n' "$s" > "$f"
""",
    'renice': """f="@P@/$3/stat"; [ -f "$f" ] || exit 0
s=$(awk -v n="$1" '{ $19 = n; print }' "$f") && printf '%s\\n' "$s" > "$f"
""",
    'taskset': """[ -d "@P@/$3" ] || exit 0
printf 'Cpus_allowed_list:\\t%s\\n' "$2" > "@P@/$3/status"
""",
}
for name, body in FAKE_STATE.items():
    with (tmp/name).open('a') as f:
        f.write(body.replace('@P@', str(tmp/'proc')))
(tmp/'true').write_text('#!/bin/sh\n')
for name in ('napi', 'chrt', 'renice', 'taskset', 'logger', 'true'):
    (tmp/name).chmod(0o755)
env = dict(os.environ, AVB_ENV=str(tmp/'absent'), AVB_CGROUPFS=str(tmp/'cg'), AVB_PROC=str(tmp/'proc'),
           AVB_SYSFS=str(tmp/'sys'), AVB_CHRT=str(tmp/'chrt'), AVB_RENICE=str(tmp/'renice'),
           AVB_TASKSET=str(tmp/'taskset'), AVB_LOGGER=str(tmp/'logger'), AVB_NAPI_LIST=str(tmp/'napi'),
           AVB_SLEEP=str(tmp/'true'), AVB_IRQ_SH=f'sh {sbin}/avb-irq.sh',
           AVB_CGROUP_SH=f'sh {sbin}/avb-cgroup.sh', AVB_MOUNT=str(tmp/'true'))


def run(*args):
    return subprocess.run(['sh', str(script), *args], env=env, capture_output=True, text=True)


def calls(tool):
    return [line.split(' ', 1)[1] for line in (tmp/'calls').read_text().splitlines() if line.startswith(tool + ' ')]


# 3.96.11's kernel: fail closed, nothing touched, said
tree(tx_rows=False)
r = run('setup')
assert r.returncode != 0, r
assert 'FAIL CLOSED' in r.stderr and 'tx 0: milan-napi names no NAPI for it' in r.stderr, r.stderr
assert 'thread 700 (napi/eth0-0) serves no queue' in r.stderr, r.stderr
assert calls('chrt') == [] and calls('renice') == [] and calls('taskset') == [], (tmp/'calls').read_text()
assert any('daemon.err napi: FAIL CLOSED' in c for c in calls('logger')), calls('logger')
assert (tmp/'cg/sessions/cpu.weight').read_text().strip() == '20'
assert not (tmp/'cg/bulk').exists()
print('PASS setup on 3.96.11\'s tree (TX threads all napi/eth0-0, no TX row): fails closed, said on stderr and '
      'daemon.err, no thread, weight or group touched')

# the TX NAPI ID patch: arm B by queue
tree(tx_rows=True)
r = run('setup')
assert r.returncode == 0, r
be = {('rx', 0), ('rx', 1), ('rx', 3), ('tx', 0), ('tx', 2), ('tx', 3)}
pid_of = {(k, q): (600 if k == 'rx' else 700) + (q * 3) % 8 for k in ('rx', 'tx') for q in range(8)}
want_other = sorted(f'-o -p 0 {pid_of[x]}' for x in be)
assert sorted(c for c in calls('chrt') if c.startswith('-o')) == want_other, calls('chrt')
assert sorted(calls('renice')) == sorted(f'19 -p {pid_of[x]}' for x in be), calls('renice')
fifo = {c.split()[3]: int(c.split()[2]) for c in calls('chrt') if c.startswith('-f')}
want_fifo = {('rx', 2): 68, ('tx', 7): 68, ('rx', 5): 66, ('tx', 6): 66, ('rx', 6): 58, ('tx', 5): 58,
             ('rx', 4): 39, ('tx', 4): 39, ('rx', 7): 2, ('tx', 1): 2}
assert fifo == {str(pid_of[k]): v for k, v in want_fifo.items()}, fifo
assert (tmp/'cg/sessions/cpu.weight').read_text().strip() == '100'
assert (tmp/'cg/bulk/cpu.weight').read_text().strip() == '10'
assert (tmp/'cg/bulk/cpuset.cpus').read_text().strip() == '0-3'
print('PASS setup on the TX NAPI ID patch\'s tree: the best effort (RX 0 1 3, TX 0 2 3) by queue at SCHED_OTHER nice 19, '
      'protocols at their tiers, sessions 100, bulk 10 on CPUs 0-3')

# four TX channels under the eight-channel profile: nothing touched
tree(tx_rows=True, ntx=4)
r = run('setup')
assert r.returncode != 0, r
assert 'eth0 has 8 RX and 4 TX queues in sysfs; the layout is for 8 and 8' in r.stderr, r.stderr
assert calls('chrt') == [] and calls('renice') == [] and calls('taskset') == [], (tmp/'calls').read_text()
assert (tmp/'cg/sessions/cpu.weight').read_text().strip() == '20' and not (tmp/'cg/bulk').exists()
print('PASS setup on four TX channels with the eight-channel profile: fails closed, no thread, weight or group touched')

# the shipped profile: the strict layout, four TX channels, by avb.env's NAPI keys alone
shipped = root / 'br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env'
keys = [line for line in shipped.read_text().splitlines()
        if line.startswith(('AVB_NAPI_', 'AVB_NETCTL_RX_FLOW=', 'AVB_AVDECC_RX_FLOW=', 'AVB_MRP_RX_FLOW=',
                            'AVB_INTERACTIVE_RX_FLOW=', 'AVB_RELAY_PRIO='))]
assert 'AVB_NAPI_TX_QUEUES=4' in keys and 'AVB_NAPI_INTERACTIVE_TX_CHANNEL=-' in keys, keys
(tmp/'strict.env').write_text('\n'.join(keys) + '\n')
env_strict = dict(env, AVB_ENV=str(tmp/'strict.env'))
tree(tx_rows=True, ntx=4)
r = subprocess.run(['sh', str(script), 'setup'], env=env_strict, capture_output=True, text=True)
assert r.returncode == 0, r
be = {('rx', 0), ('rx', 1), ('rx', 3)}
assert sorted(c for c in calls('chrt') if c.startswith('-o')) == sorted(f'-o -p 0 {pid_of[x]}' for x in be), calls('chrt')
assert sorted(calls('renice')) == sorted(f'19 -p {pid_of[x]}' for x in be), calls('renice')
fifo = {c.split()[3]: int(c.split()[2]) for c in calls('chrt') if c.startswith('-f')}
want_fifo = {('rx', 2): 68, ('tx', 3): 68, ('rx', 5): 66, ('tx', 2): 64, ('rx', 6): 58, ('tx', 1): 57,
             ('rx', 4): 39, ('tx', 0): 38, ('rx', 7): 2}
assert fifo == {str(pid_of[k]): v for k, v in want_fifo.items()}, fifo
assert (tmp/'cg/sessions/cpu.weight').read_text().strip() == '100'
print('PASS setup on four TX channels with the shipped strict profile: best effort RX 0 1 3 at SCHED_OTHER nice 19, '
      'class A TX3 68 (AVB_NAPI_A_TX_PRIO empty), RX2 68, gPTP RX5 66 TX2 64, MRP RX6 58 TX1 57, ATDECC RX4 39, shared TX0 38, interactive RX7 2')
tree(tx_rows=True)
r = subprocess.run(['sh', str(script), 'setup'], env=env_strict, capture_output=True, text=True)
assert r.returncode != 0, r
assert 'eth0 has 8 RX and 8 TX queues in sysfs; the layout is for 8 and 4' in r.stderr, r.stderr
assert calls('chrt') == [] and calls('renice') == [] and calls('taskset') == [], (tmp/'calls').read_text()
print('PASS setup on eight TX channels with the shipped strict profile: fails closed, no thread, weight or group touched')

# cgroups off: the NAPI policy applied, the missing groups said, exit non-zero; exec says there is no bulk
tree(tx_rows=True)
(tmp/'off.env').write_text('AVB_CGROUPS=no\n')
env_off = dict(env, AVB_ENV=str(tmp/'off.env'))
r = subprocess.run(['sh', str(script), 'setup'], env=env_off, capture_output=True, text=True)
assert r.returncode != 0 and 'AVB_CGROUPS=no, no groups made' in r.stderr, r
assert 'sessions and bulk not weighted' in r.stderr and 'sessions and bulk weighted;' not in r.stdout, r
assert len(calls('renice')) == 6 and not (tmp/'cg/bulk').exists()
r = subprocess.run(['sh', str(script), 'exec', 'true'], env=env_off, capture_output=True, text=True)
assert r.returncode == 1 and 'no bulk group' in r.stderr and 'AVB_CGROUPS=no' in r.stderr, r
print('PASS setup with AVB_CGROUPS=no: NAPI placed, "no groups made" said, exit non-zero; exec: "no bulk group", exit 1')
tree(tx_rows=True)
assert run('setup').returncode == 0

# check: both read-backs, either failing fails it
(tmp/'irq').write_text(f'#!/bin/sh\necho "irq $*" >> "{tmp}/calls"\nexit "$(cat {tmp}/irq-rc)"\n')
(tmp/'cgs').write_text(f'#!/bin/sh\necho "cgs $*" >> "{tmp}/calls"\nexit "$(cat {tmp}/cgs-rc)"\n')
for name in ('irq', 'cgs'):
    (tmp/name).chmod(0o755)
env.update(AVB_IRQ_SH=str(tmp/'irq'), AVB_CGROUP_SH=str(tmp/'cgs'))
for irq_rc, cgs_rc, want in ((0, 0, 0), (1, 0, 1), (0, 1, 1)):
    (tmp/'irq-rc').write_text(f'{irq_rc}\n')
    (tmp/'cgs-rc').write_text(f'{cgs_rc}\n')
    (tmp/'calls').write_text('')
    r = run('check')
    assert (r.returncode != 0) == bool(want), (irq_rc, cgs_rc, r)
    assert calls('irq') == ['napi-verify'] and calls('cgs') == ['check'], (tmp/'calls').read_text()
print('PASS check: avb-irq.sh napi-verify and avb-cgroup.sh check, failing when either fails')

# exec: into bulk, time-shared at nice 19, then the command
(tmp/'calls').write_text('')
r = run('exec', 'sh', '-c', f'echo ran >> "{tmp}/calls"')
assert r.returncode == 0, r
procs = (tmp/'cg/bulk/cgroup.procs').read_text().split()
assert len(procs) == 1 and procs[0].isdigit(), procs
assert calls('chrt') == [f'-o -p 0 {procs[0]}'] and calls('renice') == [f'19 -p {procs[0]}'], calls('chrt')
assert (tmp/'calls').read_text().splitlines()[-1] == 'ran'
print('PASS exec: into bulk at SCHED_OTHER nice 19, then the command')
print('retained fixture:', tmp)
