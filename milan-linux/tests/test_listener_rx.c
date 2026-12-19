// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_listener_rx.c - the AAF inputs' receive path through listener.c's own
// code: the frames of a bound stream go through dispatch(), the inputs through
// follow(), interruptions() and the report, and their frames into a playout
// ring that a writer here takes on the board's media clock, as playout.c does.
// The writer checks every USB channel bit-exact: each sample of a stream
// carries its stream, channel and sample number, so a lost, repeated or
// misplaced frame shows. The streams are replays of the reference switch test of 12-02
// 19:52 (validation receiver regression): the REFERENCE's AAF stream, 4 channels
// at 48 kHz (0205022001006000), 6 samples a PDU, stamped 2 ms ahead, its media
// clock 11.7 ppm slow against gPTP (the bridge's CRF input measured +11 703 ppb, a
// slower clock positive, and its media clock following it -11 706 ppb, round4
// o1-o6), through a switch that delays each PDU by 150 to 280 us.
//
//   1. Several STREAM_INPUTs bound to one stream (the board at 19:57: sinks 0
//      to 3 on the REFERENCE's stream): each receives and plays every PDU of it,
//      none interrupted. Also when they start listening one after another,
//      as at boot.
//   2. The REFERENCE's stream on CLOCK_SOURCE INTERNAL, gPTP's own 48 kHz: the
//      two media clocks part by a frame every 1.8 s, and the input slips: one
//      STREAM_INTERRUPTED for each slip (Milan v1.2 Table 5.6, "wrong
//      timestamps, buffer overrun/underrun"), about 17 a minute.
//   3. The same stream with the board's media clock following it, as Milan's
//      clock recovery sets the DUT (SET_CLOCK_SOURCE to the input before it
//      demands STREAM_INTERRUPTED 0): through the input's own clock, or
//      through the REFERENCE's CRF on the CRF input. No slip, bit-exact, on all
//      four inputs.
//   4. A narrowed format: the 4-channel stream into an 8-channel input
//      adapted to 4 channels (Hive's adapt, Milan v1.2 5.4.2.7) plays its 4
//      channels and leaves the other 4 silent; into the input left at 8
//      channels it is UNSUPPORTED_FORMAT and plays nothing, without an
//      interruption; a stream narrowed while it plays interrupts it once.
//   5. The input's stream ID also sent by a second talker to another
//      destination (the bench at 12-03 00:11): the input takes its binding's
//      destination's PDUs only, each once, bit-exact.
//   6. LATE_TIMESTAMP for a PDU on the media clock: one drained after its
//      presentation time but still ahead of the playout is played and not
//      counted (the board at PTO 125 us, 12-12); one the playout already
//      passed is counted once. (A PDU held off the media clock counts by its
//      own stamp: sections 7 and 8.)
//   7. A PDU of a locked stream stamped 100 ms in the past (a tester's shifted
//      stamp, on four inputs bound to the stream): one LATE_TIMESTAMP on each
//      input, no other counter moves, the playback bit-exact; one stamped a
//      few frames off the media clock but still ahead (jitter) counts nothing.
//   8. LATE_TIMESTAMP while the playout does not follow gPTP time: gPTP steps
//      back under a stream stamped on time, none counted, though the playout
//      still stands at the old time, also for a stamp only 10 or 20 us ahead;
//      10 or 20 us in the past, it counts; the playout idle in its USB
//      back-off, a PDU stamped in the past counted, jitter and a late drain not.
//   9. The stream-port loopback's Loopback In 02 (the port's last cluster)
//      moved to another channel of the same stream in one change of the maps,
//      as a controller's REMOVE and ADD inside one read of the datapath block:
//      what the line held of the first channel is void at once, so the talker
//      reads nothing of it after the move (docs/avb-loopback.md, Silence).
//  10. The loopback fed through a port from another port's stream, and cut at
//      once: two inputs, port 0's Loopback In 01 fed from STREAM_INPUT 1 and
//      port 1's Loopback In 02 from STREAM_INPUT 0. Nothing is written before
//      the input locks. Then, one at a time from the locked state, Loopback In
//      01's source goes: its route removed, moved to the other input, an mr
//      toggle, a jump of its stamps, an unbind, an interruption. The talker's
//      next slot, read right after the change is applied (map_seq, the
//      report) and before any other PDU, has nothing of the old source, and
//      Loopback In 02 plays on. A new source on the other input is written
//      from its first PDU.

#include "../src/listener.c"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#define T0 1700000000000000000ll        // gPTP ns, a multiple of 125 us
#define TICK 125000ll                   // the listener's AF_XDP tick
#define PTO_NS 2000000ll
#define USB_CH 32u
#define RING_FRAMES 4096u
#define RESET_FRAMES 48                 // playout.c: 1 ms off its time, the playout is placed again,
#define BACKOFF_NS 100000000ll          // after this long idle
#define FMT_4CH 0x0205022001006000ull   // Milan v1.2 Table 6.2
#define FMT_8CH 0x0205022002006000ull
#define REFERENCE_SID 0x0200000000120000ull // the REFERENCE's AAF stream on the reference switch (board test, 19:57)
#define REFERENCE_DMAC 0x91e0f0000012ull
#define REFERENCE_PPM -11.703               // its media clock against gPTP, a faster one positive
#define OTHER_SID 0x0200000000130000ull     // a second talker's stream, for the loopback's crossed source
#define OTHER_DMAC 0x91e0f0000013ull

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

// ---- the board: the listener, its datapath block, the playout ring, the media clock

static struct listener ls;
static struct state st;
static struct milan_dp dpb;
static struct playout pob;
static struct media_ref refs[1 + MILAN_MEDIA_MAX_AAF]; // [0] the CRF input's, [1 + k] AAF input k's
static struct media_clock mc;
static unsigned clock_source;
static int64_t now_ns;

// The writer's view of each USB channel: what it should carry, what it took
struct usb_ch {
	int tag;                        // the stream it plays, -1 for none
	unsigned chan;                  // that stream's channel
	bool started;
	uint32_t last;                  // the last sample number taken
	uint64_t frames;                // non-silent frames taken
	uint64_t holes;                 // silent frames after the first sample
	uint64_t slips;                 // sample numbers out of sequence
	uint64_t wrong;                 // a sample of another stream or channel
};
static struct usb_ch usb[USB_CH];
static int64_t wpos;
static bool wrun;
static int64_t wresume;                 // idle until then

// inputs with these runs of USB channels, as listener_main sets them up
static void setup(unsigned n, const unsigned *runs)
{
	free(pob.ring);
	memset(&ls, 0, sizeof ls);
	memset(&st, 0, sizeof st);
	memset(&dpb, 0, sizeof dpb);
	memset(&pob, 0, sizeof pob);
	memset(refs, 0, sizeof refs);
	memset(usb, 0, sizeof usb);
	for (unsigned u = 0; u < USB_CH; ++u) {
		usb[u].tag = -1;
	}
	pob.cfg.channels = USB_CH;
	pob.ring_frames = RING_FRAMES;
	pob.ring = calloc((size_t)RING_FRAMES * USB_CH, sizeof(int32_t));
	// the USB host settled: the playout's servo holds
	shmblk_begin(&pob.live);
	pob.live.p.active = 1;
	pob.live.p.locked = 1;
	shmblk_end(&pob.live);
	ls.cfg.n_streams = n;
	ls.cfg.pto_ns = (uint32_t)PTO_NS;
	ls.cfg.interrupt_ns = 10000000;
	ls.cfg.cpu = -1;
	ls.cfg.xsk_queue = -1;
	ls.cfg.out = &pob;
	ls.cfg.dp = &dpb;
	ls.cfg.refs = &refs[1];
	ls.cfg.mc = &mc;
	media_clock_init(&mc);
	media_clock_init(&ls.clock);
	clock_source = MEDIA_CLOCK_INTERNAL;
	for (unsigned i = 0, off = 0; i < n; ++i) {
		ls.cfg.channels[i] = runs[i];
		st.in[i].offset = off;
		st.in[i].ch_now = runs[i];
		st.in[i].ref = &refs[1 + i];
		for (unsigned j = 0; j < runs[i]; ++j) {
			add_route(&st.in[i], j, off + j);
		}
		off += runs[i];
		st.in[i].rep.pitch = 1000000;
		milan_counters_zero(&st.in[i].rep.milan, &st.in[i].obs, 0, MILAN_OBS_CLASS_A_NS);
		st.in[i].rep.milan.valid = MILAN_SI_VALID;
	}
	dpb.n_sinks = n + 1;            // the CRF input after the AAF inputs
	now_ns = T0;
	wrun = false;
	wresume = 0;
}

