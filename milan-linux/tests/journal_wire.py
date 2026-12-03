#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Read settings through AECP and bindings through ACMP; no SET commands.

snapshot --iface IF --mac MAC [--entity-id HEX] --model HEX --out FILE
compare BEFORE AFTER

Use on the bench before install, after install, after reboot and after fallback.
An explicit entity ID supports stations that do not derive it from their MAC.
"""
import argparse
import json
from pathlib import Path
import socket
import struct
import sys
import time
sys.dont_write_bytecode = True
import aecp
import peer
import acmp


def snapshot(iface, mac, eid):
    w=peer.Wire(iface,mac); w.control_only()
    c=aecp.Controller(w,mac,eid,(peer.CONTROLLER,))
    raw={}
    def command(cmd,p,key):
        r,_=c.command(cmd,p)
        if r is None or r['status'] != 0:
            raise RuntimeError(f'{key}: AECP status {None if r is None else r["status"]}')
        raw[key]=r['payload'].hex()
        return r['payload']
    def descriptor(t,i):
        return command(4,struct.pack('>4H',0,0,t,i),f'descriptor/{t}/{i}')[4:]
    try:
        ent=descriptor(0,0)
        if int.from_bytes(ent[4:12],'big') != eid: raise RuntimeError('wrong entity')
        cfg=descriptor(1,0)
        count,offset=struct.unpack_from('>HH',cfg,70)
        counts=dict(struct.unpack_from('>HH',cfg,offset+4*k) for k in range(count))
        indices={t:set(range(n)) for t,n in counts.items()}
        # STREAM_PORT and AUDIO_CLUSTER are AUDIO_UNIT children, absent from
        # CONFIGURATION.descriptor_counts. Follow their ownership ranges.
        for unit in indices.get(2,()):
            d=descriptor(2,unit)
            for t,off in ((14,72),(15,76)):
                n,base=struct.unpack_from('>HH',d,off)
                indices.setdefault(t,set()).update(range(base,base+n))
        for t in (14,15):
            for port in indices.get(t,()):
                d=descriptor(t,port)
                n,base=struct.unpack_from('>HH',d,12)
                indices.setdefault(20,set()).update(range(base,base+n))
        settings={'names':{},'formats':{},'ptos':{},'maps':{},'clock':{},'rates':{},'bindings':{}}
        settings['configuration']=command(7,b'\0'*4,'configuration')[-2:].hex()
        for t in (0,1,2,5,6,9,10,20,26,36):
            for i in ([0] if t in (0,1) else sorted(indices.get(t,()))):
                for name in (range(2) if t==0 else range(1)):
                    key=f'{t}/{i}/{name}'
                    settings['names'][key]=command(0x11,struct.pack('>4H',t,i,name,0),'name/'+key)[8:72].hex()
        for t in (5,6):
            for i in sorted(indices.get(t,())):
                key=f'{t}/{i}'
                settings['formats'][key]=command(9,struct.pack('>HH',t,i),'format/'+key)[4:12].hex()
                if t==6:
                    p=command(0xf,struct.pack('>HH',t,i),'pto/'+key)
                    if not int.from_bytes(p[4:8],'big') & 0x20000000: raise RuntimeError('PTO not valid')
                    settings['ptos'][str(i)]=int.from_bytes(p[24:28],'big')
        for t in (14,15):
            for i in sorted(indices.get(t,())):
                rows=[]; page=0
                while True:
                    p=command(0x2b,struct.pack('>4H',t,i,page,0),f'map/{t}/{i}/{page}')
                    pages,n=struct.unpack_from('>HH',p,6)
                    rows.extend(list(struct.unpack_from('>4H',p,12+8*k)) for k in range(n))
                    page+=1
                    if page>=pages: break
                    if page>1024: raise RuntimeError('map pagination did not end')
                settings['maps'][f'{t}/{i}']=sorted(rows)
        for t,cmd,key,width in ((36,0x17,'clock',2),(2,0x15,'rates',4)):
            for i in sorted(indices.get(t,())):
                p=command(cmd,struct.pack('>HH',t,i),f'{key}/{i}')
                settings[key][str(i)]=int.from_bytes(p[4:4+width],'big')
        with acmp.open_socket(iface) as sock:
            src=sock.getsockname()[4]
            for i in range(counts.get(5,0)):
                seq=0x7100+i
                p=acmp.build_pdu(10,0,0,eid,i,seq)
                sock.send(peer.eth(peer.ADP_ACMP_MC,src,p))
                end=time.monotonic()+2
                response=None
                while time.monotonic()<end:
                    try: f=sock.recv(2048)
                    except socket.timeout: continue
                    f=acmp.response_to(f,10,seq)
                    if f is None: continue
                    r=peer.parse_acmp(f[14:])
                    if r['listener'] != eid or r['luid'] != i: continue
                    if r['status'] != 0: raise RuntimeError(f'ACMP sink {i}: {r["status"]}')
                    raw[f'binding/{i}']=f[14:70].hex()
                    response={'talker':f'{r["talker"]:016x}','unique_id':r['tuid'],
                              'bound':r['count']!=0,'streaming_wait':bool(r['flags']&8)}
                    break
                if response is None: raise RuntimeError(f'ACMP sink {i}: no response')
                settings['bindings'][str(i)]=response
        return {'entity_id':f'{eid:016x}','model_id':f'{int.from_bytes(ent[12:20],"big"):016x}',
                'settings':settings,'raw':raw}
    finally:
        c.stop=w.stop=True
        w.thread.join(timeout=1)
        w.sock.close()


def compare(before,after):
    if before['entity_id'] != after['entity_id']: raise RuntimeError('entity ID changed')
    diffs=[]
    for group,values in before['settings'].items():
        other=after['settings'].get(group)
        if values != other: diffs.append(group)
    if diffs: raise RuntimeError('settings changed: '+', '.join(diffs))
    print('PASS saved names, PTOs, formats, maps, CLKSRC, rates, configuration and bindings')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest='mode',required=True)
    p=sub.add_parser('snapshot')
    for key in ('iface','mac','model','out'): p.add_argument('--'+key,required=True)
    p.add_argument('--entity-id')
    p=sub.add_parser('compare'); p.add_argument('before'); p.add_argument('after')
    a=ap.parse_args()
    if a.mode=='compare':
        compare(json.loads(Path(a.before).read_text()),json.loads(Path(a.after).read_text()))
    else:
        mac=bytes.fromhex(a.mac.replace(':',''))
        eid=int(a.entity_id,16) if a.entity_id else int.from_bytes(mac[:3]+b'\xff\xfe'+mac[3:],'big')
        data=snapshot(a.iface,mac,eid)
        Path(a.out).write_text(json.dumps(data,indent=2)+'\n')
        if int(data['model_id'],16) != int(a.model,16): raise RuntimeError('unexpected model ID')
        print('PASS wire snapshot',a.out,data['model_id'])
if __name__=='__main__':
    main()
