// Regression derived from FIX-LOAD3967/recipe/crf-stop-start-probe.c.
// The retained binding must restart while membership operations are stalled.
// SPDX-License-Identifier: Apache-2.0
#define setsockopt setup_setsockopt
#include "crf_rx.c"
#undef setsockopt
#include <assert.h>
#include <stdio.h>
extern int setsockopt(int,int,int,const void *,socklen_t);
static atomic_bool configuring,release_setup;
static atomic_uint memberships;
int setup_setsockopt(int fd,int level,int opt,const void *arg,socklen_t len)
{
 if(level==SOL_PACKET && opt==PACKET_ADD_MEMBERSHIP) {
  int rc=setsockopt(fd,level,opt,arg,len);
  assert(rc==0);
  atomic_fetch_add(&memberships,1);
  atomic_store(&configuring,true);
  while(!atomic_load(&release_setup))usleep(1000);
  return rc;
 }
 return setsockopt(fd,level,opt,arg,len);
}
int main(void)
{
 setvbuf(stdout,NULL,_IOLBF,0);
 struct gptp_time clk;gptp_time_init(&clk);
 struct milan_dp dp={.n_sinks=1};
 dp.sinks[0]=(struct milan_dp_sink){.stream_id=1,.dest_mac=0x91e0f000fe01ULL,
   .vlan_id=2,.listening=1,.bound=1,.binds=1,.format=CRF_MILAN_FORMAT,.started=1};
 struct crf_rx x;struct crf_rx_cfg cfg={.ifname="veth0",.sink=0,.early_ns=1000000000,
   .interrupt_ns=1000000000,.cpu=-1,.clk=&clk,.dp=&dp};
 int fd=socket(AF_PACKET,SOCK_RAW,htons(3));assert(fd>=0);
 struct sockaddr_ll addr={.sll_family=AF_PACKET,.sll_protocol=htons(3),.sll_ifindex=if_nametoindex("veth1")};
 assert(bind(fd,(void *)&addr,sizeof addr)==0);
 assert(crf_rx_start(&x,&cfg)==0);
 for(unsigned i=0;!atomic_load(&configuring)&&i<10000;i++)usleep(1000);
 assert(atomic_load(&configuring));
 const uint8_t dst[]={0x91,0xe0,0xf0,0,0xfe,1},src[]={2,0,0,0,0,1};
 struct crf_pdu p={.sv=true,.stream_id=1,.type=CRF_TYPE_AUDIO_SAMPLE,
   .base_frequency=48000,.timestamp_interval=96,.n_timestamps=1};
 uint8_t frame[2048];
 uint64_t stamp;
 // The setup operation is held while two valid frames arrive with 50 ms PTO.
 stamp=gptp_now(&clk)+50000000;
 for(unsigned i=0;i<2;i++){
  p.seq=i;p.timestamps[0]=stamp;stamp+=2000000;
  size_t n=crf_build(frame,sizeof frame,dst,src,&p);assert(n);
  assert(send(fd,frame,n,0)==(ssize_t)n);usleep(2000);
 }
 usleep(100000);atomic_store(&release_setup,true);usleep(30000);
 stamp=gptp_now(&clk)+50000000;
 for(unsigned i=2;i<32;i++){
  p.seq=i;p.timestamps[0]=stamp;stamp+=2000000;
  size_t n=crf_build(frame,sizeof frame,dst,src,&p);assert(send(fd,frame,n,0)==(ssize_t)n);usleep(2000);
 }
 usleep(120000);
 // Stop and start the same retained binding. Hold only the renewed membership.
 shmblk_begin(&dp);dp.sinks[0].started=0;shmblk_end(&dp);usleep(120000);
 atomic_store(&configuring,false);atomic_store(&release_setup,false);
 shmblk_begin(&dp);dp.sinks[0].started=1;shmblk_end(&dp);
 stamp=gptp_now(&clk)+50000000;
 for(unsigned i=32;i<132;i++){
  p.seq=i;p.timestamps[0]=stamp;stamp+=2000000;
  size_t n=crf_build(frame,sizeof frame,dst,src,&p);assert(send(fd,frame,n,0)==(ssize_t)n);usleep(2000);
 }
 struct milan_media_crf held={0};crf_rx_report(&x,&held);
 // Receive counters are published every 100 ms. Synchronize on the report,
 // not the sender's last sleep; keep the same count/lock assertions below.
 int64_t deadline=gptp_now(&clk)+1000000000;
 while ((held.pdus<100 || !held.locked) && gptp_now(&clk)<deadline) {
  usleep(1000);crf_rx_report(&x,&held);
 }
 printf("STOP/START held membership: operations=%u configuring=%d published_pdus=%llu locked=%u\n",
  atomic_load(&memberships),atomic_load(&configuring),(unsigned long long)held.pdus,held.locked);
 atomic_store(&release_setup,true);usleep(30000);
 struct milan_media_crf r={0};crf_rx_report(&x,&r);
 printf("CRF setup: received %llu, late %llu, counter late %u\n",(unsigned long long)r.pdus,
   (unsigned long long)r.late_timestamp,r.milan.value[MILAN_SI_LATE_TIMESTAMP]);
 crf_rx_stop(&x);close(fd);
 assert(atomic_load(&memberships)==1);
 assert(!atomic_load(&configuring));
 assert(held.pdus>=100 && held.locked);
 return 0;
}