static void sink_set(unsigned k, uint64_t sid, uint64_t dmac, uint64_t format)
{
	dpb.sinks[k] = (struct milan_dp_sink){.stream_id = sid, .dest_mac = dmac, .vlan_id = 2, .listening = 1,
					      .bound = 1, .binds = dpb.sinks[k].binds + 1, .format = format, .started = 1};
	follow(&ls, &st);
}

// USB channels off..off+n-1 carry channels 0..n-1 of the stream tagged `tag`
static void expect_usb(unsigned off, unsigned n, int tag)
{
	for (unsigned j = 0; j < n; ++j) {
		usb[off + j] = (struct usb_ch){.tag = tag, .chan = j};
	}
}

// ---- the talkers

// a sample: its stream's tag, its channel, its sample number (24 bits, from 1)
static int32_t sample_of(int tag, unsigned chan, uint64_t s)
{
	return (int32_t)((((uint32_t)(s + 1u) & 0xFFFFFFu) << 8) | ((uint32_t)tag & 0xFu) << 4 | (chan & 0xFu));
}

struct talker {
	bool on;
	int tag;
	uint64_t sid;
	uint64_t dmac;
	unsigned ch;
	uint8_t seq;
	bool mr;
	int64_t t0;                     // the presentation time of sample 0
	long double period;             // ns a sample, on the talker's media clock
	uint64_t s;                     // the next PDU's first sample
	uint64_t sent;
	uint64_t tu_from, tu_to;        // PDUs [tu_from, tu_to) carry tu (the REFERENCE's, around a GM change)
	int64_t shift_ns;               // added to the AVTP timestamp of its next shift_n PDUs (a tester's shifted stamp)
	unsigned shift_n;
	int64_t last_arrival;
	uint32_t rng;
};

static struct talker tk[2];

// a talker whose first PDU leaves now, its media clock `ppm` off gPTP
static void talker_start(struct talker *t, int tag, uint64_t sid, uint64_t dmac, unsigned ch, double ppm)
{
	*t = (struct talker){.on = true, .tag = tag, .sid = sid, .dmac = dmac, .ch = ch, .t0 = now_ns + PTO_NS,
			     .period = 1e9L / 48000.0L / (1.0L + (long double)ppm * 1e-6L), .rng = 12345u + (unsigned)tag};
}

static int64_t pres_of(const struct talker *t, uint64_t s)
{
	return t->t0 + (int64_t)llroundl((long double)s * t->period);
}

// the switch's delay: 150 to 280 us, a stream's PDUs kept in their order
static int64_t arrival_of(struct talker *t)
{
	t->rng = t->rng * 1103515245u + 12345u;
	int64_t a = pres_of(t, t->s) - PTO_NS + 150000 + (int64_t)((t->rng >> 8) % 130000u);
	return a > t->last_arrival ? a : t->last_arrival + 1;
}

// the talker's next PDU, drained by the receive at `now`, through dispatch()
static void talker_pdu(struct talker *t, int64_t now)
{
	int32_t samples[6 * 8];
	for (unsigned i = 0; i < 6; ++i) {
		for (unsigned j = 0; j < t->ch; ++j) {
			samples[i * t->ch + j] = sample_of(t->tag, j, t->s + i);
		}
	}
	struct aaf_params p = {.stream_id = t->sid, .vlan_tci = (3u << 13) | 2u, .mr = t->mr,
			       .tu = t->sent >= t->tu_from && t->sent < t->tu_to, .channels = t->ch, .frames = 6};
	for (int b = 5; b >= 0; --b) {
		p.dst[5 - b] = (uint8_t)(t->dmac >> (8 * b));
	}
	p.src[0] = 0x3c;
	uint8_t frame[1600];
	int64_t stamp = pres_of(t, t->s);
	if (t->shift_n > 0u) {
		stamp += t->shift_ns;
		t->shift_n--;
	}
	size_t len = aaf_build(frame, sizeof frame, &p, t->seq, true, (uint32_t)stamp, samples);
	dispatch(&ls, &st, frame, len, now, true);
	t->seq++;
	t->s += 6;
	t->sent++;
}

// the talker's PDUs that reach the board by now
static void talker_send(struct talker *t, int64_t now)
{
	while (t->on) {
		uint32_t keep = t->rng;
		int64_t a = arrival_of(t);
		if (a > now) {
			t->rng = keep;
			return;
		}
		t->last_arrival = a;
		talker_pdu(t, now);
	}
}

// The REFERENCE's CRF, as the CRF input's receive path publishes it (crf_rx.c
// ref_point): one point every 96 samples of its media clock, locked after 25
struct crf_ref {
	bool on;
	struct talker *of;              // the AAF talker whose media clock it carries
	uint64_t events;
};
static struct crf_ref crf;

static void crf_send(int64_t now)
{
	while (crf.on) {
		int64_t ts = pres_of(crf.of, crf.events * 96u);
		if (ts - PTO_NS + 200000 > now) {
			return;
		}
		media_ref_point(&refs[0], crf.events == 0u, crf.events >= 25u, ts, crf.events * 96u);
		crf.events++;
	}
}

// ---- the playout's writer, as playout.c takes the ring: a frame at its
// presentation time, none presented after the listener's last drain

static void take_cell(const int32_t *cell)
{
	for (unsigned u = 0; u < USB_CH; ++u) {
		struct usb_ch *c = &usb[u];
		uint32_t v = (uint32_t)cell[u];
		if (v == 0u) {
			c->holes += c->started ? 1u : 0u;
			continue;
		}
		if (c->tag < 0 || (int)((v >> 4) & 0xFu) != c->tag || (v & 0xFu) != c->chan) {
			c->wrong++;
			continue;
		}
		uint32_t s = v >> 8;
		if (c->started && s != ((c->last + 1u) & 0xFFFFFFu)) {
			c->slips++;
		}
		c->started = true;
		c->last = s;
		c->frames++;
	}
}

// the USB host stops taking frames: the playout is idle, then placed again
static void writer_stop(int64_t now)
{
	atomic_store(&pob.running, false);
	wrun = false;
	wresume = now + BACKOFF_NS;
}

// just after a drain at `now`
static void writer(int64_t now)
{
	if (!wrun && now < wresume) {
		return;
	}
	if (!wrun) {
		memset(pob.ring, 0, sizeof(int32_t) * RING_FRAMES * USB_CH);
		wpos = media_clock_frame_at(&ls.clock, now) + 1;
		atomic_store(&pob.next, wpos);
		atomic_store(&pob.running, true);
		wrun = true;
		return;
	}
	int64_t end = media_clock_frame_at(&ls.clock, now);
	if (end - wpos > RESET_FRAMES || wpos - end > RESET_FRAMES) {
		writer_stop(now);
		return;
	}
	for (; wpos < end; ++wpos) {
		int32_t *cell = &pob.ring[(size_t)((uint64_t)wpos & (RING_FRAMES - 1u)) * USB_CH];
		take_cell(cell);
		memset(cell, 0, sizeof(int32_t) * USB_CH);
		atomic_store(&pob.next, wpos + 1);
	}
}

// ---- the board's threads, tick by tick

static void tick(void)
{
	now_ns += TICK;
	media_clock_read(&mc, &ls.clock);
	crf_send(now_ns);
	for (unsigned i = 0; i < 2; ++i) {
		talker_send(&tk[i], now_ns);
	}
	interruptions(&ls, &st, now_ns);
	writer(now_ns);
	if ((now_ns - T0) % 10000000 == 0) {
		follow(&ls, &st);
	}
	if ((now_ns - T0) % 50000000 == 0) {
		for (unsigned i = 0; i < ls.cfg.n_streams; ++i) {
			milan_obs_close(&st.in[i].obs, &st.in[i].rep.milan, -1);
		}
		report_interval(&ls, &st);
	}
	if ((now_ns - T0) % 100000000 == 0) {
		// milan-mediad's main loop (follow_clock_source)
		const struct media_ref *ref = clock_source == MEDIA_CLOCK_CRF ? &refs[0]
					      : clock_source >= MEDIA_CLOCK_AAF0 ? &refs[1 + clock_source - MEDIA_CLOCK_AAF0]
					      : NULL;
		media_clock_follow(&mc, clock_source, ref, now_ns);
	}
}

static void run_ms(unsigned ms)
{
	for (unsigned n = 0; n < ms * 8u; ++n) {
		tick();
	}
}

static uint32_t q(unsigned k, unsigned quadlet)
{
	return st.in[k].rep.milan.value[quadlet];
}

