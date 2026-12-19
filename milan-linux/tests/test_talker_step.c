// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_talker_step.c - the talker across a step of gPTP time that flexptpd counts (talker.h).
//
// The talker's own loop, the time model and its sleep (gptp_time.c) run on a
// simulated monotonic clock: the build wraps clock_gettime and clock_nanosleep.
// A simulated PHC steps against it, with flexptpd's count, and the model
// measures the PHC as milan-mediad's main loop does: every second, and at the
// next 100 ms tick after a step. Two AAF outputs and the CRF output stream.
// Each case checks every PDU they send:
//
//   a step, 0.01 to 60 ms either way: one mr toggle per output, counted by one
//     MEDIA_RESET; no gap in the sequence numbers and no pause; tu from the
//     step until 2 s after; the presentation times on the new time's 125 us
//     grid. The same when the model takes the step while a slot is being sent
//   two steps before the model takes the first: one toggle, as no PDU had a
//     time between them. Two that it takes one by one: two toggles
//   another restart within eight PDUs of that toggle: its toggle comes with the
//     output's ninth PDU (IEEE 1722-2016 4.4.4.3), and once for two of them. One
//     that comes before the CRF output, a PDU every 2 ms, has marked the first
//     is marked with it
//   a clean grandmaster handover: no toggle, tu for 0.25 s (Milan v1.2 B.1.1)
//   a PHC that slews, so that the model finds steps flexptpd did not make: no
//     toggle

#define _GNU_SOURCE
#include "../src/talker.h"

#include <arpa/inet.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>

#include "../src/gptp_shm.h"
#include "../src/media.h"

static int sim_send(int fd, struct mmsghdr *msgs, unsigned n, int flags);
#define sendmmsg sim_send
#include "../src/talker.c"

#define MS 1000000ll
#define PHC_BASE 1700000000000000000ll
#define OUTPUTS 3u                      // AAF 0, AAF 1 and the CRF output: stream IDs 1 to 3
#define CRF 2u
#define PTO_NS 2000000
#define EVENT_NS (1500 * MS + 40000)    // the event, inside a slot's wait
#define TICK_NS (100 * MS)
#define READ_NS 50                      // a read of a clock takes this long
#define GM_A 0x0a00000000000001ull
#define GM_B 0x0a00000000000002ull

struct scenario {
	const char *name;
	int64_t step_ns;                // flexptpd steps the PHC by this, counted
	int64_t again_ns;               // and again by this,
	int64_t again_after;            // so long after
	bool slow_send;                 // the slot before a tick is still being sent at the tick
	bool handover;                  // a clean grandmaster handover
	double slew;                    // the PHC runs this much fast from the event on
	unsigned restarts;              // more media clock restarts, one slot apart, from the third PDU with the
	unsigned after;                 // first toggle of this output on
	unsigned toggles[OUTPUTS];      // expected of each output
	int64_t tu_ns;                  // how long the PDUs carry tu
};

static const struct scenario scenarios[] = {
	{.name = "step -0.01 ms", .step_ns = -10000, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step +0.01 ms", .step_ns = 10000, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step -0.15 ms", .step_ns = -150000, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step +0.15 ms", .step_ns = 150000, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step -12 ms", .step_ns = -12 * MS, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step +12 ms", .step_ns = 12 * MS, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step -60 ms", .step_ns = -60 * MS, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step +60 ms", .step_ns = 60 * MS, .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "step -12 ms, taken during a send", .step_ns = -12 * MS, .slow_send = true, .toggles = {1, 1, 1},
	 .tu_ns = 2000 * MS},
	{.name = "step +12 ms, taken during a send", .step_ns = 12 * MS, .slow_send = true, .toggles = {1, 1, 1},
	 .tu_ns = 2000 * MS},
	{.name = "steps +12 and +12 ms within a tick", .step_ns = 12 * MS, .again_ns = 12 * MS, .again_after = 30 * MS,
	 .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "steps +12 and -12 ms within a tick", .step_ns = 12 * MS, .again_ns = -12 * MS, .again_after = 30 * MS,
	 .toggles = {1, 1, 1}, .tu_ns = 2000 * MS},
	{.name = "steps +12 and -12 ms, 125 ms apart", .step_ns = 12 * MS, .again_ns = -12 * MS, .again_after = 125 * MS,
	 .toggles = {2, 2, 2}, .tu_ns = 2000 * MS},
	{.name = "step +12 ms, a restart 3 AAF PDUs later", .step_ns = 12 * MS, .restarts = 1, .after = 0,
	 .toggles = {2, 2, 1}, .tu_ns = 2000 * MS},
	{.name = "step -12 ms, two restarts 3 AAF PDUs later", .step_ns = -12 * MS, .restarts = 2, .after = 0,
	 .toggles = {2, 2, 1}, .tu_ns = 2000 * MS},
	{.name = "step +12 ms, a restart 3 CRF PDUs later", .step_ns = 12 * MS, .restarts = 1, .after = CRF,
	 .toggles = {2, 2, 2}, .tu_ns = 2000 * MS},
	{.name = "clean handover", .handover = true, .tu_ns = 250 * MS},
	{.name = "slew at +460 ppm", .slew = 460e-6},
	{.name = "slew at -460 ppm", .slew = -460e-6},
};

