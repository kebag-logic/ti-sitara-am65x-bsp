#!/usr/bin/env python3
"""Compare the talker and playout copies with the individual map assignments."""
from pathlib import Path
import tempfile,subprocess
b=Path(__file__).resolve().parents[2]; src=b/'milan-linux/src'
s=(src/'talker.c').read_text(); start=s.index('static void route_samples(')
route=s[start:s.index('\n}',start)+2]
pre='''
#include "playout.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define UNMAPPED (-1)
bool media_diagnostics;
void media_diag_note(unsigned p,enum media_diag_kind k,uint64_t c){(void)p;(void)k;(void)c;}
void media_trace_note(unsigned p,const struct media_trace_record *r){(void)p;(void)r;}
'''
post=r'''
int main(void){
    int32_t usb[6*32], samples[6*8], dst[32*32], want[32*32];
    for(unsigned i=0;i<6*32;i++) usb[i]=(int32_t)0xabc00000+i;
    struct playout p={0}; p.cfg.channels=32;p.ring_frames=32;p.ring=dst;p.running=true;
    for(unsigned channels=1;channels<=8;channels++) for(unsigned mode=0;mode<5;mode++) for(unsigned offset=0;offset<=24;offset++){
        int8_t tx[8]; struct playout_route rx[8];
        for(unsigned j=0;j<channels;j++){
            tx[j]=mode==1?offset+channels-1-j:mode==2?(int)offset:offset+j;
            if(mode==3 && j==0)tx[j]=UNMAPPED;
            rx[j]=(struct playout_route){mode==1?channels-1-j:j,mode==2?offset:offset+j};
            if(mode==3 && j==0) rx[j].out=200;
            if(mode==4 && j==0) rx[j].channel=200;
        }
        route_samples(samples,usb,6,32,tx,channels);
        for(unsigned f=0;f<6;f++) for(unsigned j=0;j<channels;j++)
            assert(samples[f*channels+j]==(tx[j]==UNMAPPED?0:usb[f*32+tx[j]]));
        memset(want,0x55,sizeof want);memcpy(dst,want,sizeof dst);
        atomic_store(&p.next,9);
        int64_t first=30;
        for(unsigned f=0;f<6;f++) for(unsigned j=0;j<channels;j++)
            if(rx[j].out<32 && rx[j].channel<channels)
                want[((first+f)&31)*32+rx[j].out]=samples[f*channels+rx[j].channel];
        assert(playout_write_record(&p,0,first,rx,channels,channels,samples,6,NULL)==6);
        assert(memcmp(dst,want,sizeof dst)==0);
    }
    puts("PASS 1000 transmit/receive route pairs, ring wrap, adjacent, reordered, duplicate, unmapped and out-of-range routes");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'routes'
 subprocess.run(['cc','-O2','-ffunction-sections','-fdata-sections','-I',src,'-x','c','-',src/'playout.c','-Wl,--gc-sections','-o',exe],input=pre+route+post,text=True,check=True)
 subprocess.run([exe],check=True)