static void reset_talkers(void)
{
	memset(tk, 0, sizeof tk);
	memset(&crf, 0, sizeof crf);
}

// ---- 1. several inputs bound to one stream

static void test_fanout(void)
{
	const unsigned runs[4] = {8, 8, 8, 8};
	setup(4, runs);
	reset_talkers();
	// the board at 19:57: sinks 0 to 3 adapted to 4 channels, all on the REFERENCE's stream
	for (unsigned k = 0; k < 4; ++k) {
		sink_set(k, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
		expect_usb(st.in[k].offset, 4, 1);
	}
	// on the board's media clock, as the peer's stream is: only the fan-out is tested here
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(10000);
	char d[256];
	for (unsigned k = 0; k < 4; ++k) {
		const struct usb_ch *c = &usb[st.in[k].offset];
		snprintf(d, sizeof d,
			 "input %u: FRAMES_RX %u of %llu PDUs sent, STREAM_INTERRUPTED %u, active %u, USB ch %u: %llu frames, "
			 "%llu slips, %llu holes",
			 k, q(k, MILAN_SI_FRAMES_RX), (unsigned long long)tk[0].sent, q(k, MILAN_SI_STREAM_INTERRUPTED),
			 st.in[k].rep.active, st.in[k].offset, (unsigned long long)c->frames,
			 (unsigned long long)c->slips, (unsigned long long)c->holes);
		check("one stream bound to four inputs: each receives every PDU and plays it, bit-exact",
		      q(k, MILAN_SI_FRAMES_RX) == tk[0].sent && q(k, MILAN_SI_STREAM_INTERRUPTED) == 0u &&
			      st.in[k].rep.active == 1u && c->frames > 470000u && c->slips == 0u && c->holes == 0u &&
			      c->wrong == 0u,
		      d);
	}
	uint64_t silent = 0;
	for (unsigned u = 4; u < 8; ++u) {
		silent += usb[u].frames + usb[u].wrong + usb[8 + u].frames + usb[8 + u].wrong;
	}
	snprintf(d, sizeof d, "%llu samples on USB 4-7 and 12-15", (unsigned long long)silent);
	check("a 4-channel stream on the two 8-channel inputs: their channels 4-7 silent", silent == 0u, d);

	// as at boot: sink 1 listens first, sink 0 a second later, on the same stream
	setup(2, runs);
	reset_talkers();
	sink_set(1, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	expect_usb(st.in[1].offset, 4, 1);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(1000);
	uint64_t before = tk[0].sent;
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	expect_usb(0, 4, 1);
	run_ms(2000);
	snprintf(d, sizeof d,
		 "input 1: STREAM_INTERRUPTED %u, FRAMES_RX %u of %llu; input 0: FRAMES_RX %u of %llu, STREAM_INTERRUPTED %u; "
		 "USB 4: %llu slips %llu holes",
		 q(1, MILAN_SI_STREAM_INTERRUPTED), q(1, MILAN_SI_FRAMES_RX), (unsigned long long)tk[0].sent,
		 q(0, MILAN_SI_FRAMES_RX), (unsigned long long)(tk[0].sent - before), q(0, MILAN_SI_STREAM_INTERRUPTED),
		 (unsigned long long)usb[8].slips, (unsigned long long)usb[8].holes);
	check("a second input binding the same stream later: the first plays on, not interrupted",
	      q(1, MILAN_SI_STREAM_INTERRUPTED) == 0u && q(1, MILAN_SI_FRAMES_RX) == tk[0].sent &&
		      q(0, MILAN_SI_STREAM_INTERRUPTED) == 0u && usb[8].slips == 0u && usb[8].holes == 0u,
	      d);

	// a PDU of the stream in another subtype reaches both inputs (UNSUPPORTED_FORMAT on each)
	uint8_t other[64] = {0};
	for (int b = 5; b >= 0; --b) {
		other[5 - b] = (uint8_t)(REFERENCE_DMAC >> (8 * b));
	}
	other[12] = 0x22;
	other[13] = 0xF0;
	other[14] = 0x04;               // CRF
	other[15] = 0x80;               // sv
	for (int b = 7; b >= 0; --b) {
		other[18 + 7 - b] = (uint8_t)(REFERENCE_SID >> (8 * b));
	}
	uint64_t u0 = st.in[0].rep.unsupported_format, u1 = st.in[1].rep.unsupported_format;
	dispatch(&ls, &st, other, sizeof other, now_ns, true);
	snprintf(d, sizeof d, "unsupported_format: input 0 +%llu, input 1 +%llu",
		 (unsigned long long)(st.in[0].rep.unsupported_format - u0),
		 (unsigned long long)(st.in[1].rep.unsupported_format - u1));
	check("a PDU of the stream in another subtype: counted by both inputs bound to it",
	      st.in[0].rep.unsupported_format == u0 + 1u && st.in[1].rep.unsupported_format == u1 + 1u, d);

	// the CRF input bound to the same AAF stream: it receives its PDUs too (crf_rx.h,
	// crf_rx_others), in another format than its own
	static struct crf_rx_others others;
	memset(&others, 0, sizeof others);
	atomic_store(&others.dest_mac, REFERENCE_DMAC);
	atomic_store(&others.stream_id, REFERENCE_SID);
	ls.cfg.crf_others = &others;
	uint64_t sent = tk[0].sent, a0 = st.in[0].rep.frames_rx;
	run_ms(1);
	snprintf(d, sizeof d, "%llu AAF PDUs: input 0 took %llu, the CRF input was posted %u",
		 (unsigned long long)(tk[0].sent - sent), (unsigned long long)(st.in[0].rep.frames_rx - a0),
		 atomic_load(&others.head));
	check("an AAF PDU of the stream the CRF input is bound to, an AAF input bound to it too: both receive it",
	      tk[0].sent > sent && st.in[0].rep.frames_rx - a0 == tk[0].sent - sent &&
		      atomic_load(&others.head) == (unsigned)(tk[0].sent - sent),
	      d);
	ls.cfg.crf_others = NULL;
}

// ---- 2 and 3. the REFERENCE's stream, on INTERNAL and following its clock

static void reference_run(unsigned n_inputs, unsigned source, unsigned secs, const char *what, bool expect_slips)
{
	const unsigned runs[4] = {8, 8, 8, 8};
	setup(4, runs);
	reset_talkers();
	// clock recovery's order: SET_CLOCK_SOURCE, then the bind
	clock_source = source;
	dpb.clock_source = source;
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, REFERENCE_PPM);
	// tu on 8 PDUs at 30 s, as the REFERENCE set it on its CRF around a gPTP event (77 in 843 291)
	tk[0].tu_from = 240000;
	tk[0].tu_to = 240008;
	if (source == MEDIA_CLOCK_CRF) {
		crf = (struct crf_ref){.on = true, .of = &tk[0]};
	}
	for (unsigned k = 4 - n_inputs; k < 4; ++k) {
		sink_set(k, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
		expect_usb(st.in[k].offset, 4, 1);
	}
	run_ms(secs * 1000u);
	char d[320];
	for (unsigned k = 4 - n_inputs; k < 4; ++k) {
		const struct usb_ch *c = &usb[st.in[k].offset];
		uint32_t si = q(k, MILAN_SI_STREAM_INTERRUPTED);
		snprintf(d, sizeof d,
			 "input %u: STREAM_INTERRUPTED %u, jumps %llu, FRAMES_RX %u of %llu, MEDIA_LOCKED %u MEDIA_UNLOCKED %u, "
			 "USB ch %u: %llu frames %llu slips %llu holes; media clock rate %lld ppb, locked %u, restarts %llu",
			 k, si, (unsigned long long)st.in[k].rep.jumps, q(k, MILAN_SI_FRAMES_RX),
			 (unsigned long long)tk[0].sent, q(k, MILAN_SI_MEDIA_LOCKED), q(k, MILAN_SI_MEDIA_UNLOCKED),
			 st.in[k].offset, (unsigned long long)c->frames, (unsigned long long)c->slips,
			 (unsigned long long)c->holes, (long long)media_clock_rate_ppb(&ls.clock), ls.clock.locked,
			 (unsigned long long)mc.restarts);
		if (expect_slips) {
			// 11.7 ppm: a frame of drift every 1.78 s; a slip once the PDU lands
			// two frames off, every 1.5 to 2.5 frames: 13 to 22 in 60 s
			double drift = secs * 48000.0 * fabs(REFERENCE_PPM) * 1e-6; // frames in the run
			uint32_t lo = (uint32_t)(drift / 2.5), hi = (uint32_t)(drift / 1.5) + 1u;
			// each one shows on the USB channel: samples out of sequence (a talker
			// faster than the media clock, an overrun) or a gap (a slower one, the
			// REFERENCE's, an underrun)
			check(what, si >= lo && si <= hi && si == st.in[k].rep.jumps && c->slips + c->holes >= si && c->wrong == 0u,
			      d);
		} else {
			// and synchronized on the media clock at the end (Milan v1.2 Table 5.6)
			check(what,
			      si == 0u && st.in[k].rep.jumps == 0u && q(k, MILAN_SI_FRAMES_RX) == tk[0].sent && c->slips == 0u &&
				      c->holes == 0u && c->wrong == 0u && c->frames > (uint64_t)secs * 47000u &&
				      ls.clock.locked == 1u && st.in[k].rep.locked == 1u &&
				      q(k, MILAN_SI_MEDIA_LOCKED) == q(k, MILAN_SI_MEDIA_UNLOCKED) + 1u,
			      d);
		}
	}
}

// ---- 4. a narrowed format

static void test_narrowed(void)
{
	const unsigned runs[4] = {8, 8, 8, 8};
	char d[256];

	// a. input 0 (8 channels) adapted to 4, its dynamic map pruned to channels 0-3
	setup(4, runs);
	reset_talkers();
	dpb.n_ports = 4;
	for (unsigned p = 0; p < 4; ++p) {
		unsigned rows = p == 0 ? 4u : runs[p];
		dpb.input_maps[p].count = (uint16_t)rows;
		for (unsigned r = 0; r < rows; ++r) {
			dpb.input_maps[p].rows[r] = (struct milan_dp_mapping){(uint16_t)p, (uint16_t)r, (uint16_t)r, 0};
		}
	}
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	expect_usb(0, 4, 1);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(5000);
	uint64_t leak = 0;
	for (unsigned u = 4; u < USB_CH; ++u) {
		leak += usb[u].frames + usb[u].wrong;
	}
	snprintf(d, sizeof d,
		 "USB 0: %llu frames %llu slips %llu holes; USB 4-31: %llu samples; STREAM_INTERRUPTED %u, UNSUPPORTED_FORMAT %u",
		 (unsigned long long)usb[0].frames, (unsigned long long)usb[0].slips, (unsigned long long)usb[0].holes,
		 (unsigned long long)leak, q(0, MILAN_SI_STREAM_INTERRUPTED), q(0, MILAN_SI_UNSUPPORTED_FORMAT));
	check("a 4-channel stream into an 8-channel input adapted to 4: channels 0-3 bit-exact, 4-7 silent",
	      usb[0].frames > 230000u && usb[3].frames == usb[0].frames && usb[0].slips == 0u && usb[0].holes == 0u &&
		      leak == 0u && q(0, MILAN_SI_STREAM_INTERRUPTED) == 0u && q(0, MILAN_SI_UNSUPPORTED_FORMAT) == 0u,
	      d);

	// b. the input left at 8 channels: another format, nothing played, no interruption
	setup(4, runs);
	reset_talkers();
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_8CH);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(2000);
	leak = 0;
	for (unsigned u = 0; u < USB_CH; ++u) {
		leak += usb[u].frames + usb[u].wrong;
	}
	snprintf(d, sizeof d, "FRAMES_RX %u of %llu, UNSUPPORTED_FORMAT %u, STREAM_INTERRUPTED %u, active %u, played %llu",
		 q(0, MILAN_SI_FRAMES_RX), (unsigned long long)tk[0].sent, q(0, MILAN_SI_UNSUPPORTED_FORMAT),
		 q(0, MILAN_SI_STREAM_INTERRUPTED), st.in[0].rep.active, (unsigned long long)leak);
	check("a 4-channel stream into an input at 8 channels: UNSUPPORTED_FORMAT, nothing played, not interrupted",
	      q(0, MILAN_SI_FRAMES_RX) == tk[0].sent && q(0, MILAN_SI_UNSUPPORTED_FORMAT) > 1000u &&
		      q(0, MILAN_SI_STREAM_INTERRUPTED) == 0u && st.in[0].rep.active == 0u && leak == 0u,
	      d);

	// c. an 8-channel stream playing, then narrowed to 4 by its talker: one interruption
	setup(4, runs);
	reset_talkers();
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_8CH);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 8, 0.0);
	run_ms(1000);
	uint32_t si1 = q(0, MILAN_SI_STREAM_INTERRUPTED);
	tk[0].ch = 4;
	run_ms(3000);
	snprintf(d, sizeof d, "STREAM_INTERRUPTED %u before, %u after 3 s of 4-channel PDUs; active %u", si1,
		 q(0, MILAN_SI_STREAM_INTERRUPTED), st.in[0].rep.active);
	check("a stream narrowed under an 8-channel input that plays it: interrupted once, then not again",
	      si1 == 0u && q(0, MILAN_SI_STREAM_INTERRUPTED) == 1u && st.in[0].rep.active == 0u, d);
}

