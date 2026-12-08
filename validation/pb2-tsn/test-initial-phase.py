#!/usr/bin/env python3
"""Replay delayed Sync/Follow_Up on both sides of an epoch step."""
from pathlib import Path
import subprocess,sys,tempfile
root=Path(sys.argv[1])
s=(root/'src/flexptp/slave.c').read_text()
a=s.index('static void ptp_commence_e2e_correction() {')
fn=s[a:s.index('\n}',a)+2]
pre=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
typedef struct {int64_t sec, nanosec;} TimestampI;
enum {T1,T2,PTP_DM_E2E,PTP_UEV_DELAY_REQ_SENT,PTP_UEV_PDELAY_REQ_SENT,PTP_LOGPER_SYNCMATCHED};
struct { struct {int logDelayReqPeriod,delayMechanism;} profile;
struct {struct {TimestampI t[2]; int64_t cf[2];} scd;} slave;
struct {TimestampI meanPathDelay;} network; struct {TimestampI offset;} hwoptions; struct {bool enabled;} gptp;} S;
static int64_t clock_ns, desired, resets;
static int64_t nsI(const TimestampI *t) {return t->sec*1000000000+t->nanosec;}
static TimestampI stamp(int64_t v) {return (TimestampI){v/1000000000,v%1000000000};}
static void subTime(TimestampI *dst,TimestampI *a,TimestampI *b) {*dst=stamp(nsI(a)-nsI(b));}
#define PTP_STEP_CLOCK_NS(delta) (clock_ns+=(delta))
#define PTP_SET_CLOCK(sec,nsec) (clock_ns=(int64_t)(sec)*1000000000+(nsec))
#define PTP_IUEV(x) ((void)0)
#define PTP_SERVO_RESET() ((void)0)
static void ptp_slave_restart_cycles(void){++resets;}
static void ptp_perform_correction(void){}
static void ptp_send_delay_req_message(void){}
'''
post=r'''
int main(void) {
    for(int dir=-1;dir<=1;dir+=2) {
        for(int lag=125;lag<=1000000;lag*=2){
            int64_t origin=50000000000LL, ingress=origin+dir*3500000001LL;
            S.gptp.enabled=true;
            S.slave.scd.t[T1]=stamp(origin);S.slave.scd.t[T2]=stamp(ingress);
            S.slave.scd.cf[T1]=71; S.slave.scd.cf[T2]=-14;
            S.network.meanPathDelay=stamp(379); S.hwoptions.offset=stamp(11);
            clock_ns=ingress+lag; desired=origin+lag+71-14+379+11;
            ptp_commence_e2e_correction();
            if(clock_ns!=desired){fprintf(stderr,"first step left %lld ns at processing age %d ns\n",(long long)(clock_ns-desired),lag);return 1;}
            assert(resets>0);
        }
    }
    S.gptp.enabled=false;
    ptp_commence_e2e_correction();
    assert(clock_ns==nsI(&S.slave.scd.t[T1]));
    puts("PASS forward/backward first step, delayed Follow_Up, signed corrections, delay/offset and other profiles");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'first-step'
 subprocess.run(['cc','-std=c11','-Wall','-Werror','-x','c','-','-o',exe],input=pre+fn+post,text=True,check=True)
 subprocess.run([exe],check=True)
