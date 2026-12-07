#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Positive and planted-loss pcap tests of the bench capture judge."""
import importlib.util
from pathlib import Path
import shutil
import struct
import tempfile
spec=importlib.util.spec_from_file_location('wire',Path(__file__).with_name('check-q8-wire.py'))
wire=importlib.util.module_from_spec(spec);spec.loader.exec_module(wire)
d=Path(tempfile.mkdtemp(prefix='q8-wire-'));p=d/'valid.pcap'
with p.open('wb') as f:
 f.write(struct.pack('<IHHIIII',0xa1b2c3d4,2,4,0,0,256,1))
 for tick in range(80801):
  us=tick*125
  for stream in range(5 if tick%16==0 else 4):
   seq=tick if stream<4 else tick//16
   payload=bytes([2 if stream<4 else 4,0x80,seq%256,0])+struct.pack('!Q',stream+1)
   frame=bytes(12)+bytes.fromhex('8100600222f0')+payload
   length=234 if stream<2 else 138 if stream<4 else 46
   f.write(struct.pack('<IIII',1000+us//1000000,us%1000000,len(frame),length));f.write(frame)
wire.judge(p,59648000)
bad=d/'gap.pcap';shutil.copyfile(p,bad)
with bad.open('r+b') as f:f.seek(24+16+20);f.write(b'\x05')
try:wire.judge(bad,59648000)
except AssertionError as e:
 assert 'loss/duplicate' in str(e),e
 print('PASS planted PDU loss/duplicate rejected; retained',d)
else:raise AssertionError('planted loss passed')

# Complete synthetic bench receipt and one injected RX loss counter.
bench=d/'bench';bench.mkdir();(bench/'wire.pcap').symlink_to(p)
a={};z={}
for i in range(4):
 name='listener'+(str(i) if i else '')
 a[name+'_transport']=z[name+'_transport']=2
 a[name+'_locked']=z[name+'_locked']=1
 a[name+'_frames_rx']=0;z[name+'_frames_rx']=80000
 for suffix in ('seq_mismatch','late_timestamp','xsk_drops','stream_interrupted','media_unlocked'):
  a[name+'_'+suffix]=z[name+'_'+suffix]=0
 name='talker'+(str(i) if i else '')
 a[name+'_send_errors']=z[name+'_send_errors']=0
for suffix in ('seq_mismatch','late_timestamp','stream_interrupted','media_unlocked','grid_breaks'):
 a['crf_'+suffix]=z['crf_'+suffix]=0
a['crf_locked']=z['crf_locked']=1;a['crf_pdus']=0;z['crf_pdus']=5000
for name,v in [('before',a),('after',z)]:
 (bench/f'media-{name}.txt').write_text(''.join(f'{k}={val}\n' for k,val in v.items()))
 (bench/f'stats-{name}.txt').write_text(''.join(f'tx_pri{q}: {100 if name=="after" and q>=4 else 0}\ntx_pri{q}_drop: 0\n' for q in range(8)))
for name,content in [('duration.txt','10'),('speed.txt','1000'),('readback.txt','RESULT: PASS'),
 ('logread.txt',''),('ssh.log','Q8\n'*10),('iperf.json','{"end":{"sum_sent":{"bits_per_second":900000000}}}'),
 ('qdisc.txt','qdisc cbs 8001: parent 100:4 idleslope 59648 offload 1 ')]:
 (bench/name).write_text(content)
spec=importlib.util.spec_from_file_location('stress',Path(__file__).with_name('check-q8-stress.py'))
stress=importlib.util.module_from_spec(spec);spec.loader.exec_module(stress)
print('Synthetic bench fixture (no hardware):')
stress.judge(bench)
z['listener_xsk_drops']=1
(bench/'media-after.txt').write_text(''.join(f'{k}={val}\n' for k,val in z.items()))
try:stress.judge(bench)
except AssertionError:print('PASS synthetic bench: injected XSK loss fails')
else:raise AssertionError('bench accepted RX loss')