static struct {
	const struct scenario *s;
	struct talker *tk;
	struct gptp_shm_block flexptpd;
	struct milan_dp dp;
	struct media_clock mc;
	struct gptp_time clk;
	int64_t mono;
	int64_t next_tick;
	bool happened;                  // the event
	bool again;                     // the second step
	unsigned restarts_left;
	uint64_t failures;
} sim;

// What one output sent.
static struct seen {
	unsigned pdus;
	uint8_t seq;
	bool mr;
	unsigned toggles;
	unsigned since_toggle;          // PDUs with mr as it is
	unsigned held;                  // PDUs from the first toggle to the second
	int64_t last_ns;
	int64_t gap_ns;                 // the longest time between two PDUs
} seen[OUTPUTS];

static void fail(const char *what, unsigned output, long long value)
{
	if (sim.failures++ < 10u) {
		printf("  %s: output %u, PDU %u at %.3f ms: %lld\n", what, output, seen[output].pdus,
		       (double)sim.mono / 1e6, value);
	}
}

static int64_t phc(void)
{
	int64_t t = PHC_BASE + sim.mono;
	if (sim.happened) {
		t += sim.s->step_ns + (int64_t)((double)(sim.mono - EVENT_NS) * sim.s->slew);
	}
	if (sim.again) {
		t += sim.s->again_ns;
	}
	return t;
}

// milan-mediad's main loop: its 100 ms tick.
static void tick(void)
{
	if (sim.mono / TICK_NS % 10 == 0 || gptp_time_step_due(&sim.clk)) {
		gptp_time_feed(&sim.clk, sim.mono, phc(), gptp_phc_steps(&sim.clk));
	}
}

// When the PHC or the grandmaster changes next.
static int64_t next_event(void)
{
	if (!sim.happened) {
		return EVENT_NS;
	}
	return sim.s->again_ns != 0 && !sim.again ? EVENT_NS + sim.s->again_after : INT64_MAX;
}

static void event(void)
{
	if (sim.happened) {
		sim.again = true;
		sim.flexptpd.steps += 2u;
		return;
	}
	sim.happened = true;
	if (sim.s->step_ns != 0) {
		sim.flexptpd.steps += 2u;
	}
	if (sim.s->handover) {
		sim.dp.gm_id = GM_B;
		sim.dp.seq += 2u;
	}
}

static void advance(int64_t to)
{
	for (;;) {
		int64_t change = next_event();
		int64_t next = change < sim.next_tick ? change : sim.next_tick;
		if (next > to) {
			sim.mono = to;
			return;
		}
		sim.mono = next;
		if (next == sim.next_tick) {
			tick();
			sim.next_tick += TICK_NS;
		} else {
			event();
		}
	}
}

// Every clock is the simulated one. The time model never reads another than the monotonic ones here.
int __wrap_clock_gettime(clockid_t clock, struct timespec *ts);
int __wrap_clock_gettime(clockid_t clock, struct timespec *ts)
{
	(void)clock;
	advance(sim.mono + READ_NS);
	*ts = ns_ts(sim.mono);
	return 0;
}

