#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run under unshare -rn: journal_boot.py OLD_CTRLD OLD_CONF NEW_CTRLD NEW_CONF OUT.
Keeps all fixtures and receipts. No physical network or board is contacted.
"""
import hashlib
import json
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import time
sys.dont_write_bytecode=True
import journal_migration as fixture
import journal_wire

oldbin,oldconf,newbin,newconf,out=sys.argv[1:]
out=Path(out).resolve(); out.mkdir(parents=True,exist_ok=True)
for cmd in (['ip','link','set','lo','up'],
            ['ip','link','add','jpeer','address','02:00:00:00:00:01','type','veth','peer','name','jdut','address','02:00:00:00:00:02'],
            ['ip','link','set','jpeer','up'],['ip','link','set','jdut','up']):
    subprocess.run(cmd,check=True)
oldpath=out/f'journal-{fixture.OLD:X}.bin'; newpath=out/f'journal-{fixture.NEW:X}.bin'
saved=dict(fixture.SAVED); saved[10]=b'\0\x02'
# The talker has a fixed format. Save the format its old wire descriptor
# actually advertised, plus a controller name on the last old port.
saved[92]=bytes.fromhex("0205022002006000")
saved[94]=bytes.fromhex("0205022001006000")
saved[222+21+44]=b"Stage return".ljust(64,b"\0")
saved[222]=b'PocketBeagle 2 bridge'.ljust(64,b'\0')
oldpath.write_bytes(fixture.container(saved=saved)+b'\xff'*fixture.SLOT)
latest=struct.pack('>BBHQQ',3,0,2,0x020000FFFE000003,0x0200C0FFEE000002)
Path(str(oldpath)+'.bindings').write_bytes(fixture.binding(latest))

def boot(label,binary,conf,path):
    log=open(out/(label+'.log'),'w')
    proc=subprocess.Popen([binary,'-i','jdut','-e',conf,'-g','none','-n','-N',str(path),
                           '-d','/journal-'+str(out.name)+'-'+label,'-m','/journal-media-'+str(out.name)+'-'+label],stdout=log,stderr=log)
    try:
        for i in range(100):
            if proc.poll() is not None: raise RuntimeError(f'{label}: daemon exited {proc.returncode}')
            if 'saved state at boot' in (out/(label+'.log')).read_text(): break
            time.sleep(.05)
        else: raise RuntimeError(f'{label}: no boot completion')
        data=journal_wire.snapshot('jpeer',bytes.fromhex('020000000002'),fixture.ENTITY)
        (out/(label+'.json')).write_text(json.dumps(data,indent=2)+'\n')
        return data
    finally:
        if proc.poll() is None: proc.kill()
        proc.wait(); log.close()

before=boot('before',oldbin,oldconf,oldpath)
assert int(before['model_id'],16)==fixture.OLD
assert before['settings']['ptos']['1']==1234567
assert before['settings']['clock']['0']==2
assert before['settings']['formats']['5/0']==fixture.SAVED[59].hex()
assert before['settings']['formats']['6/0']==saved[92].hex()
assert before['settings']['formats']['6/2']==saved[94].hex()
assert before['settings']['names']['20/44/0']==saved[222+21+44].hex()
assert before['settings']['maps']['14/0']==[[0,0,0,0]]
assert before['settings']['maps']['15/0']==[[0,0,0,0]]
assert before['settings']['bindings']['0']['talker']=='020000fffe000003'
assert before['settings']['bindings']['0']['bound']
# Keep both stale store bindings and the newer acknowledged binding log in
# the upgrade fixture, even if the old daemon debounced a commit while read.
oldpath.write_bytes(fixture.container(saved=saved)+b'\xff'*fixture.SLOT)
oldbytes=oldpath.read_bytes(); oldlog=Path(str(oldpath)+'.bindings').read_bytes()
after=boot('upgrade',newbin,newconf,newpath)
assert int(after['model_id'],16)==fixture.NEW
# The saved entity_name is the former factory default: it yields to the model's
# own (model_update_former_name), and every other setting is carried.
own=re.search(r'^  name: "([^"]*)"',(Path(__file__).resolve().parent.parent/'config/endstation_pb2_bridge.yaml').read_text(),re.M).group(1)
name=lambda snap: bytes.fromhex(snap['settings']['names']['0/0/0']).rstrip(b'\0').decode()
assert name(before)=='PocketBeagle 2 bridge', name(before)
assert name(after)==own, (name(after),own)
# Start from the destination model's factory defaults, measured with an
# empty journal in an independent directory. Project each saved edit onto
# its descriptor, then compare the entire wire state.
defaults=out/'factory'
defaults.mkdir()
expected=boot('factory',newbin,newconf,defaults/newpath.name)
settings=expected['settings']
old=before['settings']
for group, keys in {'clock':['0'], 'bindings':['0'], 'formats':['5/0','6/0'],
                    'ptos':['1'], 'maps':['14/0','15/0']}.items():
    for key in keys:
        settings[group][key]=old[group][key]
settings['names']['20/56/0']=old['names']['20/44/0']
settings['names']['36/0/0']=old['names']['36/0/0']
assert 'drop record' not in (out/'upgrade.log').read_text()
journal_wire.compare(expected,after)
assert oldpath.read_bytes()==oldbytes
assert Path(str(oldpath)+'.migrated').read_bytes()==oldbytes
assert Path(str(oldpath)+'.bindings').read_bytes()==oldlog
assert Path(str(oldpath)+'.bindings.migrated').read_bytes()==oldlog
# Power-cut restart, without graceful shutdown flushing anything.
again=boot('restart',newbin,newconf,newpath)
journal_wire.compare(after,again)
assert 'carried from model' not in (out/'restart.log').read_text()
fallback=boot('fallback',oldbin,oldconf,oldpath)
assert int(fallback['model_id'],16)==fixture.OLD
journal_wire.compare(before,fallback)
assert Path(str(oldpath)+'.migrated').read_bytes()==oldbytes
print('PASS 24-channel -> 32-channel, the former default name replaced, durable restart, unmodified ...383 fallback')
