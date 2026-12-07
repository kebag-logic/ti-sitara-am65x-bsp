// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_listener_lock.c - MEDIA_LOCKED and MEDIA_UNLOCKED of the AAF inputs
// (Milan v1.2 Table 5.6 and 5.4.2.25 Table 5.16; IEEE 1722.1-2021 Table
// 7-157; IEEE 1722-2016 E.2.1, E.2.2), through listener.c's own code: its
// datapath follower, its PDU path, its interruptions and its report, fed the
// PDUs of a bound stream. Each step checks the input's two counters, its lock,
// and the copy milan-mediad publishes (what GET_COUNTERS serves), and that
// MEDIA_LOCKED is MEDIA_UNLOCKED, or one more exactly while locked.
//
//   - CLOCK_SOURCE INTERNAL, the stream on the media clock, the playout's
//     servo to the USB host not locked (the bridge on the Windows loop, 12-02 19:46):
//     locked, once;
//   - the playout's servo locking and unlocking moves neither counter, and a
//     report after report while locked counts nothing more;
//   - a stream that moved more than a frame off the media clock (a jump): its
//     first PDU off the clock is held where the stream left off, as one late
//     or early stamp is; at the second, unlocked, one STREAM_INTERRUPTED and
//     one MEDIA_UNLOCKED, and locked again once its PDUs land on the clock;
//   - a stream 100 ppm off the media clock is never held locked across a
//     slip: one unlock for each;
//   - an interruption, an mr toggle and an unbind: one unlock each; the
//     counters kept on the unbind, zeroed on the rebind, then locked again;
//   - CLOCK_SOURCE another input (the CRF), holding over: the input, its
//     PDUs on the media clock, stays locked;
//   - CLOCK_SOURCE this input: not locked before the timeline follows its
//     run, locked once it does, still locked while the timeline holds over
//     (Milan v1.2 4.4.2.3, Annex B.1), and after an mr toggle not locked again
//     until the timeline follows the new run;
//   - with the timeline milan-mediad's main loop moves (media_clock_follow),
//     CLOCK_SOURCE this input, and on INTERNAL: tu for 0.25 s (a grandmaster
//     change) and for 4 s, one lost PDU (a sequence_num skipped, the stamps on
//     time, as the qual's talker does; and a PDU gone with its stamp), one PDU
//     in another format, one stamp 100 ms late and one 100 ms early: no
//     MEDIA_UNLOCKED, no STREAM_INTERRUPTED, and the timeline keeps its epoch
//     but for tu, whose stamps it does not steer by; tu for 8 s: the lock held
//     at least 5 s, then let go, and taken again once the timeline follows the
//     stream after tu.

#include "../src/listener.c"

#include <math.h>
#include <stdio.h>

#define T0 1700000000000000000ll        // gPTP ns, a multiple of 125 us
#define PTO_NS 2000000ll
#define SLOT_NS 125000.0                // six frames of the media clock at 48 kHz
#define FRAME_NS (1e9 / 48000.0)
#define CH 8u
#define SID0 0x0447072dbffc0000ull

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

static struct listener ls;
static struct state st;
static struct milan_dp dpb;
static struct playout pob;
static struct media_ref refs[MILAN_MEDIA_MAX_AAF];
static uint8_t payload[6u * CH * 4u];
static int64_t now_ns;

// The peer's talker for one input: its PDUs' stamps `slot` apart. The next
// PDU's presentation time is base + off gPTP ns: a double holds gPTP ns only
// to 256 ns, the offset from the base to a fraction of one
struct peer_stream {
	uint64_t sid;
	uint8_t seq;
	bool mr;
	int64_t base;
	double off;
	double slot;
};

