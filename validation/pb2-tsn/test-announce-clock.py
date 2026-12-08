#!/usr/bin/env python3
"""Replay consecutive ingress stamps around a PHC step in the Linux RX path."""
from pathlib import Path
import subprocess
import sys
import tempfile

s = Path(sys.argv[1]).read_text()
a = s.index("static void receive_messages(")
code = s[a:s.index("\n}", a)+2]
pre = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#define FRAME_BUF_SIZE 256
#define CTRL_BUF_SIZE 128
#define NS_PER_SEC 1000000000LL
#define PTP_MT_Announce 11
#define TP 1
#define CLILOG(...)
static int frame, have=1;
static int64_t mono, real, phc, arrived;
static int64_t clock_ns(clockid_t c){return c==CLOCK_REALTIME?real:mono;}
static bool find_sw_timestamp(struct msghdr*h,int64_t*t){*t=real-1000000;return have;}
static bool find_timestamp(struct msghdr*h,struct timespec*t){
    t->tv_sec=phc/NS_PER_SEC;t->tv_nsec=phc%NS_PER_SEC;return true;
}
static bool general_receipt_on_phc(const uint8_t*b,ssize_t n,struct msghdr*h,struct timespec*t){return false;}
static void kernel_ts_to_core(struct timespec*t,uint32_t*s,uint32_t*n){*s=t->tv_sec;*n=t->tv_nsec;}
static ssize_t fake_recv(int fd,struct msghdr*h,int flags){
    if(frame<0)return -1;
    *(uint8_t*)h->msg_iov[0].iov_base=frame;frame=-1;return 34;
}
#define recvmsg fake_recv
static void ptp_receive_enqueue(void*b,uint32_t l,uint32_t s,uint32_t n,int tp){arrived=s*NS_PER_SEC+n;}
"""
post = r"""
int main(void){
    mono=8*NS_PER_SEC;real=100*NS_PER_SEC;phc=200*NS_PER_SEC;
    frame=11;receive_messages(1,false);int64_t first=arrived;
    mono+=NS_PER_SEC;real+=4*NS_PER_SEC;phc+=1000*NS_PER_SEC;
    frame=11;receive_messages(1,false);assert(arrived-first==NS_PER_SEC);
    frame=0;receive_messages(1,true);assert(arrived==phc);
    mono+=3*NS_PER_SEC;real+=3*NS_PER_SEC;
    frame=11;receive_messages(1,false);assert(arrived-first==4*NS_PER_SEC);
    have=0;frame=11;receive_messages(1,false);assert(arrived==mono);
}
"""
with tempfile.TemporaryDirectory() as d:
    p=Path(d)/"receipt"
    subprocess.run(["cc","-x","c","-","-o",p],input=pre+code+post,text=True,check=True)
    subprocess.run([p],check=True)
print("PASS consecutive Announce across steps, genuine timeout, event PHC and absent ancillary stamp")