// ---- 5. a second talker of the same stream ID, to another destination
//
// Two talkers use the same synthetic stream ID with different destinations
// and channel counts. The bridge's Ethernet interface is
// promiscuous (the control relay), and the AF_XDP steering takes every AAF PDU
// on its queue whatever its destination, so both reached dispatch(): FRAMES_RX
// doubled, with SEQ_NUM_MISMATCH and UNSUPPORTED_FORMAT once a PDU. Stream IDs
// are unique on a correct network (IEEE 1722-2016 4.4.4.2), but an input
// takes its binding's stream: the stream ID and the destination the binding
// named, as the packet socket's filter already does on its path.

#define ROGUE_DMAC 0x91e0f0000013ull

static void test_destination(void)
{
	const unsigned runs[4] = {8, 8, 8, 8};
	setup(1, runs);
	reset_talkers();
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	expect_usb(0, 4, 1);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	talker_start(&tk[1], 2, REFERENCE_SID, ROGUE_DMAC, 8, 0.0);
	run_ms(3000);
	char d[256];
	snprintf(d, sizeof d,
		 "FRAMES_RX %u for %llu sent to the bound destination (%llu to the other), SEQ_NUM_MISMATCH %u, "
		 "UNSUPPORTED_FORMAT %u, STREAM_INTERRUPTED %u; USB 0: %llu frames, %llu slips, %llu holes, %llu wrong",
		 q(0, MILAN_SI_FRAMES_RX), (unsigned long long)tk[0].sent, (unsigned long long)tk[1].sent,
		 q(0, MILAN_SI_SEQ_NUM_MISMATCH), q(0, MILAN_SI_UNSUPPORTED_FORMAT), q(0, MILAN_SI_STREAM_INTERRUPTED),
		 (unsigned long long)usb[0].frames, (unsigned long long)usb[0].slips, (unsigned long long)usb[0].holes,
		 (unsigned long long)usb[0].wrong);
	check("the input's stream ID also sent to another destination: the input takes only its binding's "
	      "destination's PDUs, each once, and plays them bit-exact",
	      q(0, MILAN_SI_FRAMES_RX) == tk[0].sent && tk[1].sent > 20000u && q(0, MILAN_SI_SEQ_NUM_MISMATCH) == 0u &&
		      q(0, MILAN_SI_UNSUPPORTED_FORMAT) == 0u && q(0, MILAN_SI_STREAM_INTERRUPTED) == 0u &&
		      usb[0].frames > 140000u && usb[0].slips == 0u && usb[0].holes == 0u && usb[0].wrong == 0u,
	      d);

	// the CRF input bound to the stream at the first destination: only its PDUs are posted to it
	static struct crf_rx_others others;
	memset(&others, 0, sizeof others);
	atomic_store(&others.dest_mac, REFERENCE_DMAC);
	atomic_store(&others.stream_id, REFERENCE_SID);
	ls.cfg.crf_others = &others;
	uint64_t sent0 = tk[0].sent, sent1 = tk[1].sent;
	run_ms(2);
	snprintf(d, sizeof d, "posted %u for %llu PDUs to its destination and %llu to the other",
		 atomic_load(&others.head), (unsigned long long)(tk[0].sent - sent0),
		 (unsigned long long)(tk[1].sent - sent1));
	check("the CRF input bound to the stream ID at one destination: the AAF PDUs to it posted, those to the other "
	      "not", tk[1].sent > sent1 && atomic_load(&others.head) == (unsigned)(tk[0].sent - sent0), d);
	ls.cfg.crf_others = NULL;
}

