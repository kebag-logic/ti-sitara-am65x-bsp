#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run actual avb-irq napi + readback against an eight-channel proc/sys fixture.
The fixture is retained for inspection (no deletion).
"""
import os
from pathlib import Path
import subprocess
import tempfile
root=Path(__file__).resolve().parents[2]
script=root/"br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh"
d=Path(tempfile.mkdtemp(prefix="q8-napi-"))
for kind in ("rx","tx"):
 for q in range(8):
  p=d/f"sys/class/net/eth0/queues/{kind}-{q}";p.mkdir(parents=True)
  pid=100+q if kind=="rx" else 207-q
  p=d/f"proc/{pid}";p.mkdir(parents=True)
  (p/"comm").write_text(f"napi/eth0-{500+q if kind=='rx' else 0}\n")
  (p/"status").write_text("Cpus_allowed_list:\t0-3\n")
  (p/"stat").write_text(f"{pid} (napi) S "+" ".join(["0"]*49)+"\n")
interrupts=[]
for kind,start in (("rx",300),("tx",400)):
 for q in range(8):
  p=d/f"proc/irq/{start+q}";p.mkdir(parents=True)
  (p/'smp_affinity_list').write_text('0-3\n')
  (p/'effective_affinity_list').write_text('0\n')
  interrupts.append(f"{start+q}: 0 0 0 0 INTA 0 Edge 8000000.ethernet-{kind}{q}\n")
(d/'proc/interrupts').write_text(''.join(interrupts))
(d/"sys/class/net/eth0/threaded").write_text("0\n")
helper=d/"helper.py"
helper.write_text(r"""#!/usr/bin/env python3
import os,sys
from pathlib import Path
root=Path(os.environ['AVB_PROC'])
if Path(sys.argv[0]).name=='taskset':
 p=root/sys.argv[3]/'status';p.write_text('Cpus_allowed_list:\t'+sys.argv[2]+'\n')
else:
 p=root/sys.argv[4]/'stat';a=p.read_text().split();a[39]=sys.argv[3];a[40]='1';p.write_text(' '.join(a)+'\n')
""")
helper.chmod(0o755)
for name in ('taskset','chrt'):(d/name).symlink_to(helper)
(d/'napi').write_text('#!/bin/sh\n'+''.join(f'echo rx {q} napi {500+q} pid {100+q}\n' for q in range(8)))
(d/'napi').chmod(0o755)
env=dict(os.environ,AVB_ENV='/dev/null',AVB_PROC=str(d/'proc'),AVB_SYSFS=str(d/'sys'),
 AVB_CHRT=str(d/'chrt'),AVB_TASKSET=str(d/'taskset'),AVB_NAPI_LIST=str(d/'napi'),AVB_SLEEP='/bin/true')
subprocess.run(['sh',str(script),'napi'],env=env,check=True)
r=subprocess.check_output(['sh',str(script),'readback'],env=env,text=True)
(d/'readback.txt').write_text(r)
rows={tuple(a[:2]):(int(a[5]),int(a[7]),int(a[9])) for a in map(str.split,r.splitlines()) if a[0] in ("rx","tx")}
assert len(rows)==16
irqrows=[a for a in map(str.split,r.splitlines()) if a[0]=='irq']
assert len(irqrows)==16
assert all(a[5]=='0-3' and a[7]=='0' and a[9]=='none' for a in irqrows),irqrows
rx=[(1,0),(1,0),(68,2),(1,0),(39,0),(66,0),(58,0),(2,0)]
tx=[(1,0),(2,0),(1,0),(1,0),(39,0),(58,0),(66,0),(68,1)]
for kind,expected in [('rx',rx),('tx',tx)]:
 for q,(prio,cpu) in enumerate(expected):assert rows[kind,str(q)]==(1,prio,cpu),(kind,q,rows)
print('PASS Q8: actual napi assignment/readback, all 16 NAPI threads and 16 effective/requested IRQ affinities; retained fixture',d)