// n inputs of 8 channels, bound to nothing, as listener_main sets them up
static void setup(unsigned n)
{
	memset(&ls, 0, sizeof ls);
	memset(&st, 0, sizeof st);
	memset(&dpb, 0, sizeof dpb);
	memset(&pob, 0, sizeof pob);
	memset(refs, 0, sizeof refs);
	pob.cfg.channels = 32;
	ls.cfg.n_streams = n;
	for (unsigned i = 0; i < n; ++i) {
		ls.cfg.channels[i] = CH;
	}
	ls.cfg.pto_ns = (uint32_t)PTO_NS;
	ls.cfg.interrupt_ns = 10000000;
	ls.cfg.cpu = -1;
	ls.cfg.xsk_queue = -1;
	ls.cfg.out = &pob;
	ls.cfg.dp = &dpb;
	ls.cfg.refs = refs;
	media_clock_init(&ls.clock);
	for (unsigned i = 0, off = 0; i < n; ++i) {
		st.in[i].offset = off;
		st.in[i].ch_now = CH;
		st.in[i].ref = &refs[i];
		for (unsigned j = 0; j < CH; ++j) {
			add_route(&st.in[i], j, off + j);
		}
		off += CH;
		st.in[i].rep.pitch = 1000000;
		milan_counters_zero(&st.in[i].rep.milan, &st.in[i].obs, 0, MILAN_OBS_CLASS_A_NS);
		st.in[i].rep.milan.valid = MILAN_SI_VALID;
	}
	dpb.n_sinks = n;
	now_ns = T0;
}

// the playout's servo to the USB host, as the playout thread publishes it
static void servo(bool locked)
{
	shmblk_begin(&pob.live);
	pob.live.p.active = 1;
	pob.live.p.locked = locked ? 1u : 0u;
	shmblk_end(&pob.live);
}

static struct peer_stream stream(uint64_t sid, double ppm)
{
	return (struct peer_stream){.sid = sid, .base = now_ns + PTO_NS, .slot = SLOT_NS * (1.0 + ppm * 1e-6)};
}

static void sink_bind(unsigned k, uint64_t sid)
{
	dpb.sinks[k] = (struct milan_dp_sink){.stream_id = sid, .dest_mac = 0x91e0f0009c09ull + k, .vlan_id = 2,
					      .listening = 1, .bound = 1, .binds = dpb.sinks[k].binds + 1, .started = 1};
	follow(&ls, &st);
}

static void sink_unbind(unsigned k)
{
	dpb.sinks[k].listening = 0;
	dpb.sinks[k].bound = 0;
	follow(&ls, &st);
}

// n PDUs of s to input k, each received PTO ahead of its presentation time
static void feed(unsigned k, struct peer_stream *s, unsigned n)
{
	for (unsigned j = 0; j < n; ++j) {
		int64_t t = s->base + llround(s->off);
		struct aaf_pdu p = {.stream_id = s->sid, .seq = s->seq++, .sv = true, .mr = s->mr, .tv = true,
				    .avtp_timestamp = (uint32_t)t, .format = AAF_FORMAT_INT_32BIT, .nsr = AAF_NSR_48KHZ,
				    .channels = CH, .bit_depth = 32, .data_len = sizeof payload, .data = payload};
		now_ns = t - PTO_NS;
		pdu_in(&ls, &st.in[k], &p, now_ns);
		s->off += s->slot;
	}
}

static void report(void)
{
	report_interval(&ls, &st);
}

static uint32_t locks(unsigned k)
{
	return st.in[k].rep.milan.value[MILAN_SI_MEDIA_LOCKED];
}

static uint32_t unlocks(unsigned k)
{
	return st.in[k].rep.milan.value[MILAN_SI_MEDIA_UNLOCKED];
}

static uint32_t interruptions_of(unsigned k)
{
	return st.in[k].rep.milan.value[MILAN_SI_STREAM_INTERRUPTED];
}

// input k after a report: MEDIA_LOCKED l, MEDIA_UNLOCKED u, its lock l == u + 1,
// and the published copy the same
static void expect(const char *what, unsigned k, uint32_t l, uint32_t u)
{
	struct milan_media_listener pub[MILAN_MEDIA_MAX_AAF];
	memset(pub, 0, sizeof pub);
	listener_report(&ls, pub);
	const struct milan_media_listener *r = &st.in[k].rep;
	uint32_t pl = pub[k].milan.value[MILAN_SI_MEDIA_LOCKED], pu = pub[k].milan.value[MILAN_SI_MEDIA_UNLOCKED];
	bool ok = locks(k) == l && unlocks(k) == u && r->locked == (l == u + 1u) && pl == l && pu == u &&
		  pub[k].locked == r->locked && (l == u || l == u + 1u);
	char d[200];
	snprintf(d, sizeof d, "MEDIA_LOCKED %u MEDIA_UNLOCKED %u locked %u, published %u/%u locked %u (want %u/%u)",
		 locks(k), unlocks(k), r->locked, pl, pu, pub[k].locked, l, u);
	check(what, ok, d);
}