// ---- 6. LATE_TIMESTAMP: a PDU that cannot be presented (Milan v1.2 Table 5.6;
// IEEE 1722.1-2021 Table 7-157, "timestamp in the past"; IEEE 1722-2016 E.2.10:
// a PDU that cannot be utilized). The receive drains its ring each tick, so a
// PDU can be drained after its presentation time though its frames are not yet
// taken: it is played, and not late. One whose frames the playout already took
// is lost, and counted.

static void test_late(void)
{
	const unsigned runs[4] = {8, 8, 8, 8};
	setup(1, runs);
	reset_talkers();
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	expect_usb(0, 4, 1);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(500);
	tk[0].on = false;               // its next PDUs by hand
	struct input *in = &st.in[0];
	milan_obs_close(&in->obs, &in->rep.milan, -1);
	uint32_t late0 = q(0, MILAN_SI_LATE_TIMESTAMP);
	uint64_t raw0 = in->rep.late_timestamp, under0 = in->rep.underruns;

	// a. drained 30 us after its presentation time, its frames not yet taken
	uint64_t s = tk[0].s;
	int64_t pres = pres_of(&tk[0], s), f = media_clock_frame_at(&ls.clock, pres);
	while (now_ns + TICK < pres) {
		tick();
	}
	bool ahead = f >= atomic_load(&pob.next) + (int64_t)playout_guard(&pob.cfg);
	talker_pdu(&tk[0], pres + 30000);
	milan_obs_close(&in->obs, &in->rep.milan, -1);
	int32_t cell = pob.ring[(size_t)((uint64_t)f & (RING_FRAMES - 1u)) * USB_CH];
	char d[256];
	snprintf(d, sizeof d, "frames ahead of the writer %d, played %d, LATE_TIMESTAMP %u -> %u (raw %llu -> %llu), "
		 "underruns %llu -> %llu", ahead, cell == sample_of(1, 0, s), late0, q(0, MILAN_SI_LATE_TIMESTAMP),
		 (unsigned long long)raw0, (unsigned long long)in->rep.late_timestamp, (unsigned long long)under0,
		 (unsigned long long)in->rep.underruns);
	check("a PDU drained after its presentation time, its frames still ahead of the playout: played, "
	      "no LATE_TIMESTAMP",
	      ahead && cell == sample_of(1, 0, s) && q(0, MILAN_SI_LATE_TIMESTAMP) == late0 &&
		      in->rep.late_timestamp == raw0 && in->rep.underruns == under0,
	      d);

	// b. the next one, drained as late, its frames already taken by the playout: lost, counted
	pres = pres_of(&tk[0], tk[0].s);
	f = media_clock_frame_at(&ls.clock, pres);
	atomic_store(&pob.next, f + 6);
	talker_pdu(&tk[0], pres + 30000);
	milan_obs_close(&in->obs, &in->rep.milan, -1);
	snprintf(d, sizeof d, "LATE_TIMESTAMP %u -> %u (raw %llu -> %llu), underruns %llu -> %llu", late0,
		 q(0, MILAN_SI_LATE_TIMESTAMP), (unsigned long long)raw0, (unsigned long long)in->rep.late_timestamp,
		 (unsigned long long)under0, (unsigned long long)in->rep.underruns);
	check("a PDU whose frames the playout already took: lost (6 underruns), one LATE_TIMESTAMP",
	      q(0, MILAN_SI_LATE_TIMESTAMP) == late0 + 1u && in->rep.late_timestamp == raw0 + 1u &&
		      in->rep.underruns == under0 + 6u,
	      d);
}

// ---- 7. LATE_TIMESTAMP for one PDU stamped in the past on a locked stream
//
// One PDU's stamp off the media clock after a run on it is held where the
// stream leaves off and played there; a held PDU whose own presentation time
// the playout has already passed is late all the same, counted once (the
// tester's avtp_timestamp shifted 100 ms back). Stamps a few frames off but
// still ahead of the playout are not late.

static void shift_one(int64_t shift_ns, const char *what, uint32_t late_add)
{
	uint32_t v0[4][MILAN_COUNTERS];
	uint64_t raw0[4], jumps0[4];
	uint64_t slips0[4], holes0[4], wrong0[4];
	for (unsigned k = 0; k < 4; ++k) {
		milan_obs_close(&st.in[k].obs, &st.in[k].rep.milan, -1);
		memcpy(v0[k], st.in[k].rep.milan.value, sizeof v0[k]);
		raw0[k] = st.in[k].rep.late_timestamp;
		jumps0[k] = st.in[k].rep.jumps;
		slips0[k] = usb[st.in[k].offset].slips;
		holes0[k] = usb[st.in[k].offset].holes;
		wrong0[k] = usb[st.in[k].offset].wrong;
	}
	tk[0].shift_ns = shift_ns;
	tk[0].shift_n = 1;
	run_ms(1000);
	char d[256];
	for (unsigned k = 0; k < 4; ++k) {
		milan_obs_close(&st.in[k].obs, &st.in[k].rep.milan, -1);
		unsigned moved = 0;
		for (unsigned i = 0; i < MILAN_COUNTERS; ++i) {
			if (i != MILAN_SI_FRAMES_RX && i != MILAN_SI_LATE_TIMESTAMP &&
			    st.in[k].rep.milan.value[i] != v0[k][i]) {
				++moved;
			}
		}
		snprintf(d, sizeof d,
			 "input %u: LATE_TIMESTAMP %u -> %u (raw %llu -> %llu), other quadlets moved %u, "
			 "jumps %llu -> %llu, USB ch %u: %llu slips, %llu holes, %llu wrong",
			 k, v0[k][MILAN_SI_LATE_TIMESTAMP], q(k, MILAN_SI_LATE_TIMESTAMP),
			 (unsigned long long)raw0[k], (unsigned long long)st.in[k].rep.late_timestamp, moved,
			 (unsigned long long)jumps0[k], (unsigned long long)st.in[k].rep.jumps, st.in[k].offset,
			 (unsigned long long)(usb[st.in[k].offset].slips - slips0[k]),
			 (unsigned long long)(usb[st.in[k].offset].holes - holes0[k]),
			 (unsigned long long)(usb[st.in[k].offset].wrong - wrong0[k]));
		check(what,
		      q(k, MILAN_SI_LATE_TIMESTAMP) == v0[k][MILAN_SI_LATE_TIMESTAMP] + late_add &&
			      st.in[k].rep.late_timestamp == raw0[k] + late_add && moved == 0 &&
			      st.in[k].rep.jumps == jumps0[k] && usb[st.in[k].offset].slips == slips0[k] &&
			      usb[st.in[k].offset].holes == holes0[k] && usb[st.in[k].offset].wrong == wrong0[k],
		      d);
	}
}

