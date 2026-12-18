#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run actual avb-irq napi + readback against an eight-channel proc/sys fixture,
avb-irq.sh's own defaults, then against the strict layout's (eight RX flows,
four TX channels) with the shipped avb.env, and with it and
AVB_NAPI_A_TX_PRIO=71. Each NAPI thread is named by
milan-napi's queue rows (TX NAPI IDs from the TX NAPI ID patch); the TX
threads' pids run against their channel order. The best effort is SCHED_OTHER
nice 19; in the strict layout TX channel 0, shared by ATDECC/MAAP and the best
effort, stays SCHED_FIFO 38. The fixtures are retained for inspection (no
deletion).
"""
import os
from pathlib import Path
import subprocess
import tempfile
root=Path(__file__).resolve().parents[2]
script=root/"br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh"
shipped=root/"br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env"
HELPER=r"""#!/usr/bin/env python3
import os,sys
from pathlib import Path
root=Path(os.environ['AVB_PROC'])
name=Path(sys.argv[0]).name
if name=='taskset':
 p=root/sys.argv[3]/'status';p.write_text('Cpus_allowed_list:\t'+sys.argv[2]+'\n')
elif name=='renice':
 # renice NICE -p PID, absolute; "-n" (an increment to BusyBox and POSIX) refused
 if sys.argv[1]=='-n':sys.exit(2)
 p=root/sys.argv[3]/'stat';a=p.read_text().split();a[18]=sys.argv[1];p.write_text(' '.join(a)+'\n')
else:
 p=root/sys.argv[4]/'stat';a=p.read_text().split();a[39]=sys.argv[3];a[40]='1' if sys.argv[1]=='-f' else '0';p.write_text(' '.join(a)+'\n')
"""


def run(ntx,env_file,rx,tx,be,extra=''):
 """napi then readback on 8 RX flows and ntx TX channels; rx, tx: (policy, priority, cpu) by queue;
 extra: avb.env lines after the profile's"""
 d=Path(tempfile.mkdtemp(prefix="q8-napi-"))
 nq={"rx":8,"tx":ntx}
 last=200+ntx-1
 for kind in ("rx","tx"):
  for q in range(nq[kind]):
   p=d/f"sys/class/net/eth0/queues/{kind}-{q}";p.mkdir(parents=True)
   pid=100+q if kind=="rx" else last-q
   p=d/f"proc/{pid}";p.mkdir(parents=True)
   (p/"comm").write_text(f"napi/eth0-{500+q if kind=='rx' else 600+q}\n")
   (p/"status").write_text("Cpus_allowed_list:\t0-3\n")
   (p/"stat").write_text(f"{pid} (napi) S "+" ".join(["0"]*49)+"\n")
 interrupts=[]
 for kind,start in (("rx",300),("tx",400)):
  for q in range(nq[kind]):
   p=d/f"proc/irq/{start+q}";p.mkdir(parents=True)
   (p/'smp_affinity_list').write_text('0-3\n')
   (p/'effective_affinity_list').write_text('0\n')
   interrupts.append(f"{start+q}: 0 0 0 0 INTA 0 Edge 8000000.ethernet-{kind}{q}\n")
 (d/'proc/interrupts').write_text(''.join(interrupts))
 (d/"sys/class/net/eth0/threaded").write_text("0\n")
 helper=d/"helper.py"
 helper.write_text(HELPER)
 helper.chmod(0o755)
 for name in ('taskset','chrt','renice'):(d/name).symlink_to(helper)
 (d/'napi').write_text('#!/bin/sh\n'+''.join(f'echo rx {q} napi {500+q} pid {100+q}\n' for q in range(8))
  +''.join(f'echo tx {q} napi {600+q} pid {last-q}\n' for q in range(ntx)))
 (d/'napi').chmod(0o755)
 # the profile, then no control relay: eth0 alone, no gadget in this fixture,
 # so no relay to read back (a profile setting would override the environment)
 (d/'avb.env').write_text(Path(env_file).read_text()+'\nAVB_CONTROL_RELAY=no\n'+extra)
 env=dict(os.environ,AVB_ENV=str(d/'avb.env'),AVB_PROC=str(d/'proc'),AVB_SYSFS=str(d/'sys'),
  AVB_CHRT=str(d/'chrt'),AVB_TASKSET=str(d/'taskset'),AVB_RENICE=str(d/'renice'),AVB_LOGGER='/bin/true',
  AVB_NAPI_LIST=str(d/'napi'),AVB_SLEEP='/bin/true')
 subprocess.run(['sh',str(script),'napi'],env=env,check=True)
 r=subprocess.check_output(['sh',str(script),'readback'],env=env,text=True)
 (d/'readback.txt').write_text(r)
 assert 'unresolved' not in r, r
 rows={tuple(a[:2]):(int(a[5]),int(a[7]),int(a[9])) for a in map(str.split,r.splitlines()) if a[0] in ("rx","tx")}
 assert len(rows)==8+ntx
 irqrows=[a for a in map(str.split,r.splitlines()) if a[0]=='irq']
 assert len(irqrows)==8+ntx
 assert all(a[5]=='0-3' and a[7]=='0' and a[9]=='none' for a in irqrows),irqrows
 for kind,expected in [('rx',rx),('tx',tx)]:
  for q,want in enumerate(expected):assert rows[kind,str(q)]==want,(kind,q,rows)
 nice={tuple(a[:2]):a[11] for a in map(str.split,r.splitlines()) if a[0] in ("rx","tx")}
 assert all(nice[k]=='19' for k in be),nice
 assert rows['tx',str(ntx-1)]==tx[ntx-1] and tx[ntx-1][2]==1 and (d/'proc/200/status').read_text().strip()=='Cpus_allowed_list:\t1'
 return d