static void test_internal_servo_unlocked(void)
{
	setup(1);
	servo(false);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	feed(0, &s, 40);
	report();
	expect("INTERNAL, the stream on the media clock, the playout's servo to the USB host not locked: "
	       "locked once", 0, 1, 0);
	servo(true);
	feed(0, &s, 400);
	report();
	servo(false);
	feed(0, &s, 400);
	report();
	servo(true);
	feed(0, &s, 400);
	report();
	expect("the playout's servo locking, unlocking and locking again: neither counter moves", 0, 1, 0);
	for (unsigned n = 0; n < 20; ++n) {
		feed(0, &s, 400);
		report();
	}
	expect("20 reports more while locked: counted once", 0, 1, 0);
	check("placed exactly meanwhile: no jump, no interruption", st.in[0].rep.jumps == 0 && interruptions_of(0) == 0,
	      "");
}

static void test_jump(void)
{
	setup(1);
	servo(true);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	feed(0, &s, 40);
	report();
	expect("jump: locked first", 0, 1, 0);
	s.off += 10.0 * FRAME_NS;         // ten frames off the media clock
	feed(0, &s, 1);
	char d[120];
	snprintf(d, sizeof d, "MEDIA_UNLOCKED %u, STREAM_INTERRUPTED %u, locked %u", unlocks(0), interruptions_of(0),
		 st.in[0].rep.locked);
	check("the first PDU ten frames off the media clock: held where the stream left off, as one late stamp is, "
	      "still locked", unlocks(0) == 0 && interruptions_of(0) == 0 && st.in[0].rep.locked, d);
	feed(0, &s, 1);
	snprintf(d, sizeof d, "MEDIA_UNLOCKED %u, STREAM_INTERRUPTED %u, locked %u", unlocks(0), interruptions_of(0),
		 st.in[0].rep.locked);
	check("the second in a row: the stream moved, unlocked at that PDU, one MEDIA_UNLOCKED and one "
	      "STREAM_INTERRUPTED, before any report",
	      unlocks(0) == 1 && interruptions_of(0) == 1 && !st.in[0].rep.locked, d);
	feed(0, &s, LOCK_RUNS + 2);
	report();
	expect("its PDUs on the media clock again: locked again", 0, 2, 1);
}

static void test_drift(void)
{
	setup(1);
	servo(true);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, -100);     // stamps 124 987.5 ns apart: a clock 100 ppm fast
	unsigned held = 0;              // reports at which it was locked
	for (unsigned n = 0; n < 40; ++n) {
		feed(0, &s, 400);
		report();
		held += st.in[0].rep.locked ? 1u : 0u;
	}
	uint64_t runs = interruptions_of(0);
	char d[160];
	snprintf(d, sizeof d, "jumps %llu, STREAM_INTERRUPTED %llu, MEDIA_LOCKED %u MEDIA_UNLOCKED %u, locked at %u of 40",
		 (unsigned long long)st.in[0].rep.jumps, (unsigned long long)runs, locks(0), unlocks(0), held);
	check("a stream 100 ppm off the media clock for 2 s: it slips, and each slip is one unlock "
	      "(MEDIA_UNLOCKED = STREAM_INTERRUPTED >= 3, MEDIA_LOCKED one more)",
	      runs >= 3 && unlocks(0) == runs && locks(0) == unlocks(0) + (st.in[0].rep.locked ? 1u : 0u), d);
}

static void test_interrupt_mr_rebind(void)
{
	setup(1);
	servo(false);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	feed(0, &s, 40);
	report();
	expect("interruption: locked first", 0, 1, 0);
	now_ns += 20000000;             // 20 ms without a PDU, past interrupt_ns
	s.off += 160.0 * SLOT_NS;
	interruptions(&ls, &st, now_ns);
	report();
	expect("20 ms without a PDU: interrupted, unlocked once", 0, 1, 1);
	feed(0, &s, 40);
	report();
	expect("its PDUs again: locked again", 0, 2, 1);
	s.mr = !s.mr;
	feed(0, &s, 1);
	char d[80];
	snprintf(d, sizeof d, "MEDIA_UNLOCKED %u, locked %u", unlocks(0), st.in[0].rep.locked);
	check("mr toggled (a media clock restart, IEEE 1722-2016 4.4.4.3): unlocked at that PDU", unlocks(0) == 2 &&
	      !st.in[0].rep.locked, d);
	feed(0, &s, 40);
	report();
	expect("the restarted stream on the media clock: locked again", 0, 3, 2);
	sink_unbind(0);
	report();
	expect("UNBIND: unlocked, the counters kept (Milan v1.2 5.3.8.10)", 0, 3, 3);
	sink_bind(0, SID0);
	report();
	expect("BIND again: zeroed (Milan v1.2 5.3.8.10)", 0, 0, 0);
	s = stream(SID0, 0);
	feed(0, &s, 40);
	report();
	expect("the new binding's stream on the media clock: locked once", 0, 1, 0);
}