static void test_late_shift(void)
{
	const unsigned runs[4] = {8, 8, 8, 8};
	setup(4, runs);
	reset_talkers();
	clock_source = MEDIA_CLOCK_AAF0 + 0;
	dpb.clock_source = MEDIA_CLOCK_AAF0 + 0;
	for (unsigned k = 0; k < 4; ++k) {
		sink_set(k, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
		expect_usb(st.in[k].offset, 4, 1);
	}
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(3000);
	shift_one(-100000000,
		  "a PDU of a locked stream stamped 100 ms in the past: one LATE_TIMESTAMP, nothing else moves, bit-exact",
		  1u);
	shift_one(-100000000, "a second such PDU a second later: one more LATE_TIMESTAMP", 1u);
	shift_one(62500, "a PDU stamped 3 frames late on the media clock, still ahead of the playout: no LATE_TIMESTAMP",
		  0u);
	shift_one(-62500,
		  "a PDU stamped 3 frames early on the media clock, still ahead of the playout: no LATE_TIMESTAMP", 0u);
}

// ---- 8. LATE_TIMESTAMP while the playout does not follow gPTP time

// the board's and the talker's gPTP time steps by step_ns, between two drains
static void gptp_step(int64_t step_ns)
{
	now_ns += step_ns;
	tk[0].t0 += step_ns;
	tk[0].last_arrival += step_ns;
}

// LATE_TIMESTAMP since `raw0` on input 0, still locked or not judged
static void expect_late(const char *what, uint64_t raw0, uint64_t add, bool locked)
{
	const struct milan_media_listener *r = &st.in[0].rep;
	char d[160];
	snprintf(d, sizeof d, "LATE_TIMESTAMP +%llu (want +%llu), locked %u, MEDIA_UNLOCKED %u",
		 (unsigned long long)(r->late_timestamp - raw0), (unsigned long long)add, r->locked,
		 q(0, MILAN_SI_MEDIA_UNLOCKED));
	check(what, r->late_timestamp == raw0 + add && (!locked || r->locked == 1u), d);
}

// A stream stamped `lead` ahead of each drain, the playout following it.
// gPTP steps 5 ms back, and the next PDU, its stamp moved by `shift`, is
// drained before the playout wakes: held, the playout still at the old time.
static void step_then_pdu(int64_t lead, int64_t shift, uint64_t add, const char *what)
{
	const unsigned runs[1] = {8};
	setup(1, runs);
	reset_talkers();
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	tk[0].t0 = T0 + lead;
	writer(T0 - TICK);
	for (int64_t i = 0; i < 24000; ++i) {
		now_ns = T0 + i * TICK;
		talker_pdu(&tk[0], now_ns);
		writer(now_ns);
	}
	report_interval(&ls, &st);      // locked, as a report would show it
	now_ns += TICK;
	gptp_step(-5000000);
	uint64_t raw0 = st.in[0].rep.late_timestamp;
	tk[0].shift_ns = shift;
	tk[0].shift_n = 1;
	talker_pdu(&tk[0], now_ns);
	check(what, st.in[0].held, "held where the stream leaves off");
	expect_late(what, raw0, add, true);
}

static void test_late_playout_off_time(void)
{
	const unsigned runs[1] = {8};
	uint64_t raw0;
	setup(1, runs);
	reset_talkers();
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_4CH);
	expect_usb(0, 4, 1);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 4, 0.0);
	run_ms(3000);

	// the next drain comes before the playout sees the step
	raw0 = st.in[0].rep.late_timestamp;
	gptp_step(-5000000);
	run_ms(1000);
	expect_late("gPTP time 5 ms back, every stamp still ahead of it: no LATE_TIMESTAMP", raw0, 0u, true);

	raw0 = st.in[0].rep.late_timestamp;
	writer_stop(now_ns);
	run_ms(10);
	tk[0].shift_ns = -100000000;
	tk[0].shift_n = 1;
	run_ms(10);
	expect_late("the playout idle, a PDU of a locked stream stamped 100 ms in the past: one LATE_TIMESTAMP", raw0, 1u, true);
	for (int64_t shift = -62500; shift <= 62500; shift += 125000) {
		tk[0].shift_ns = shift;
		tk[0].shift_n = 1;
		run_ms(10);
	}
	expect_late("the playout idle, a PDU stamped 3 frames early, one late, both ahead: no LATE_TIMESTAMP", raw0, 1u, true);

	tk[0].on = false;
	int64_t pres = pres_of(&tk[0], tk[0].s);
	while (now_ns + TICK < pres) {
		tick();
	}
	talker_pdu(&tk[0], pres + 100000);
	expect_late("the playout idle, a PDU on the media clock drained 100 us after its time: no LATE_TIMESTAMP", raw0, 1u, true);
	tk[0].shift_ns = -100000000;
	tk[0].shift_n = 3;
	for (unsigned n = 0; n < 3; ++n) {
		talker_pdu(&tk[0], pres + 100000 + (int64_t)(n + 1u) * TICK);
	}
	expect_late("the playout idle, three PDUs in a row stamped 100 ms in the past: three LATE_TIMESTAMP", raw0, 4u, false);
	check("the playout idle throughout", !atomic_load(&pob.running), "in its back-off");

	step_then_pdu(10000, 0, 0u, "gPTP time 5 ms back, a stamp 10 us ahead, the playout not woken: no LATE_TIMESTAMP");
	step_then_pdu(20000, 0, 0u, "gPTP time 5 ms back, a stamp 20 us ahead, the playout not woken: no LATE_TIMESTAMP");
	step_then_pdu(10000, -20000, 1u,
		      "gPTP time 5 ms back, a stamp 10 us past, the playout not woken: one LATE_TIMESTAMP");
	step_then_pdu(20000, -40000, 1u,
		      "gPTP time 5 ms back, a stamp 20 us past, the playout not woken: one LATE_TIMESTAMP");
}

// The checks below read the line's frames more than once, as no talker does
// (a talker never sends a frame twice, loopback.h): each read is a talker's
// that has not read them yet
static void fresh_talker(struct loopback *l)
{
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		l->ch[k].read_floor = INT64_MIN;
	}
}

// What the loopback's line holds of its channel k for the frames the talker
// has still to read (from LOOPBACK_DELAY_FRAMES before now on, well past the
// PTO the listener writes ahead): samples of input 0's channel `chan` (tag 1),
// and samples of anything else.
static void line_holds(struct loopback *l, unsigned k, unsigned chan, unsigned *of, unsigned *other)
{
	enum { N = 320 };
	int32_t buf[N * LOOPBACK_CLUSTERS];
	fresh_talker(l);
	l->tap.follow(&l->tap, &dpb);   // the talker on the maps as they are
	l->tap.read(&l->tap, media_clock_frame_at(&ls.clock, now_ns), buf, N);
	*of = *other = 0;
	for (unsigned j = 0; j < N; ++j) {
		const int32_t v = buf[j * LOOPBACK_CLUSTERS + k];
		if (v != 0) {
			const bool same = ((uint32_t)v & 0xFu) == chan && ((uint32_t)v >> 4 & 0xFu) == 1u;
			*of += same ? 1u : 0u;
			*other += same ? 0u : 1u;
		}
	}
}

static void test_loop_moved(void)
{
	static struct loopback line;
	const unsigned runs[1] = {8};
	char d[256];
	setup(1, runs);
	reset_talkers();
	if (loopback_init(&line, 102) != 0) {
		check("the loopback's line", 0, "ENOMEM");
		return;
	}
	ls.cfg.loop = &line;
	loopback_inputs(&line, 1, runs); // as milan-mediad sets it
	st.in[0].owner = &st;           // as listener_main sets it
	// STREAM_PORT_INPUT 0 with 10 clusters: its stream's 8, then Loopback In 01 and 02
	dpb.n_ports = 1;
	struct milan_dp_map *m = &dpb.input_maps[0];
	m->clusters = 10;
	m->count = 9;
	for (unsigned r = 0; r < 8; ++r) {
		m->rows[r] = (struct milan_dp_mapping){0, (uint16_t)r, (uint16_t)r, 0};
	}
	m->rows[8] = (struct milan_dp_mapping){0, 2, 9, 0};
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_8CH);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 8, 0.0);
	run_ms(2000);
	loop_sources(&ls, &st);
	unsigned of2, of3, other;
	line_holds(&line, 1, 2, &of2, &other);
	struct loopback_counts n0;
	loopback_report(&line, &n0);
	snprintf(d, sizeof d, "locked %u, the line ahead: %u of channel 2, %u else; Loopback In 01 frames %llu",
		 st.in[0].rep.locked, of2, other, (unsigned long long)n0.frames[0]);
	check("channel 2 onto Loopback In 02: the line holds channel 2's samples, nothing else, and 01 nothing",
	      st.in[0].rep.locked && of2 > 96u && other == 0u && n0.frames[0] == 0u, d);

	// the same row, channel 3 in place of channel 2: one change of the maps
	m->rows[8] = (struct milan_dp_mapping){0, 3, 9, 0};
	unsigned stale = 0, ms = 0;
	bool moved = false;
	for (; ms < 40u; ++ms) {
		run_ms(1);
		loop_sources(&ls, &st);         // as listener_main, after each batch
		moved = moved || (st.in[0].n_loop == 1u && st.in[0].loop_routes[0].channel == 3u);
		if (moved) {
			line_holds(&line, 1, 2, &of2, &other);
			stale += of2;
		}
	}
	line_holds(&line, 1, 3, &of3, &other);
	struct loopback_counts n1;
	loopback_report(&line, &n1);
	snprintf(d, sizeof d, "moved %d, channel 2 samples still ahead after the move %u, channel 3 now %u, else %u, "
		 "cuts %llu -> %llu", moved, stale, of3, other, (unsigned long long)n0.cuts[1],
		 (unsigned long long)n1.cuts[1]);
	check("moved to channel 3 of the same stream: nothing of channel 2 is read after the move, channel 3 follows",
	      moved && stale == 0u && of3 > 96u && other == 0u && n1.cuts[1] > n0.cuts[1], d);
	ls.cfg.loop = NULL;
	loopback_close(&line);
}


// ---- 10. the loopback fed from another port's stream, and cut at once

static struct loopback rig_line;

