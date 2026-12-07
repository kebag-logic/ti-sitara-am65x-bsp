// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// Exercise the real binding transition, shared receive backlog and playout
// writes. Only AF_XDP ring access is substituted; AF_PACKET uses datagrams.
#define setsockopt fixture_setsockopt
#define xsk_rx_peek fixture_peek
#define xsk_rx_release fixture_release
#include "../src/listener.c"
#undef setsockopt
#undef xsk_rx_peek
#undef xsk_rx_release
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

static atomic_uint config_calls;
static atomic_bool block_config, config_entered;
int fixture_setsockopt(int fd, int level, int name, const void *value, socklen_t len)
{
	(void)fd; (void)level; (void)name; (void)value; (void)len;
	atomic_fetch_add(&config_calls, 1);
	atomic_store(&config_entered, true);
	while (atomic_load(&block_config)) usleep(1000);
	return 0;
}

static uint8_t queued[16][FRAME_BYTES];
static size_t lengths[16];
static unsigned head, tail;
unsigned fixture_peek(struct xsk *xs, const uint8_t **frames, size_t *lens, unsigned max)
{
	(void)xs;
	unsigned n = head - tail;
	if (n > max) n = max;
	for (unsigned i = 0; i < n; i++) {
		frames[i] = queued[tail + i];
		lens[i] = lengths[tail + i];
	}
	return n;
}
void fixture_release(struct xsk *xs, unsigned n)
{
	(void)xs;
	tail += n;
}
static int32_t sample(unsigned frame, unsigned channel)
{
	return (int32_t)(10000 + frame * 32 + channel);
}
static size_t packet(uint8_t *frame, unsigned stream, unsigned seq)
{
	const unsigned offsets[] = {0, 8, 16, 24}, channels[] = {8, 8, 8, 8};
	struct aaf_params p = {.stream_id=1+stream, .dst={0x91,0xe0,0xf0,0,0,1},
		.src={2,0,0,0,0,1}, .channels=channels[stream], .frames=6};
	int32_t samples[48];
	for (unsigned f=0; f<6; f++)
		for (unsigned c=0; c<p.channels; c++)
			samples[f*p.channels+c]=sample(seq*6+f, offsets[stream]+c);
	return aaf_build(frame, FRAME_BYTES, &p, (uint8_t)seq, true,
		(uint32_t)(1000000000LL + seq*125000LL), samples);
}
static void exercise(bool xdp, unsigned changed, bool fanout)
{
	struct listener ls = {0};
	struct state st = {0};
	struct milan_dp dp = {0};
	struct playout out = {0};
	const unsigned channels[] = {8,8,8,8};
	out.cfg.channels=32; out.ring_frames=1024;
	out.ring=calloc(1024*32, sizeof(int32_t)); assert(out.ring);
	atomic_store(&out.running,true); atomic_store(&out.next,47950);
	ls.cfg=(struct listener_cfg){.n_streams=4,.out=&out,.dp=&dp,.pto_ns=2000000,
		.interrupt_ns=10000000};
	media_clock_init(&ls.clock);
	dp.n_sinks=4;
	for(unsigned i=0, off=0;i<4;i++) {
		ls.cfg.channels[i]=channels[i]; st.in[i].offset=off;
		dp.sinks[i]=(struct milan_dp_sink){.stream_id=1+i,.dest_mac=0x91e0f0000001ULL,
			.listening=1,.started=1,.bound=1,.binds=1};
		off+=channels[i];
	}
	if (fanout) dp.sinks[1].stream_id=1;
	int pair[2]; assert(socketpair(AF_UNIX,SOCK_DGRAM|SOCK_NONBLOCK,0,pair)==0);
	assert(follow(&ls,&st)==15);
	uint8_t frame[FRAME_BYTES];
	for(unsigned i=0;i<4;i++) {
		if (fanout && i==1) continue;
		size_t n=packet(frame,i,0);
		dispatch(&ls,&st,frame,n,998000000,false);
	}
	// Same-ID rebind must still exclude pre-bind frames from that input.
	// Other inputs share the destination MAC, so destination filtering alone
	// cannot preserve isolation. All channels already have a running ramp.
	dp.sinks[changed].binds++;
	unsigned mask=follow(&ls,&st);
	assert(mask==(1u<<changed)); assert(atomic_load(&out.want)==4);
	head=tail=0;
	for(unsigned seq=1;seq<=2;seq++) for(unsigned i=0;i<4;i++) {
		if (fanout && i==1) continue;
		size_t n=packet(frame,i,seq);
		if(xdp) { memcpy(queued[head],frame,n); lengths[head++]=n; }
		else assert(send(pair[0],frame,n,0)==(ssize_t)n);
	}
	binding_backlog(&ls,&st,pair[1],xdp?(struct xsk *)&ls:NULL,998250000,mask);
	for(unsigned i=0;i<4;i++) {
		if (fanout && i==1) continue;
		size_t n=packet(frame,i,3);
		dispatch(&ls,&st,frame,n,998375000,false);
	}
	for(unsigned i=0,off=0;i<4;off+=channels[i++]) {
		assert(st.in[i].rep.frames_rx==(i==changed?2u:4u));
		assert(st.in[i].rep.seq_mismatch==0);
		assert(st.in[i].rep.underruns==0);
		for(unsigned f=0;f<24;f++) for(unsigned c=0;c<channels[i];c++) {
			int32_t expected=(i==changed && f>=6 && f<18)?0:sample(f,(fanout && i==1 ? 0 : off)+c);
			assert(out.ring[((48000+f)&1023)*32+off+c]==expected);
		}
	}
	// A real skipped packet increments only its input's lifetime diagnostic.
	unsigned target = fanout ? 2 : 0;
	uint64_t gap_before = media_diag_read(target, MEDIA_RX_SEQ_GAP).count;
	uint64_t other_before = media_diag_read(3, MEDIA_RX_SEQ_GAP).count;
	size_t bytes = packet(frame, target, 5);
	dispatch(&ls, &st, frame, bytes, 998625000, false);
	assert(media_diag_read(target, MEDIA_RX_SEQ_GAP).count == gap_before + 1);
	assert(media_diag_read(target, MEDIA_RX_SEQ_GAP).last_ns > 0);
	assert(media_diag_read(3, MEDIA_RX_SEQ_GAP).count == other_before);
	if(xdp) assert(tail==head);
	close(pair[0]); close(pair[1]); free(out.ring);
}
int main(void)
{
	media_diagnostics = true;
	for(unsigned i=0;i<4;i++) { exercise(false,i,false); exercise(true,i,false);
		exercise(false,i,true); exercise(true,i,true); }
	assert(atomic_load(&config_calls)==0); // no kernel configuration in the audio path
#ifndef TEST_SYNC_FILTER
	// Hold the actual configuration worker inside a kernel-call substitute.
	// Receive/rebind/sample writes must finish while it is still blocked.
	struct listener ls = {0};
	struct state st = {0};
	ls.cfg.n_streams=2;
	st.in[0].state=st.in[1].state=L_RUNNING;
	st.in[0].dest_mac=st.in[1].dest_mac=0x91e0f0000001ULL;
	assert(filter_start(&ls)==0);
	atomic_store(&ls.filter->fd, dup(STDOUT_FILENO));
	atomic_store(&block_config,true);
	filter_post(&ls,&st);
	for(unsigned i=0;i<2000 && !atomic_load(&config_entered);i++) usleep(1000);
	assert(atomic_load(&config_entered));
	for(unsigned i=0;i<4;i++) { exercise(false,i,true); exercise(true,i,true); }
	assert(atomic_load(&config_calls)==1);
	// Latest posted destinations win even when posted during a stalled apply.
	st.in[1].state=L_NONE;
	filter_post(&ls,&st);
	atomic_store(&block_config,false);
	for(unsigned i=0;i<2000 && atomic_load(&config_calls)<3;i++) usleep(1000);
	// One shared multicast membership, two filter applies; no sibling drop.
	assert(atomic_load(&config_calls)==3);
	filter_stop(&ls);
#endif
	puts("PASS: bit-exact sibling rebind/fanout on packet and XSK; stale frames excluded; configuration cannot block audio");
}