static void test_other_source(void)
{
	setup(2);
	servo(false);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	// CLOCK_SOURCE 1, the CRF input, followed at the nominal period
	dpb.clock_source = MEDIA_CLOCK_CRF;
	follow(&ls, &st);
	ls.clock.source = MEDIA_CLOCK_CRF;
	ls.clock.following = 1;
	ls.clock.locked = 1;
	ls.clock.ref_source = MEDIA_CLOCK_CRF;
	ls.clock.run = 1;
	ls.clock.anchor_ts = now_ns;
	ls.clock.anchor_f = media_clock_frame_at(&(struct media_clock){0}, now_ns);
	ls.clock.period_ns = FRAME_NS;
	feed(0, &s, 40);
	report();
	expect("CLOCK_SOURCE the CRF input: AAF input 0, on the media clock, locked", 0, 1, 0);
	ls.clock.locked = 0;            // the CRF lost: the timeline holds over
	feed(0, &s, 400);
	report();
	expect("the CRF lost, the media clock holding over: input 0's PDUs still on it, still locked", 0, 1, 0);
}

// SET_CLOCK_SOURCE and BIND_RX can both arrive before the media thread's
// 100 ms tick. The binding follower already has the requested clock source.
static void test_source_pending(void)
{
	setup(1);
	servo(true);
	dpb.clock_source = MEDIA_CLOCK_AAF0;
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	feed(0, &s, 400);
	report();
	expect("selected this input, media thread still on INTERNAL: no premature lock", 0, 0, 0);
	ls.clock.source = MEDIA_CLOCK_AAF0;
	ls.clock.locked = 0;
	feed(0, &s, 400);
	report();
	expect("selection applied, reference not followed yet: no unlock", 0, 0, 0);
	ls.clock.following = 1;
	ls.clock.locked = 1;
	ls.clock.ref_source = MEDIA_CLOCK_AAF0;
	ls.clock.run = refs[0].run;
	feed(0, &s, 40);
	report();
	expect("selected reference followed: exactly one lock", 0, 1, 0);
}

static void test_source(void)
{
	setup(1);
	servo(true);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	// CLOCK_SOURCE 2, this input: the timeline still on the grid, not yet following it
	dpb.clock_source = MEDIA_CLOCK_AAF0;
	follow(&ls, &st);
	ls.clock.source = MEDIA_CLOCK_AAF0;
	ls.clock.locked = 0;
	feed(0, &s, 400);
	report();
	expect("CLOCK_SOURCE this input, the media clock not yet following it: not locked", 0, 0, 0);
	ls.clock.following = 1;
	ls.clock.locked = 1;
	ls.clock.ref_source = MEDIA_CLOCK_AAF0;
	ls.clock.run = refs[0].run;
	ls.clock.anchor_ts = now_ns;
	ls.clock.anchor_f = media_clock_frame_at(&(struct media_clock){0}, now_ns);
	ls.clock.period_ns = FRAME_NS;
	feed(0, &s, 40);
	report();
	expect("the media clock following this input's run, locked: locked", 0, 1, 0);
	ls.clock.locked = 0;
	feed(0, &s, 40);
	report();
	expect("the media clock holding over: still locked (Milan v1.2 4.4.2.3, Annex B.1)", 0, 1, 0);
	ls.clock.locked = 1;
	feed(0, &s, 40);
	report();
	expect("following the same run again: locked, counted once", 0, 1, 0);
	uint32_t run = refs[0].run;
	s.mr = !s.mr;
	feed(0, &s, 400);
	report();
	char d[80];
	snprintf(d, sizeof d, "run %u -> %u", run, refs[0].run);
	check("mr toggled: the input's clock is a new run", refs[0].run == run + 1u, d);
	expect("the media clock still on the old run: unlocked, and not locked again", 0, 1, 1);
	ls.clock.run = refs[0].run;
	feed(0, &s, 40);
	report();
	expect("the media clock following the new run: locked again", 0, 2, 1);
}