// Two inputs, each its own STREAM_PORT_INPUT of 10 clusters (its 8, Loopback
// In 01 and 02): input 0 the REFERENCE's stream (tag 1), input 1 another
// talker's (tag 2), 8 channels each. Port 0 maps STREAM_INPUT 1 channel 2 onto
// its Loopback In 01, port 1 STREAM_INPUT 0 channel 5 onto its Loopback In 02.
// With `first`, the checks before the inputs lock. Returns whether both locked.
static bool loop_rig(bool first)
{
	const unsigned runs[2] = {8, 8};
	setup(2, runs);
	reset_talkers();
	loopback_close(&rig_line);
	if (loopback_init(&rig_line, 102) != 0) {
		check("the loopback's line", 0, "ENOMEM");
		return false;
	}
	ls.cfg.loop = &rig_line;
	loopback_inputs(&rig_line, 2, runs);    // as milan-mediad sets it
	st.in[0].owner = st.in[1].owner = &st;  // as listener_main sets them
	dpb.n_ports = 2;
	for (unsigned p = 0; p < 2; ++p) {
		struct milan_dp_map *m = &dpb.input_maps[p];
		m->clusters = 10;
		m->count = 9;
		for (unsigned r = 0; r < 8; ++r) {
			m->rows[r] = (struct milan_dp_mapping){(uint16_t)p, (uint16_t)r, (uint16_t)r, 0};
		}
	}
	dpb.input_maps[0].rows[8] = (struct milan_dp_mapping){1, 2, 8, 0};
	dpb.input_maps[1].rows[8] = (struct milan_dp_mapping){0, 5, 9, 0};
	dpb.map_seq = 1;
	sink_set(0, REFERENCE_SID, REFERENCE_DMAC, FMT_8CH);
	sink_set(1, OTHER_SID, OTHER_DMAC, FMT_8CH);
	talker_start(&tk[0], 1, REFERENCE_SID, REFERENCE_DMAC, 8, 0.0);
	talker_start(&tk[1], 2, OTHER_SID, OTHER_DMAC, 8, 0.0);
	run_ms(20);                     // PDUs on the media clock, before the report that locks them
	if (first) {
		struct loopback_counts n;
		loopback_report(&rig_line, &n);
		char d[192];
		snprintf(d, sizeof d, "locked %u %u, PDUs %llu %llu, the line's frames written %llu %llu",
			 st.in[0].rep.locked, st.in[1].rep.locked, (unsigned long long)st.in[0].rep.frames_rx,
			 (unsigned long long)st.in[1].rep.frames_rx, (unsigned long long)n.frames[0],
			 (unsigned long long)n.frames[1]);
		check("the loopback's sources receiving, not yet MEDIA_LOCKED: nothing written into the line",
		      !st.in[0].rep.locked && !st.in[1].rep.locked && st.in[0].rep.frames_rx > 100u &&
			      st.in[1].rep.frames_rx > 100u && n.frames[0] == 0u && n.frames[1] == 0u,
		      d);
	}
	run_ms(1980);
	return st.in[0].rep.locked && st.in[1].rep.locked;
}

// What the talker's next slot (frames from now + 6 on) and the 320 frames from
// it carry of line channel k: samples of stream `tag`'s channel `chan` in the
// slot and in all, and samples of anything else
static bool talker_follows = true;     // whether probe() gives the talker the current maps first

static void probe(unsigned k, int tag, unsigned chan, unsigned *slot, unsigned *of, unsigned *other)
{
	enum { N = 320 };
	int32_t buf[N * LOOPBACK_CLUSTERS];
	fresh_talker(&rig_line);
	if (talker_follows) {
		rig_line.tap.follow(&rig_line.tap, &dpb);       // the talker on the maps as they are
	}
	rig_line.tap.read(&rig_line.tap, media_clock_frame_at(&ls.clock, now_ns) + 6, buf, N);
	*slot = *of = *other = 0;
	for (unsigned j = 0; j < N; ++j) {
		const uint32_t v = (uint32_t)buf[j * LOOPBACK_CLUSTERS + k];
		if (v != 0u) {
			const bool same = (v & 0xFu) == chan && (int)(v >> 4 & 0xFu) == tag;
			*slot += same && j < 6u ? 1u : 0u;
			*of += same ? 1u : 0u;
			*other += same ? 0u : 1u;
		}
	}
}

enum loop_event { EV_REMOVED, EV_MOVED, EV_RESTART, EV_RESTART_EARLY, EV_RESTART_FORMAT, EV_JUMP, EV_UNBOUND,
		  EV_INTERRUPTED, EV_REPORT, EV_N };
static const char *const loop_event_name[EV_N] = {
	"its route removed (REMOVE_AUDIO_MAPPINGS, map_seq published)",
	"moved to STREAM_INPUT 0 channel 3 (map_seq published)",
	"an mr toggle on its stream (media clock restart: MEDIA_UNLOCKED)",
	"an mr toggle on a PDU too early to play",
	"an mr toggle on a PDU of another format",
	"its stamps jumped 3 ms (MEDIA_UNLOCKED)",
	"its STREAM_INPUT unbound",
	"its stream stopped: interrupted",
	"its lock gone at the report (its run on the media clock lost, as when holdover lapses)",
};

static void test_loop_cut(void)
{
	char d[320];
	unsigned slot, of, other, slot2, of2, other2;
	for (unsigned e = 0; e < EV_N; ++e) {
		if (!loop_rig(e == 0u)) {
			check("the loopback's two sources locked", 0, loop_event_name[e]);
			continue;
		}
		if (e == 0u) {
			probe(0, 2, 2, &slot, &of, &other);
			probe(1, 1, 5, &slot2, &of2, &other2);
			snprintf(d, sizeof d, "Loopback In 01: %u of STREAM_INPUT 1 channel 2, %u else; Loopback In 02: %u of "
				 "STREAM_INPUT 0 channel 5, %u else", of, other, of2, other2);
			check("STREAM_PORT_INPUT 0 feeds Loopback In 01 from STREAM_INPUT 1, port 1 feeds 02 from "
			      "STREAM_INPUT 0: each the stream its row names",
			      of > 96u && other == 0u && of2 > 96u && other2 == 0u, d);
		}
		struct loopback_counts n0, n1;
		loopback_report(&rig_line, &n0);
		const uint64_t rx0 = st.in[1].rep.frames_rx;
		bool applied = true;
		switch (e) {
		case EV_REMOVED:
			dpb.input_maps[0].count = 8;
			dpb.map_seq++;
			follow(&ls, &st);       // as listener_main every 10 ms
			applied = atomic_load(&ls.map_seq) == dpb.map_seq && st.in[1].n_loop == 0u;
			break;
		case EV_MOVED:
			dpb.input_maps[0].rows[8] = (struct milan_dp_mapping){0, 3, 8, 0};
			dpb.map_seq++;
			follow(&ls, &st);
			applied = atomic_load(&ls.map_seq) == dpb.map_seq && st.in[0].n_loop == 2u;
			break;
		case EV_RESTART:
			tk[1].mr = !tk[1].mr;
			talker_pdu(&tk[1], now_ns);
			applied = !st.in[1].rep.locked;
			break;
		case EV_RESTART_EARLY:
			tk[1].mr = !tk[1].mr;
			ls.cfg.early_ns = 1;    // this PDU alone EARLY_TIMESTAMP: not played
			talker_pdu(&tk[1], now_ns);
			ls.cfg.early_ns = 0;
			applied = !st.in[1].rep.locked && st.in[1].rep.early_timestamp == 1u;
			break;
		case EV_RESTART_FORMAT:
			tk[1].mr = !tk[1].mr;
			tk[1].ch = 4;           // this PDU alone UNSUPPORTED_FORMAT: not played
			talker_pdu(&tk[1], now_ns);
			tk[1].ch = 8;
			applied = !st.in[1].rep.locked && st.in[1].rep.unsupported_format == 1u;
			break;
		case EV_JUMP:
			tk[1].t0 += 3000000;
			talker_pdu(&tk[1], now_ns);     // one stamp off: held where the stream leaves off
			talker_pdu(&tk[1], now_ns);     // a second: a jump
			applied = !st.in[1].rep.locked && st.in[1].rep.jumps > 0u;
			break;
		case EV_UNBOUND:
			dpb.sinks[1].listening = 0;
			dpb.sinks[1].bound = 0;
			follow(&ls, &st);
			applied = !st.in[1].rep.locked && st.in[1].state == L_NONE;
			break;
		case EV_INTERRUPTED:
			tk[1].on = false;
			for (unsigned t = 0; t < 400u && st.in[1].state == L_RUNNING; ++t) {
				now_ns += TICK;
				media_clock_read(&mc, &ls.clock);
				talker_send(&tk[0], now_ns);
				interruptions(&ls, &st, now_ns);
				writer(now_ns);
			}
			applied = !st.in[1].rep.locked && st.in[1].state == L_WAITING;
			break;
		case EV_REPORT:
			st.in[1].on_clock = 0;  // still playing, no longer synchronized(): the report unlocks it
			report_interval(&ls, &st);
			applied = !st.in[1].rep.locked && st.in[1].state == L_RUNNING;
			break;
		}
		probe(0, 2, 2, &slot, &of, &other);
		probe(1, 1, 5, &slot2, &of2, &other2);
		loopback_report(&rig_line, &n1);
		snprintf(d, sizeof d, "applied %d; the next slot %u and the line ahead %u of the old source, %u else; "
			 "Loopback In 02 ahead %u; cuts %llu -> %llu", applied, slot, of, other, of2,
			 (unsigned long long)n0.cuts[0], (unsigned long long)n1.cuts[0]);
		char what[200];
		snprintf(what, sizeof what, "Loopback In 01's source, %s: nothing of it in the talker's next slot or after, "
			 "before another PDU; Loopback In 02 plays on", loop_event_name[e]);
		check(what, applied && slot == 0u && of == 0u && other == 0u && of2 > 96u && other2 == 0u, d);
		if (e == EV_RESTART || e == EV_RESTART_EARLY || e == EV_RESTART_FORMAT) {
			// valid PDUs on, unlocked until the next report: none written
			run_ms(5);
			loopback_report(&rig_line, &n1);
			snprintf(d, sizeof d, "locked %u, PDUs %llu -> %llu, Loopback In 01 frames %llu -> %llu",
				 st.in[1].rep.locked, (unsigned long long)rx0, (unsigned long long)st.in[1].rep.frames_rx,
				 (unsigned long long)n0.frames[0], (unsigned long long)n1.frames[0]);
			snprintf(what, sizeof what, "after %s, 5 ms of valid PDUs before the input locks again: none "
				 "written", loop_event_name[e]);
			check(what,
			      !st.in[1].rep.locked && st.in[1].rep.frames_rx > rx0 + 30u && n1.frames[0] == n0.frames[0], d);
		}
		if (e == EV_MOVED) {
			// the new source is input 0's: written from its first PDU after the change
			const uint64_t rx = st.in[0].rep.frames_rx;
			for (unsigned t = 0; t < 40u && st.in[0].rep.frames_rx == rx; ++t) {
				now_ns += TICK;
				media_clock_read(&mc, &ls.clock);
				talker_send(&tk[0], now_ns);
			}
			loopback_report(&rig_line, &n1);
			const uint64_t pdus = st.in[0].rep.frames_rx - rx;
			run_ms(10);
			probe(0, 1, 3, &slot, &of, &other);
			snprintf(d, sizeof d, "input 0's first PDUs after the change %llu: Loopback In 01 frames %llu -> %llu; "
				 "10 ms on, %u of STREAM_INPUT 0 channel 3 ahead, %u else", (unsigned long long)pdus,
				 (unsigned long long)n0.frames[0], (unsigned long long)n1.frames[0], of, other);
			check("moved to the other input: written from its first PDU, the line its channel alone",
			      pdus > 0u && n1.frames[0] == n0.frames[0] + 6u * pdus && of > 96u && other == 0u, d);
		}
	}
	ls.cfg.loop = NULL;
	loopback_close(&rig_line);
}

