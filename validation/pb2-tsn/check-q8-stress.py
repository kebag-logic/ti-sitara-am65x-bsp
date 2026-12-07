#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Desk grade of test-q8-stress.sh receipts. Fails on missing evidence."""
import importlib.util
import json
from pathlib import Path
import re
import sys


def values(path, sep='='):
    return {k.strip():v.strip() for line in path.read_text().splitlines()
            if sep in line for k,v in [line.split(sep,1)]}


def judge(d):
    before,after=(values(d/f'media-{s}.txt') for s in ('before','after'))
    duration=int((d/'duration.txt').read_text())
    for i in range(4):
        name='listener'+(str(i) if i else '')
        assert after[name+'_transport']=='2', 'AF_XDP zero-copy required'
        assert before[name+'_locked']==after[name+'_locked']=='1'
        rate=(int(after[name+'_frames_rx'])-int(before[name+'_frames_rx']))/duration
        assert 7600<rate<8400,(name,rate)
        for suffix in ('seq_mismatch','late_timestamp','xsk_drops','stream_interrupted','media_unlocked'):
            assert int(after[name+'_'+suffix])-int(before[name+'_'+suffix])==0,(name,suffix)
    assert before['crf_locked']==after['crf_locked']=='1'
    rate=(int(after['crf_pdus'])-int(before['crf_pdus']))/duration
    assert 475<rate<525,rate
    for suffix in ('seq_mismatch','late_timestamp','stream_interrupted','media_unlocked','grid_breaks'):
        assert int(after['crf_'+suffix])-int(before['crf_'+suffix])==0,suffix
    for i in range(4):
        name='talker'+(str(i) if i else '')
        assert int(after[name+'_send_errors'])-int(before[name+'_send_errors'])==0,name
    tx0,tx1=(values(d/f'stats-{s}.txt',':') for s in ('before','after'))
    # strict priority: class A on FIFO 7; iperf and SSH share FIFO 4 (the
    # shared channel); FIFOs 0-3 have no channel
    for fifo in (4,7):
        assert int(tx1[f'tx_pri{fifo}'])>int(tx0[f'tx_pri{fifo}']),f'FIFO{fifo} not moving'
    for fifo in range(4):
        assert int(tx1[f'tx_pri{fifo}'])==int(tx0[f'tx_pri{fifo}']),f'unused FIFO{fifo} moving'
    for fifo in range(8):
        assert int(tx1[f'tx_pri{fifo}_drop'])==int(tx0[f'tx_pri{fifo}_drop']),fifo
    assert 'RESULT: PASS' in (d/'readback.txt').read_text()
    assert 'CRF shared-flow handoff dropped' not in (d/'logread.txt').read_text()
    assert len((d/'ssh.log').read_text().splitlines())>=duration-2,'SSH stalled'
    bulk=json.loads((d/'iperf.json').read_text())['end']['sum_sent']['bits_per_second']
    speed=int((d/'speed.txt').read_text())*1000000
    assert bulk+54_040_000>speed*.85,'iperf did not saturate residual bandwidth'
    qdisc=(d/'qdisc.txt').read_text()
    line=next(l for l in qdisc.splitlines() if 'qdisc cbs ' in l and 'parent 100:4 ' in l)
    assert 'offload 1' in line
    idle=int(re.search(r'idleslope (\d+)',line).group(1))*1000
    spec=importlib.util.spec_from_file_location('wire',Path(__file__).with_name('check-q8-wire.py'))
    wire=importlib.util.module_from_spec(spec);spec.loader.exec_module(wire)
    wire.judge(d/'wire.pcap',idle)
    print('PASS strict bench: RX rates/locks/counters, wire TX, aggregate CBS, FIFO4 iperf and SSH, FIFOs 0-3 idle')


if __name__=='__main__':judge(Path(sys.argv[1]))