// ---- the timeline as milan-mediad's main loop moves it

static struct media_clock mc;           // the timeline (media_clock_follow), its CLOCK_SOURCE `source`
static unsigned source;
static int64_t next_report, next_follow;
static uint32_t locked_reports, reports; // reports at which the input watched was locked, of all

enum fault { F_NONE, F_TU, F_SKIP, F_LOST, F_FORMAT, F_STAMP };

static void driven(unsigned n, unsigned src)
{
	setup(n);
	servo(false);
	media_clock_init(&mc);
	source = src;
	dpb.clock_source = src;
	follow(&ls, &st);
	next_report = next_follow = now_ns;
}

// the board's threads at now_ns: the report every 50 ms, the timeline every 100 ms
static void board(unsigned k)
{
	if (now_ns >= next_follow) {
		next_follow = now_ns + 100000000;
		media_clock_follow(&mc, source, source >= MEDIA_CLOCK_AAF0 ? &refs[source - MEDIA_CLOCK_AAF0] : NULL,
				   now_ns);
	}
	media_clock_read(&mc, &ls.clock);
	if (now_ns >= next_report) {
		next_report = now_ns + 50000000;
		report();
		reports++;
		locked_reports += st.in[k].rep.locked ? 1u : 0u;
	}
}

// One PDU of s to input k, with one fault: tu set; a sequence_num skipped, its stamp on time (the qual's talker,
// tm-talker.c "gap"); a PDU lost on the way, its stamp too; 2 channels, not the input's 8; its stamp off by off_ns
static void send_pdu(unsigned k, struct peer_stream *s, enum fault f, int64_t off_ns)
{
	if (f == F_LOST) {
		s->seq++;
		s->off += s->slot;
	}
	int64_t t = s->base + llround(s->off);
	if (f == F_SKIP) {
		s->seq++;
	}
	unsigned ch = f == F_FORMAT ? 2u : CH;
	struct aaf_pdu p = {.stream_id = s->sid, .seq = s->seq++, .sv = true, .mr = s->mr, .tv = true, .tu = f == F_TU,
			    .avtp_timestamp = (uint32_t)(t + (f == F_STAMP ? off_ns : 0)), .format = AAF_FORMAT_INT_32BIT,
			    .nsr = AAF_NSR_48KHZ, .channels = ch, .bit_depth = 32, .data_len = 6u * ch * 4u,
			    .data = payload};
	now_ns = t - PTO_NS;
	pdu_in(&ls, &st.in[k], &p, now_ns);
	s->off += s->slot;
	board(k);
}

static void play(unsigned k, struct peer_stream *s, unsigned ms, enum fault f)
{
	for (unsigned j = 0; j < ms * 8u; ++j) {
		send_pdu(k, s, f, 0);
	}
}

// Input k, locked on the timeline: then one fault, a second on the stream after it, and 1 s more. No
// MEDIA_UNLOCKED, no STREAM_INTERRUPTED; the timeline's epoch as it was unless keep_epoch is false.
static void one_fault(unsigned k, const char *what, enum fault f, int64_t off_ns, bool keep_epoch)
{
	char name[400], d[200];
	driven(k + 1, source);
	sink_bind(k, SID0);
	struct peer_stream s = stream(SID0, 0);
	play(k, &s, 1500, F_NONE);
	uint32_t epoch = mc.epoch;
	snprintf(name, sizeof name, "%s: locked first", what);
	expect(name, k, 1, 0);
	send_pdu(k, &s, f, off_ns);
	reports = locked_reports = 0;
	play(k, &s, 1000, F_NONE);
	snprintf(name, sizeof name, "%s, then 1 s: no MEDIA_UNLOCKED, locked at every report", what);
	expect(name, k, 1, 0);
	snprintf(d, sizeof d, "locked at %u of %u reports, STREAM_INTERRUPTED %u, jumps %llu, epoch %u -> %u",
		 locked_reports, reports, interruptions_of(k), (unsigned long long)st.in[k].rep.jumps, epoch, mc.epoch);
	snprintf(name, sizeof name, "%s: no STREAM_INTERRUPTED, no jump%s", what,
		 keep_epoch ? ", the timeline's epoch kept (no media clock restart)" : "");
	check(name, locked_reports == reports && interruptions_of(k) == 0 && st.in[k].rep.jumps == 0 &&
	      (!keep_epoch || mc.epoch == epoch), d);
}

