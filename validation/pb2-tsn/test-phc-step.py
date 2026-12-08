#!/usr/bin/env python3
"""Exercise the platform clock step with delayed get/set and virtual clock backends."""
from pathlib import Path
import tempfile,subprocess,sys
s=(Path(sys.argv[1])/'src/flexptp/port/example_netstack_drivers/nsd_linux.c').read_text()
a=s.index('void linux_step_time(')
code=s[a:s.index('\n}',a)+2]
pre=r'''
#define _GNU_SOURCE
#include <sys/timex.h>
#include <time.h>
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#define NS_PER_SEC 1000000000LL
#define MSG(...) ((void)0)
static int sw_mode,phc_clkid=42,fallback,hook;
static int64_t hw,vclock_v_base,vclock_rt_base;
static pthread_mutex_t vclock_lock=PTHREAD_MUTEX_INITIALIZER;
static int64_t clock_ns(int id){assert(id==CLOCK_REALTIME);return 123000;}
static int64_t vclock_at_locked(int64_t rt){return vclock_v_base+rt-vclock_rt_base;}
static void step_notify(bool end){assert(hook==end);hook+=1;}
static int adjust(int fd,struct timex *tx){
    assert(fd==42 && tx->modes==(ADJ_SETOFFSET|ADJ_NANO));
    assert(tx->time.tv_usec>=0 && tx->time.tv_usec<NS_PER_SEC);
    if(fallback)return -1;
    hw+=tx->time.tv_sec*NS_PER_SEC+tx->time.tv_usec;return 0;
}
static int get(int fd,struct timespec *ts){assert(fd==42);ts->tv_sec=hw/NS_PER_SEC;ts->tv_nsec=hw%NS_PER_SEC;return 0;}
static int set(int fd,const struct timespec *ts){assert(fd==42 && ts->tv_nsec>=0 && ts->tv_nsec<NS_PER_SEC);hw=ts->tv_sec*NS_PER_SEC+ts->tv_nsec;return 0;}
#define clock_adjtime adjust
#define clock_gettime get
#define clock_settime set
'''
post=r'''
int main(void){
  int64_t delta[]={1,-1,1500000010,-1500000010,1000000000,-2000000000,62988374000000,-62988374000000};
  for(unsigned i=0;i<sizeof delta/sizeof *delta;i++){
    for(fallback=0;fallback<=1;fallback++){
      sw_mode=0;hook=0;hw=100000999999999LL;
      linux_step_time(delta[i]);assert(hw==100000999999999LL+delta[i] && hook==2);
    }
    hook=0;sw_mode=1;vclock_v_base=100000999999999LL;vclock_rt_base=1000;
    linux_step_time(delta[i]); assert(vclock_rt_base==123000 && vclock_v_base==100000999999999LL+122000+delta[i] && hook==2);
  }
  puts("PASS signed PHC adjustments, second rollover, get/set fallback, running virtual clock and step notifications");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'step'
 subprocess.run(['cc','-std=c11','-Wall','-Werror','-x','c','-','-lpthread','-o',exe],input=pre+code+post,text=True,check=True)
 subprocess.run([exe],check=True)