# (policy, priority, cpu): the best effort SCHED_OTHER (its nice 19 on the row's end)
d=run(8,'/dev/null',
 [(0,0,0),(0,0,0),(1,68,2),(0,0,0),(1,39,0),(1,66,0),(1,58,0),(1,2,0)],
 [(0,0,0),(1,2,0),(0,0,0),(0,0,0),(1,39,0),(1,58,0),(1,66,0),(1,68,1)],
 [('rx','0'),('rx','1'),('rx','3'),('tx','0'),('tx','2'),('tx','3')])
print('PASS Q8: actual napi assignment/readback by milan-napi queue rows, all 16 NAPI threads and 16 effective/requested IRQ affinities; retained fixture',d)
d=run(4,shipped,
 [(0,0,0),(0,0,0),(1,68,2),(0,0,0),(1,39,0),(1,66,0),(1,58,0),(1,2,0)],
 [(1,38,0),(1,57,0),(1,64,0),(1,68,1)],
 [('rx','0'),('rx','1'),('rx','3')])
print('PASS strict layout (shipped avb.env): class A TX3 68 on CPU 1 (AVB_NAPI_A_TX_PRIO empty), RX2 68 on CPU 2, gPTP RX5 66 TX2 64, MRP RX6 58 TX1 57,'
      ' ATDECC RX4 39, shared TX0 38, interactive RX7 2, best effort RX 0 1 3 SCHED_OTHER nice 19,'
      ' all 12 threads and IRQ affinities read back; retained fixture',d)
d=run(4,shipped,
 [(0,0,0),(0,0,0),(1,68,2),(0,0,0),(1,39,0),(1,66,0),(1,58,0),(1,2,0)],
 [(1,38,0),(1,57,0),(1,64,0),(1,71,1)],
 [('rx','0'),('rx','1'),('rx','3')],'AVB_NAPI_A_TX_PRIO=71\n')
print('PASS strict layout (shipped avb.env, AVB_NAPI_A_TX_PRIO=71): class A TX3 71 on CPU 1, every other thread as shipped,'
      ' all 12 threads and IRQ affinities read back; retained fixture',d)