static void test_one_fault(void)
{
	static const struct {
		const char *what;
		enum fault f;
		int64_t off_ns;
	} faults[] = {
		{"one PDU lost, a sequence_num skipped with its stamp on time (clock recovery 11.20.30)", F_SKIP, 0},
		{"one PDU lost with its stamp", F_LOST, 0},
		{"one PDU in another format (clock recovery 11.20.44)", F_FORMAT, 0},
		{"one stamp 100 ms late (clock recovery 11.20.47)", F_STAMP, -100000000},
		{"one stamp 100 ms early (clock recovery 11.20.50)", F_STAMP, 100000000},
	};
	for (unsigned src = 0; src < 2; ++src) {
		for (unsigned i = 0; i < sizeof faults / sizeof faults[0]; ++i) {
			char what[200];
			source = src == 0 ? MEDIA_CLOCK_AAF0 : MEDIA_CLOCK_INTERNAL;
			snprintf(what, sizeof what, "%s, %s", src == 0 ? "CLOCK_SOURCE this input" : "INTERNAL",
				 faults[i].what);
			one_fault(0, what, faults[i].f, faults[i].off_ns, true);
		}
	}
}

// CLOCK_SOURCE this input: tu for ms, then 1 s on time. The timeline holds over through tu, and follows the
// stream's new run after it
static void tu_for(unsigned ms, bool held)
{
	char name[400], d[200];
	driven(1, MEDIA_CLOCK_AAF0);
	sink_bind(0, SID0);
	struct peer_stream s = stream(SID0, 0);
	play(0, &s, 1500, F_NONE);
	snprintf(name, sizeof name, "tu for %u ms: locked first, the timeline following the input", ms);
	expect(name, 0, 1, 0);
	reports = locked_reports = 0;
	play(0, &s, ms, F_TU);
	uint32_t during = locked_reports, of = reports;
	play(0, &s, 1000, F_NONE);
	if (held) {
		snprintf(name, sizeof name, "tu for %u ms (Milan v1.2 4.4.2.3, Annex B.1), then 1 s: no MEDIA_UNLOCKED, "
			 "locked at every report", ms);
		expect(name, 0, 1, 0);
		snprintf(d, sizeof d, "locked at %u of %u reports during tu, %u of %u in all; STREAM_INTERRUPTED %u",
			 during, of, locked_reports, reports, interruptions_of(0));
		snprintf(name, sizeof name, "tu for %u ms: no STREAM_INTERRUPTED, the timeline following the input "
			 "again after it", ms);
		check(name, locked_reports == reports && interruptions_of(0) == 0 && mc.following && mc.locked &&
		      mc.run == refs[0].run, d);
		return;
	}
	// held at least 5 s, then let go; locked again after tu
	snprintf(d, sizeof d, "locked at %u of %u reports during tu (%.2f s), MEDIA_LOCKED %u MEDIA_UNLOCKED %u",
		 during, of, during * 0.05, locks(0), unlocks(0));
	snprintf(name, sizeof name, "tu for %u ms: the lock held at least 5 s (Annex B.1), then let go once", ms);
	check(name, during >= 100u && during < of && unlocks(0) == 1u, d);
	snprintf(name, sizeof name, "tu for %u ms, then 1 s: locked again once the timeline follows the stream", ms);
	expect(name, 0, 2, 1);
}

static void test_tu(void)
{
	tu_for(250, true);
	tu_for(4000, true);
	tu_for(8000, false);
}

int main(void)
{
	test_internal_servo_unlocked();
	test_jump();
	test_drift();
	test_interrupt_mr_rebind();
	test_other_source();
	test_source();
	test_source_pending();
	test_one_fault();
	test_tu();
	printf("test_listener_lock: %s (%d failures)\n", failures == 0 ? "PASS" : "FAIL", failures);
	return failures == 0 ? 0 : 1;
}