int __wrap_clock_nanosleep(clockid_t clock, int flags, const struct timespec *until, struct timespec *left);
int __wrap_clock_nanosleep(clockid_t clock, int flags, const struct timespec *until, struct timespec *left)
{
	(void)clock;
	(void)flags;
	(void)left;
	if (ts_ns(until) > sim.mono) {
		advance(ts_ns(until));
	}
	return 0;
}

static uint64_t be(const uint8_t *p, unsigned bytes)
{
	uint64_t v = 0;
	for (unsigned i = 0; i < bytes; ++i) {
		v = v << 8 | p[i];
	}
	return v;
}

static void check_pdu(const uint8_t *frame)
{
	const uint8_t *p = frame + 18;  // after the MAC addresses, the VLAN tag and the EtherType
	bool crf = p[0] == 4;
	unsigned i = (unsigned)be(p + 4, 8) - 1u;
	struct seen *o = &seen[i];
	bool mr = (p[1] & 8u) != 0;
	bool tu = ((crf ? p[1] : p[3]) & 1u) != 0;
	uint8_t seq = p[2];

	if (o->pdus != 0 && seq != (uint8_t)(o->seq + 1u)) {
		fail("a gap in the sequence numbers", i, (int)seq - o->seq);
	}
	if (o->pdus != 0 && mr != o->mr) {
		if (o->toggles == 1u) {
			o->held = o->since_toggle;
		}
		o->toggles++;
		o->since_toggle = 0;
	}
	if (o->pdus != 0 && sim.mono - o->last_ns > o->gap_ns) {
		o->gap_ns = sim.mono - o->last_ns;
	}

	int64_t since = sim.mono - EVENT_NS;
	// the block is read within 10 ms of a change; a step is measured within a tick, and the hold starts over there
	int64_t late = sim.s->handover ? 11 * MS : 0;
	if (sim.s->tu_ns != 0) {
		if (!tu && sim.happened && since >= late && since < sim.s->tu_ns) {
			fail("tu clear", i, since);
		}
		if (tu && (!sim.happened || since > sim.s->again_after + sim.s->tu_ns + 111 * MS)) {
			fail("tu set", i, since);
		}
	}

	// the presentation time: the fixed delay and the PTO after the PDU's send, on the PHC's 125 us grid, but for
	// the PDUs between the step and its measurement, which tu marks
	if (sim.s->slew == 0 && !gptp_time_step_due(&sim.clk)) {
		int64_t due = phc() + 125000 + PTO_NS;
		int64_t stamp = crf ? (int64_t)be(p + 20, 8) : due + (int32_t)((uint32_t)be(p + 12, 4) - (uint32_t)due);
		if (stamp % 125000 != 0) {
			fail("a presentation time off the 125 us grid", i, stamp % 125000);
		}
		if (llabs(stamp - due) > 40 * READ_NS) {
			fail("a presentation time off the new time", i, stamp - due);
		}
	}

	o->seq = seq;
	o->mr = mr;
	o->since_toggle++;
	o->last_ns = sim.mono;
	o->pdus++;
}

static int sim_send(int fd, struct mmsghdr *msgs, unsigned n, int flags)
{
	(void)fd;
	(void)flags;
	for (unsigned i = 0; i < n; ++i) {
		check_pdu(msgs[i].msg_hdr.msg_iov[0].iov_base);
	}
	// the restarts beside the step's: another epoch of the media clock, as a reference's new run gives it
	const struct seen *after = &seen[sim.s->after];
	if (sim.restarts_left != 0 && after->toggles != 0 && (after->toggles > 1u || after->since_toggle >= 3u)) {
		sim.restarts_left--;
		sim.mc.epoch++;
	}
	if (sim.s->slow_send && sim.next_tick - sim.mono <= 125000) {
		advance(sim.next_tick);
	}
	if (sim.mono >= EVENT_NS + 2500 * MS) {
		atomic_store(&sim.tk->stop, true);
	}
	return (int)n;
}

static long no_frames(struct audio_src *s)
{
	(void)s;
	return 0;
}

static long no_read(struct audio_src *s, int32_t *p, unsigned n)
{
	(void)s;
	(void)p;
	(void)n;
	return 0;
}

static int no_pitch(struct audio_src *s, long pitch)
{
	(void)s;
	(void)pitch;
	return 0;
}