// ---- 11. the talker's maps and the listener's line on the same selection
//
// The talker takes the maps at the end of the slot in which they change, the
// listener within 10 ms: while one has a Loopback In row the other has not yet,
// the talker reads silence on that channel (loopback.h), so a Loopback Out
// newly mapped never carries a route removed before it.

enum agree_case { AG_REMOVED, AG_MOVED, AG_UNRELATED, AG_N };
static const char *const agree_name[AG_N] = {
	"Loopback In 01's row removed",
	"Loopback In 01 moved to STREAM_INPUT 0 channel 3",
	"an unrelated row removed (STREAM_INPUT 0 channel 7)",
};

static void agree_edit(enum agree_case a)
{
	struct milan_dp_map *m = &dpb.input_maps[0];
	switch (a) {
	case AG_REMOVED:
		m->count = 8;
		break;
	case AG_MOVED:
		m->rows[8] = (struct milan_dp_mapping){0, 3, 8, 0};
		break;
	case AG_UNRELATED:
		m->rows[7] = m->rows[8];
		m->count = 8;
		break;
	case AG_N:
		break;
	}
	dpb.map_seq++;
}

static void test_loop_agree(void)
{
	char d[320], what[240];
	unsigned slot, of, other, slot2, of2, other2;
	for (unsigned a = 0; a < AG_N; ++a) {
		for (unsigned talker_first = 0; talker_first < 2u; ++talker_first) {
			if (!loop_rig(false)) {
				check("the loopback's two sources locked", 0, agree_name[a]);
				continue;
			}
			struct loopback_counts n0, n1;
			loopback_report(&rig_line, &n0);
			rig_line.tap.follow(&rig_line.tap, &dpb);       // both on the maps before the edit
			agree_edit((enum agree_case)a);
			const bool live = a == AG_UNRELATED;
			// one has the edit, the other not yet
			if (talker_first) {
				talker_follows = true;          // the talker's snapshot of the new maps
			} else {
				talker_follows = false;         // the talker still on the old maps
				follow(&ls, &st);
			}
			probe(0, 2, 2, &slot, &of, &other);
			probe(1, 1, 5, &slot2, &of2, &other2);
			talker_follows = true;
			snprintf(d, sizeof d, "Loopback In 01 the next slot %u, ahead %u of STREAM_INPUT 1 channel 2, %u else; "
				 "Loopback In 02 ahead %u, %u else", slot, of, other, of2, other2);
			snprintf(what, sizeof what, "%s, the %s first: Loopback In 01 %s, Loopback In 02 plays on",
				 agree_name[a], talker_first ? "talker" : "listener",
				 live ? "plays on" : "silent from the talker's next slot");
			check(what, (live ? of > 96u : slot == 0u && of == 0u) && other == 0u && of2 > 96u && other2 == 0u,
			      d);
			// both on the new maps
			if (talker_first) {
				follow(&ls, &st);
			}
			run_ms(10);
			loopback_report(&rig_line, &n1);
			if (a == AG_MOVED) {
				probe(0, 1, 3, &slot, &of, &other);
			} else {
				probe(0, 2, 2, &slot, &of, &other);
			}
			probe(1, 1, 5, &slot2, &of2, &other2);
			snprintf(d, sizeof d, "10 ms on: Loopback In 01 ahead %u of its source, %u else; Loopback In 02 %u, %u "
				 "else; Loopback In 01 cuts %llu -> %llu", of, other, of2, other2,
				 (unsigned long long)n0.cuts[0], (unsigned long long)n1.cuts[0]);
			snprintf(what, sizeof what, "%s, both on the new maps: Loopback In 01 %s, Loopback In 02 plays on",
				 agree_name[a],
				 a == AG_REMOVED ? "silent" : a == AG_MOVED ? "the new source's" : "uncut, plays on");
			const bool one = a == AG_REMOVED ? of == 0u : of > 96u;
			const bool cut = a == AG_UNRELATED ? n1.cuts[0] == n0.cuts[0] : n1.cuts[0] > n0.cuts[0];
			check(what, one && cut && other == 0u && of2 > 96u && other2 == 0u, d);
		}
	}
	ls.cfg.loop = NULL;
	loopback_close(&rig_line);
}

int main(void)
{
	test_fanout();
	reference_run(1, MEDIA_CLOCK_INTERNAL, 60,
		  "the REFERENCE's stream on CLOCK_SOURCE INTERNAL: it slips, one STREAM_INTERRUPTED each, 13 to 22 a minute",
		  true);
	reference_run(1, MEDIA_CLOCK_AAF0 + 3, 60,
		  "the REFERENCE's stream, CLOCK_SOURCE its own input (clock recovery's setup): no slip, bit-exact, 60 s", false);
	reference_run(4, MEDIA_CLOCK_AAF0 + 0, 60,
		  "the REFERENCE's stream on four inputs, CLOCK_SOURCE input 0: none slips, all bit-exact, 60 s", false);
	reference_run(4, MEDIA_CLOCK_CRF, 60,
		  "the REFERENCE's stream on four inputs, CLOCK_SOURCE the CRF input on the REFERENCE's CRF: none slips, 60 s",
		  false);
	test_narrowed();
	test_destination();
	test_late();
	test_late_shift();
	test_late_playout_off_time();
	test_loop_moved();
	test_loop_cut();
	test_loop_agree();
	free(pob.ring);
	printf("test_listener_rx: %s (%d failures)\n", failures == 0 ? "PASS" : "FAIL", failures);
	return failures == 0 ? 0 : 1;
}
