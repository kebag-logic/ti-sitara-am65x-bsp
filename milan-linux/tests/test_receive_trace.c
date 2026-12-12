// SPDX-License-Identifier: Apache-2.0
#include "listener.c"
#include <assert.h>
#include <stdio.h>
int main(void)
{
	media_diagnostics = true;
 struct playout po={0}; po.cfg.channels=1; po.cfg.guard_frames=12; po.ring_frames=8192; // all six frames inside the guard
 po.ring=calloc(po.ring_frames,sizeof(int32_t)); atomic_store(&po.running,true);
 struct listener ls={.cfg={.out=&po,.pto_ns=50000000,.interrupt_ns=100000000}};
 media_clock_init(&ls.clock);
 struct input in={.state=L_WAITING,.ch_now=1,.n_routes=1};
 in.routes[0]=(struct playout_route){.channel=0,.out=0};
 uint8_t data[24]={0};
 struct aaf_pdu p={.sv=true,.tv=true,.stream_id=123,.seq=77,.avtp_timestamp=1000000000,
  .format=AAF_FORMAT_INT_32BIT,.nsr=AAF_NSR_48KHZ,.channels=1,.data_len=24,.data=data};
 int64_t frame=media_clock_frame_at(&ls.clock,1000000000);
 atomic_store(&po.next,frame);
 pdu_in(&ls,&in,&p,950000000);
 assert(in.rep.underruns==6);
#ifdef MEDIA_TRACE_SLOTS
 struct media_trace_record r;
 assert(media_trace_head(0)==1 && media_trace_read(0,0,&r));
 assert(r.word[0]==123 && r.word[1]==77 && r.word[2]==1000000000 && r.word[3]==950000000);
 assert((int64_t)r.word[4]==frame && (int64_t)r.word[5]==frame);
 assert(r.word[6]==MEDIA_TRACE_REJECT && r.word[8]==0);
 // The bounded ring must identify overwritten slots rather than mix packets.
 for(unsigned j=0;j<MEDIA_TRACE_SLOTS+3;j++) {
  p.seq++; p.avtp_timestamp+=125000;
  pdu_in(&ls,&in,&p,950000000+(int64_t)(j+1)*125000);
 }
 assert(!media_trace_read(0,0,&r));
 assert(media_trace_fault_read(0,0,&r));
 assert(r.word[1]==77 && r.word[2]==1000000000 && r.word[10]==6);
 assert(media_trace_fault_head(0)<=MEDIA_TRACE_FAULTS);
 uint64_t end=media_trace_head(0);
 assert(media_trace_read(0,end-1,&r) && r.word[1]==p.seq && r.word[2]==p.avtp_timestamp);
 puts("receive trace: packet join, late rejection, bounded overwrite PASS");
#else
 assert(!"missing receive/placement evidence");
#endif
 free(po.ring);
 return 0;
}