static bool run_scenario(const struct scenario *s)
{
	memset(&sim, 0, sizeof sim);
	memset(seen, 0, sizeof seen);
	sim.s = s;
	sim.mono = 1000;
	sim.next_tick = TICK_NS;
	sim.restarts_left = s->restarts;

	memcpy(sim.flexptpd.magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC);
	sim.flexptpd.status.own_identity = 0x0a000000000000ffull;
	gptp_time_init(&sim.clk);
	sim.clk.phc_fd = 0;             // never used: the test reads the PHC
	sim.clk.step_page = &sim.flexptpd;
	sim.clk.step_ino = 1;
	gptp_time_feed(&sim.clk, sim.mono, phc(), 0);

	sim.dp.gm_id = GM_A;
	sim.dp.n_sources = OUTPUTS;
	for (unsigned i = 0; i < OUTPUTS; ++i) {
		sim.dp.sources[i].dest_mac_valid = 1;
		sim.dp.sources[i].dest_mac = 0x91e0f0000001ull + i;
		sim.dp.sources[i].stream_id = i + 1u;
		sim.dp.sources[i].vlan_id = 2;
	}

	struct audio_src src = {.avail = no_frames, .read = no_read, .set_pitch = no_pitch, .channels = 2,
				.pitch_min = 999000, .pitch_max = 1001000};
	struct talker tk = {.cfg = {.src = &src, .dp = &sim.dp, .clk = &sim.clk, .mc = &sim.mc, .crf = true,
				    .n_streams = 2, .channels = {1, 1}, .usb_channels = 2, .frames_per_pdu = 6,
				    .lead_ns = 125000, .fixed_delay_ns = 125000, .pto_ns = PTO_NS,
				    .level_max = 288}};
	struct report rep;
	memset(&rep, 0, sizeof rep);
	media_clock_init(&sim.mc);
	media_clock_init(&tk.clock);
	sim.tk = &tk;
	run(&tk, -1, NULL, &rep);

	for (unsigned i = 0; i < OUTPUTS; ++i) {
		const struct milan_counters *c = i != CRF ? &rep.t[i].milan : &rep.x.milan;
		const struct seen *o = &seen[i];
		if (o->toggles != s->toggles[i]) {
			fail("mr toggles", i, o->toggles);
		}
		if (c->value[MILAN_SO_MEDIA_RESET] != s->toggles[i]) {
			fail("MEDIA_RESET", i, c->value[MILAN_SO_MEDIA_RESET]);
		}
		if (c->value[MILAN_SO_STREAM_START] != 1u || c->value[MILAN_SO_STREAM_STOP] != 1u) {
			fail("a stream restarted", i, c->value[MILAN_SO_STREAM_START]);
		}
		if (c->value[MILAN_SO_FRAMES_TX] != o->pdus) {
			fail("FRAMES_TX", i, c->value[MILAN_SO_FRAMES_TX]);
		}
		if (s->restarts != 0 && (i == CRF) == (s->after == CRF) && o->held != 8u) {
			fail("PDUs between the two toggles", i, o->held);
		}
		// the slots start over two ahead, so three pass with no PDU at most: four slots between two AAF PDUs,
		// and the CRF output's 2 ms longer by as much. A second's slew is taken at once
		int64_t slewed = (int64_t)(fabs(s->slew) * 1000 * MS);
		if (o->gap_ns > (i != CRF ? 4 : 20) * 125000ll + slewed) {
			fail("a pause", i, o->gap_ns);
		}
	}
	printf("%s %s: mr toggles %u, %u, %u; longest pause %.3f ms, CRF %.3f ms\n",
	       sim.failures == 0 ? "[PASS]" : "[FAIL]", s->name, seen[0].toggles, seen[1].toggles, seen[2].toggles,
	       (double)seen[0].gap_ns / 1e6, (double)seen[2].gap_ns / 1e6);
	return sim.failures == 0;
}

int main(void)
{
	bool ok = true;
	for (unsigned i = 0; i < sizeof scenarios / sizeof scenarios[0]; ++i) {
		ok = run_scenario(&scenarios[i]) && ok;
	}
	return ok ? 0 : 1;
}
