// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loop_prof.c - milan-mediad -Z's per-pass record (loop_prof.h), what a host can run:
//   - prof_pmc_count: a user-space counter read, a 32-bit counter's wrap folded into the event's offset;
//   - prof_account: a pass under the slow threshold counted only; a slow one (counted from when its spin was due)
//     with its phases, its counter deltas and the spin's before it; the counts over the threshold, 100 and 150 us;
//     the core's cycles over its ticks; phases not marked; a pass without counts;
//   - the ring: PROF_RING held, the rest dropped and counted, taken in order; a loop thread and a main thread at once,
//     every record in order and none lost but those counted;
//   - prof_format: the file's line, exactly, and the longest a real one is within PROF_LINE; the syslog lines for
//     each mode, whole under busybox syslogd's 256 bytes;
//   - the counters' re-arms: 30 minutes of slots with every event counting as fast as an A53 can, under spins long,
//     short and stalled, and none of the five reaches 2^31, where it would interrupt the core;
//   - the file: lines appended, a second run after the first's, the turn-over at its size, an error told and
//     recovered from;
//   - the prefetch's part (loop_prefetch.h): made only with pf_min_us of the spin left, a skip counted and
//     recorded, its cost in the next pass's record and line, and gone from the one after;
//   - prof_open on this host: AVB_LOOP_SLOW_US, AVB_LOOP_PREFETCH, AVB_LOOP_PREFETCH_MIN_US and AVB_LOOP_PROF, and
//     either counters that count (cycles and instructions, read()) or none with the reason. The Cortex-A53's
//     events, the user-space read and the re-arm's system call need an arm64 kernel.

#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../src/loop_prof.h"

static int failures;

#define CHECK(cond, ...) \
	do { \
		if (!(cond)) { \
			failures++; \
			printf("%s:%d: ", __FILE__, __LINE__); \
			printf(__VA_ARGS__); \
			printf("\n"); \
		} \
	} while (0)

static const char *const PHASES[PROF_PHASES] = {"pmu", "ring", "build", "pace", "send", "count"};

// a loop_prof as prof_open leaves it, on a 200 MHz arch counter (5 ns a tick), six counters, slow over 60 us
static void setup(struct loop_prof *p)
{
	memset(p, 0, sizeof *p);
	p->names = PHASES;
	p->hz = 200000000u;
	p->ns_q32 = (1000000000ull << 32) / p->hz;
	p->slow_us = 60;
	p->over_ns[0] = 60000;
	p->over_ns[1] = 100000;
	p->over_ns[2] = 150000;
	p->n_ev = PROF_EV;
	p->pmu_on = true;
	atomic_store(&p->mode, PROF_RDPMC);
	atomic_store(&p->ready, true);
}

// one pass as prof_begin, prof_when, prof_mark and prof_end make it: from t0, the phases' ticks (n of them
// marked, the last to the end), the counters at its start and end
static void pass(struct loop_prof *p, uint64_t t0, int64_t gptp, int64_t late, const uint32_t *ph, unsigned marks,
		 const uint64_t *c0, const uint64_t *c1)
{
	p->t0 = t0;
	p->c0_ok = c0 != NULL;
	if (c0 != NULL) {
		memcpy(p->c0, c0, sizeof p->c0);
	}
	p->gptp_ns = gptp;
	p->late_ns = late;
	uint64_t t = t0;
	p->np = 0;
	for (unsigned i = 0; i < marks; ++i) {
		t += ph[i];
		p->stamp[p->np++] = t;
	}
	t += ph[marks];
	prof_account(p, t, c1, c1 != NULL);
}

static void pmc(void)
{
	CHECK(prof_pmc_count(1000, 5, 32) == 1005, "a counter's value");
	CHECK(prof_pmc_count(1000, 0xffffffffu, 32) == 999, "32 bits: sign-extended");
	CHECK(prof_pmc_count(1000, 0x1ffffffffull, 32) == 999, "32 bits: the bits above them ignored");
	CHECK(prof_pmc_count(-5, 0x100000000ull, 64) == 0xfffffffbull, "64 bits: as it is");
}

static void account(void)
{
	static struct loop_prof p;
	setup(&p);
	const uint32_t quick[PROF_PHASES] = {200, 800, 2000, 0, 6000, 1000};       // 50 us
	const uint64_t e1[PROF_EV] = {10000, 5000, 100, 10, 200, 1000};
	pass(&p, 0, 1, 0, quick, 5, NULL, e1);
	struct prof_rec r;
	CHECK(atomic_load(&p.passes) == 1 && atomic_load(&p.over[0]) == 0 && !prof_take(&p, &r), "50 us: counted only");
	CHECK(atomic_load(&p.cycle_ticks) == 0, "the first pass: no cycles over a spin yet");

	// 100 us of spin (20000 ticks) after the first pass's end (10000), then 105 us of pass, its spin 2 us late
	const uint32_t slow[PROF_PHASES] = {200, 800, 2000, 0, 17000, 1000};
	const uint64_t c0[PROF_EV] = {150000, 30000, 110, 10, 210, 1100};
	const uint64_t c1[PROF_EV] = {297000, 60000, 160, 13, 290, 9100};
	pass(&p, 30000, 1797614557590123456ll, 2000, slow, 5, c0, c1);
	CHECK(atomic_load(&p.passes) == 2, "passes %" PRIu64, (uint64_t)atomic_load(&p.passes));
	CHECK(atomic_load(&p.over[0]) == 1 && atomic_load(&p.over[1]) == 1 && atomic_load(&p.over[2]) == 0,
	      "107 us: over 60 and 100, not 150");
	CHECK(atomic_load(&p.cycles) == 287000 && atomic_load(&p.cycle_ticks) == 41000, "cycles %" PRIu64 " ticks %" PRIu64,
	      (uint64_t)atomic_load(&p.cycles), (uint64_t)atomic_load(&p.cycle_ticks));
	CHECK(prof_take(&p, &r), "the slow pass recorded");
	CHECK(r.pass == 2 && r.gptp_ns == 1797614557590123456ll && r.late_ns == 2000 && r.spin_ticks == 20000 &&
	      r.have == 3u, "pass %" PRIu64 " spin %u have %u", r.pass, r.spin_ticks, r.have);
	for (unsigned i = 0; i < PROF_PHASES; ++i) {
		CHECK(r.phase[i] == slow[i], "phase %u: %u", i, r.phase[i]);
	}
	CHECK(r.work[0] == 147000 && r.work[5] == 8000 && r.spin[0] == 140000 && r.spin[1] == 25000, "deltas");
	char b[480];
	prof_format(&p, "talker", &r, b, sizeof b);
	const char *want = "talker slow pass 2 at gPTP 1797614557.590123456: 107.0 us = late 2.0 + pmu 1.0 ring 4.0 "
			   "build 10.0 pace 0.0 send 85.0 count 5.0; work 105.0 us: cycles 147000 (1400/us) inst 30000 "
			   "(IPC 0.20) L1D-refill 50 L2D-refill 3 bus 80 ld-stall 8000; spin before 100.0 us: cycles "
			   "140000 (1400/us) inst 25000 (IPC 0.18) L1D-refill 10 L2D-refill 0 bus 10 ld-stall 100";
	CHECK(strcmp(b, want) == 0, "\n got  %s\n want %s", b, want);
	CHECK(!prof_take(&p, &r), "taken once");

	// slow from the spin alone: a pass of 20 us whose spin ended 45 us late; two marks only, no counts at its end
	const uint32_t two[PROF_PHASES] = {200, 1800, 2000};
	pass(&p, 100000, 5, 45000, two, 2, c1, NULL);
	CHECK(atomic_load(&p.over[0]) == 2 && prof_take(&p, &r), "late 45 + 20 us: slow");
	CHECK(r.phase[0] == 200 && r.phase[1] == 1800 && r.phase[2] == 2000 && r.phase[3] == 0 && r.phase[5] == 0,
	      "phases not marked: the rest to the last, then 0");
	CHECK(r.have == 2u, "no counts at its end: the spin's only (have %u)", r.have);
	prof_format(&p, "listener", &r, b, sizeof b);
	CHECK(strstr(b, "; work 20.0 us: no counts; spin before ") != NULL, "%s", b);
	// the next pass: no counts at the previous end, so none for its spin
	pass(&p, 200000, 6, 70000, two, 2, c0, c1);
	CHECK(prof_take(&p, &r) && r.have == 1u, "after a pass without counts: the spin has none (have %u)", r.have);
	CHECK(r.late_ns == 70000, "late");
	// a spin that ended early counts as on time
	pass(&p, 300000, 7, -3000, quick, 5, c0, c1);
	CHECK(atomic_load(&p.over[0]) == 3, "early: 50 us, not slow");
}

static void ring_full(void)
{
	static struct loop_prof p;
	setup(&p);
	const uint32_t slow[PROF_PHASES] = {200, 800, 2000, 0, 17000, 1000};
	const uint64_t c[PROF_EV] = {0};
	for (unsigned i = 0; i < PROF_RING + 6u; ++i) {
		pass(&p, 100000u * (i + 1u), i, 0, slow, 5, c, c);
	}
	CHECK(atomic_load(&p.drops) == 6, "drops %" PRIu64, (uint64_t)atomic_load(&p.drops));
	struct prof_rec r;
	unsigned n = 0;
	while (prof_take(&p, &r)) {
		CHECK(r.pass == n + 1u, "in order: %" PRIu64 " at %u", r.pass, n);
		n++;
	}
	CHECK(n == PROF_RING, "held %u", n);
	pass(&p, 100000u * 100u, 0, 0, slow, 5, c, c);
	CHECK(prof_take(&p, &r) && r.pass == PROF_RING + 7u, "room again after the take");
}

// the loop thread and the main thread at once
#define MANY 200000u
static struct loop_prof shared;
static void *producer(void *arg)
{
	(void)arg;
	const uint32_t slow[PROF_PHASES] = {200, 800, 2000, 0, 17000, 1000};
	const uint64_t c[PROF_EV] = {0};
	for (unsigned i = 0; i < MANY; ++i) {
		pass(&shared, 100000u * (i + 1u), (int64_t)i, 0, slow, 5, c, c);
	}
	return NULL;
}

static void ring_threads(void)
{
	setup(&shared);
	pthread_t t;
	CHECK(pthread_create(&t, NULL, producer, NULL) == 0, "thread");
	uint64_t last = 0, got = 0;
	bool done = false;
	while (!done) {
		done = atomic_load(&shared.passes) == MANY;
		struct prof_rec r;
		while (prof_take(&shared, &r)) {
			CHECK(r.pass > last && r.gptp_ns == (int64_t)r.pass - 1, "record %" PRIu64 " after %" PRIu64, r.pass,
			      last);
			last = r.pass;
			got++;
		}
	}
	pthread_join(t, NULL);
	struct prof_rec r;
	while (prof_take(&shared, &r)) {
		got++;
	}
	CHECK(got + atomic_load(&shared.drops) == MANY, "taken %" PRIu64 " + dropped %" PRIu64 " of %u", got,
	      (uint64_t)atomic_load(&shared.drops), MANY);
	CHECK(got >= PROF_RING, "taken %" PRIu64, got);
}

static void longest(void)
{
	static struct loop_prof p;
	setup(&p);
	struct prof_rec r;
	memset(&r, 0, sizeof r);
	r.pass = UINT64_MAX;
	r.gptp_ns = INT64_MAX;
	r.late_ns = 999999999;
	r.have = 3;
	for (unsigned i = 0; i < PROF_PHASES; ++i) {
		r.phase[i] = UINT32_MAX;
	}
	r.spin_ticks = UINT32_MAX;
	for (unsigned i = 0; i < PROF_EV; ++i) {
		r.work[i] = r.spin[i] = 99999999999ull;
	}
	// out of range values: the line is cut at the buffer, ended, and its length is what is in it
	r.pf = PROF_PF_DONE;
	r.pf_ticks = UINT32_MAX;
	r.pf_lines = UINT16_MAX;
	r.pf_cycles = UINT64_MAX;
	r.have = 7;
	char cut[480];
	size_t n = prof_format(&p, "listener", &r, cut, sizeof cut);
	CHECK(n == strlen(cut) && n == sizeof cut - 1u &&
	      strncmp(cut, "listener slow pass 18446744073709551615 at", 42) == 0, "%zu: %s", n, cut);
	char b[PROF_LINE];
	// the longest a real one is: a 10 ms pass (each phase and the spin 10 ms) at 1.4 GHz, every count 8 digits;
	// and its prefetch 10 us, 256 lines, 8 digits of cycles, and a re-arm: it fits whole in rtc_poll's PROF_LINE
	r.pass = 999999999;
	r.gptp_ns = 1797614557590123456;
	r.late_ns = 9999999;
	for (unsigned i = 0; i < PROF_PHASES; ++i) {
		r.phase[i] = 2000000;
	}
	r.spin_ticks = 2000000;
	for (unsigned i = 0; i < PROF_EV; ++i) {
		r.work[i] = r.spin[i] = 99999999ull;
	}
	r.pf_ticks = 2000;
	r.pf_lines = 256;
	r.pf_cycles = 99999999ull;
	r.rearm_ticks = 2000;
	n = prof_format(&p, "listener", &r, b, sizeof b);
	const char *end = ", 99999999 cycles; a counter re-armed in it, 10.00 us";
	CHECK(n == strlen(b) && n < sizeof b - 1u && strcmp(b + n - strlen(end), end) == 0, "%zu: %s", n, b);
}

// the prefetch's part: due only with pf_min_us of the spin left, a skip counted; the next pass's record holds it
static void prefetch(void)
{
	static struct loop_prof p;
	setup(&p);
	p.pf_on = true;
	p.pf_min_us = 20;
	CHECK(!prof_pf_due(NULL, 100000), "no loop: none");
	CHECK(!prof_pf_due(&p, 19999) && p.pf == PROF_PF_SKIPPED && atomic_load(&p.pf_skipped) == 1u &&
	      atomic_load(&p.pf_done) == 0u, "19.999 us left: skipped");
	const uint32_t ph[PROF_PHASES] = {200, 2000, 2000, 2000, 2000, 6000}; // 71 us: slow
	pass(&p, 1000, 5, 0, ph, 5, NULL, NULL);
	struct prof_rec r;
	char b[PROF_LINE];
	CHECK(prof_take(&p, &r) && r.pf == PROF_PF_SKIPPED, "the skip, recorded");
	prof_format(&p, "talker", &r, b, sizeof b);
	CHECK(strstr(b, "; prefetch skipped (under 20 us left)") != NULL, "%s", b);
	CHECK(p.pf == PROF_PF_OFF, "the pass took it");

	CHECK(prof_pf_due(&p, 20000), "20 us left: due");
	struct prof_pf m;
	prof_pf_begin(&p, &m);
	prof_pf_end(&p, &m, 42);
	CHECK(atomic_load(&p.pf_done) == 1u && p.pf == PROF_PF_DONE && p.pf_lines == 42u && !p.pf_cycles_ok,
	      "made, 42 lines, no cycles on this host");
	// as the board's user-space read leaves it: 0.5 us, 1234 cycles
	p.pf_ticks = 100;
	p.pf_cycles = 1234;
	p.pf_cycles_ok = true;
	pass(&p, 100000, 5, 0, ph, 5, NULL, NULL);
	CHECK(prof_take(&p, &r) && r.pf == PROF_PF_DONE && r.pf_lines == 42u && r.pf_ticks == 100u &&
	      r.pf_cycles == 1234u && (r.have & 4u), "the prefetch, recorded");
	size_t n = prof_format(&p, "talker", &r, b, sizeof b);
	const char *want = "; spin before 424.0 us: no counts; prefetch in it 0.50 us, 42 lines, 1234 cycles";
	CHECK(n > strlen(want) && strcmp(b + n - strlen(want), want) == 0, "%s", b);
	p.pf_ticks = 100;
	prof_pf_begin(&p, &m);
	prof_pf_end(&p, &m, 7);
	pass(&p, 200000, 5, 0, ph, 5, NULL, NULL);
	CHECK(prof_take(&p, &r) && r.pf == PROF_PF_DONE && !(r.have & 4u) && r.pf_cycles == 0u, "no cycles: none");
	n = prof_format(&p, "talker", &r, b, sizeof b);
	CHECK(strstr(b, " 7 lines") != NULL && strstr(b, "cycles\0") == NULL && strcmp(b + n - 7, "7 lines") == 0,
	      "%s", b);
	// a pass with none before it: nothing in its line
	pass(&p, 300000, 5, 0, ph, 5, NULL, NULL);
	CHECK(prof_take(&p, &r) && r.pf == PROF_PF_OFF, "none");
	prof_format(&p, "talker", &r, b, sizeof b);
	CHECK(strstr(b, "prefetch") == NULL, "%s", b);
	// off (AVB_LOOP_PREFETCH=0): never due, nothing counted
	p.pf_on = false;
	CHECK(!prof_pf_due(&p, 100000) && !prof_pf_due(&p, 0) && atomic_load(&p.pf_skipped) == 1u &&
	      atomic_load(&p.pf_done) == 2u, "off");
}

// 30 minutes of 125 us slots, every event as fast as an A53 at 1.4 GHz retires (two a cycle); left(k) is slot k's
// spin at the re-arm. Each event's count since its last re-arm stays under 2^31.
static int64_t left_long(unsigned k) { (void)k; return 80000; }
static int64_t left_short(unsigned k) { (void)k; return 5000; }
static int64_t left_mixed(unsigned k) { return k % 7u == 0u ? 40000 : 10000; }
static void rearm_run(const char *name, int64_t (*left)(unsigned), unsigned stall_every, uint64_t *rearms)
{
	static struct loop_prof p;
	setup(&p);
	const uint64_t slot = p.hz / 8000u;
	uint64_t armed[PROF_EV] = {0}, most = 0;
	for (unsigned i = 1; i < PROF_EV; ++i) {
		p.rearm_at[i] = p.hz / 1000u * 80u * i; // as user_open spreads them
	}
	p.rearm_ev = 1;
	p.t_end = 1;
	for (unsigned k = 0; k < 30u * 60u * 8000u; ++k) {
		if (stall_every != 0u && k % stall_every == 0u) {
			p.t_end += p.hz / 100u;         // 10 ms on the core in one pass
		}
		unsigned i = prof_rearm_pick(&p, left(k));
		if (i != 0u) {
			armed[i] = p.t_end;
			prof_rearm_done(&p, p.t_end, 700);      // 3.5 us
		}
		p.t_end += slot;
		for (unsigned e = 1; e < PROF_EV; ++e) {
			uint64_t n = (uint64_t)prof_ns(&p, p.t_end - armed[e]) * 14u / 10u * 2u;
			most = n > most ? n : most;
		}
	}
	printf("test_loop_prof: re-arm, %s: %" PRIu64 " in 30 min, at most %" PRIu64 " events since one (2^31 = 2147483648)\n",
	       name, (uint64_t)atomic_load(&p.rearms), most);
	CHECK(most < (uint64_t)PROF_PERIOD, "%s: %" PRIu64 " events: an overflow interrupt", name, most);
	*rearms = atomic_load(&p.rearms);
}

static void rearm(void)
{
	uint64_t n;
	rearm_run("80 us left", left_long, 0, &n);
	CHECK(n >= 5u * 4400u && n <= 5u * 4501u, "each of the five every 400 ms: %" PRIu64, n);
	rearm_run("5 us left", left_short, 0, &n);
	CHECK(n >= 5u * 4000u && n <= 5u * 4501u, "each of the five every 440 ms: %" PRIu64, n);
	rearm_run("10 or 40 us left", left_mixed, 0, &n);
	rearm_run("a 10 ms pass every 100 ms", left_mixed, 800, &n);

	static struct loop_prof p;
	setup(&p);
	CHECK(!prof_rearm_due(NULL) && !prof_rearm_due(&p), "no loop, or none to re-arm: never due");
	p.rearm_ev = 1;
	p.rearm_at[1] = 1000;
	p.rearm_at[2] = 5000;
	p.t_end = 999;
	CHECK(!prof_rearm_due(&p) && prof_rearm_pick(&p, 100000) == 0u, "not yet due");
	p.t_end = 1000;
	CHECK(prof_rearm_due(&p) && prof_rearm_pick(&p, 29999) == 0u, "due, the spin too short: put off");
	CHECK(prof_rearm_pick(&p, 30000) == 1u, "30 us left: now");
	p.t_end = 1000 + 8000000;       // 40 ms at 5 ns
	CHECK(prof_rearm_pick(&p, 0) == 1u, "put off 40 ms: now, whatever is left");
	prof_rearm_done(&p, p.t_end, 700);
	CHECK(p.rearm_ev == 2u && p.rearm_at[1] == p.t_end + 80000000u && prof_rearm_due(&p), "the next one");
	// its cost goes to the next pass's record, and to no other
	const uint32_t ph[PROF_PHASES] = {200, 2000, 2000, 2000, 2000, 6000};
	struct prof_rec r;
	char b[PROF_LINE];
	pass(&p, 10000000, 5, 0, ph, 5, NULL, NULL);
	CHECK(prof_take(&p, &r) && r.rearm_ticks == 700u, "recorded");
	prof_format(&p, "talker", &r, b, sizeof b);
	CHECK(strstr(b, "; a counter re-armed in it, 3.50 us") != NULL, "%s", b);
	pass(&p, 10100000, 5, 0, ph, 5, NULL, NULL);
	CHECK(prof_take(&p, &r) && r.rearm_ticks == 0u, "once");
	// an idle wait: the clock moves on, so a re-arm comes due there too, and the next pass has no spin before it
	p.rearm_at[2] = UINT64_MAX;
	p.c_end_ok = true;
	uint64_t t = prof_ticks();
	prof_idle(&p);
	CHECK(p.t_end >= t && !p.c_end_ok && p.rearm_ev == 2u, "idle");
	for (unsigned i = 2; i < PROF_EV; ++i) {
		CHECK(p.rearm_ev == i, "in turn");
		prof_rearm_done(&p, 1, 1);
	}
	CHECK(p.rearm_ev == 1u, "round, past the cycles (event 0)");
}

// each syslog line whole: in PROF_SAY, which with the header busybox syslogd puts on stays under its 256 bytes
static void describe(void)
{
	static struct loop_prof p;
	setup(&p);
	p.read_ns = 250;
	char b[PROF_SAY];
	prof_describe(&p, "talker", b, sizeof b);
	CHECK(strcmp(b, "talker loop PMU: cycles inst L1D-refill L2D-refill bus ld-stall, read in user space "
			"(perf_user_access 1), 0.25 us a read; no overflow interrupt") == 0, "%s", b);
	prof_settings(&p, "talker", b, sizeof b);
	CHECK(strcmp(b, "talker loop: passes over 60 us go to /run/avb/loop-slow.log; prefetch off (AVB_LOOP_PREFETCH=0)")
	      == 0, "%s", b);
	p.pf_on = true;
	p.pf_min_us = 1000;
	p.slow_us = 100000;
	size_t n = prof_settings(&p, "listener", b, sizeof b);
	CHECK(n < sizeof b - 1u && strstr(b, "; prefetch on (AVB_LOOP_PREFETCH=1), with 1000 us or more of the spin left")
	      != NULL, "%zu: %s", n, b);
	atomic_store(&p.mode, PROF_READ_CI);
	p.n_ev = 2;
	p.read_ns = 99380;
	n = prof_describe(&p, "listener", b, sizeof b);
	CHECK(n < sizeof b - 1u && strcmp(b, "listener loop PMU: cycles inst only, by read(), 198.76 us a pass (all 6 need "
					     "perf_user_access 1); no overflow interrupt") == 0, "%zu: %s", n, b);
	atomic_store(&p.mode, PROF_NONE);
	p.err = EACCES;
	prof_describe(&p, "listener", b, sizeof b);
	CHECK(strstr(b, "no counters (Permission denied): the passes are timed only") != NULL, "%s", b);
	p.err = 0;
	p.pmu_on = false;
	prof_describe(&p, "listener", b, sizeof b);
	CHECK(strstr(b, "no counters (AVB_LOOP_PROF=0): the passes are timed only") != NULL, "%s", b);

	setup(&p);
	p.pf_on = true;
	struct prof_sum s = {.passes = 80000, .over = {111, 3, 1}, .cycles = 14000000, .cycle_ticks = 2000000,
			     .pf_done = 79990, .pf_skipped = 10, .rearms = 125, .written = 111};
	atomic_store(&p.rearm_max, 680);
	prof_summary(&p, "talker", &s, b, sizeof b);
	CHECK(strcmp(b, "talker prof: 80000 passes, over 60 us 111, 100 us 3, 150 us 1; 1400 cycles/us; prefetch 79990 skip "
			"10; re-arm 125 max 3.4 us; file +111 lost 0") == 0, "%s", b);
	// the longest real one: every pass of 10 s slow, and none written
	s = (struct prof_sum){.passes = 80000, .over = {80000, 80000, 80000}, .cycles = 14000000, .cycle_ticks = 2000000,
			      .pf_done = 40000, .pf_skipped = 40000, .rearms = 125, .lost = 80000,
			      .file_err = ENOSPC};
	atomic_store(&p.rearm_max, 200000);
	n = prof_summary(&p, "listener", &s, b, sizeof b);
	CHECK(n == strlen(b) && n < sizeof b - 1u && strstr(b, "lost 80000 (No space left on device)") != NULL, "%zu: %s", n, b);
	// no counters, no prefetch: neither is mentioned
	p.pf_on = false;
	s = (struct prof_sum){.passes = 5};
	prof_summary(&p, "talker", &s, b, sizeof b);
	CHECK(strcmp(b, "talker prof: 5 passes, over 60 us 0, 100 us 0, 150 us 0; file +0 lost 0") == 0, "%s", b);
}

static size_t slurp(const char *path, char *b, size_t len)
{
	FILE *f = fopen(path, "r");
	size_t n = f != NULL ? fread(b, 1, len - 1u, f) : 0u;
	b[n] = '\0';
	if (f != NULL) {
		fclose(f);
	}
	return n;
}

static void file(void)
{
	char dir[] = "/tmp/test_loop_prof.XXXXXX", path[64], old[72], b[256];
	CHECK(mkdtemp(dir) != NULL, "mkdtemp");
	snprintf(path, sizeof path, "%s/run/slow.log", dir);
	snprintf(old, sizeof old, "%s.1", path);
	struct prof_file f = {.path = path, .max = 32, .fd = -1};
	CHECK(!prof_file_line(&f, "lost") && f.err == ENOENT && f.fd == -1, "no folder: told (%d)", f.err);
	char run[64];
	snprintf(run, sizeof run, "%s/run", dir);
	CHECK(mkdir(run, 0755) == 0, "mkdir");
	CHECK(prof_file_line(&f, "first") && f.err == 0, "then written (%d)", f.err);
	CHECK(prof_file_line(&f, "second"), "appended");
	prof_file_close(&f);
	CHECK(prof_file_line(&f, "next run") && slurp(path, b, sizeof b) == 22u && strcmp(b, "first\nsecond\nnext run\n") == 0,
	      "a second run appends: %s", b);
	CHECK(prof_file_line(&f, "123456789") && f.size == 32u, "to its size exactly: %" PRIu64, f.size);
	CHECK(prof_file_line(&f, "over") && slurp(path, b, sizeof b) == 5u && strcmp(b, "over\n") == 0, "a new file: %s", b);
	CHECK(slurp(old, b, sizeof b) == 32u && strncmp(b, "first\n", 6) == 0, "the old one kept whole: %s", b);
	CHECK(prof_file_line(&f, "a line of thirty characters...") && slurp(old, b, sizeof b) == 5u, "and again: %s", b);
	prof_file_close(&f);
	prof_file_close(&f);
	unlink(path);
	unlink(old);
	rmdir(run);
	CHECK(rmdir(dir) == 0, "nothing else left");
}

static void open_here(void)
{
	static struct loop_prof p;
	memset(&p, 0, sizeof p);
	p.names = PHASES;
	CHECK(setenv("AVB_LOOP_SLOW_US", "75", 1) == 0, "setenv");
	prof_open(&p);
	CHECK(p.slow_us == 75 && p.over_ns[0] == 75000 && p.over_ns[2] == 150000, "AVB_LOOP_SLOW_US 75: %u", p.slow_us);
	CHECK(atomic_load(&p.ready), "ready");
	char b[PROF_SAY];
	prof_describe(&p, "host", b, sizeof b);
	printf("test_loop_prof: %s\n", b);
	int mode = atomic_load(&p.mode);
	if (mode == PROF_NONE) {
		CHECK(p.err != 0 && p.n_ev == 0, "no counters: a reason (%d)", p.err);
	} else {
		CHECK(mode == PROF_READ_CI && p.n_ev == 2u && p.read_ns < UINT32_MAX, "a host: cycles and instructions, read()");
		// three passes of about 20 us: each counted, the core's cycles seen
		for (unsigned i = 0; i < 3u; ++i) {
			prof_begin(&p);
			prof_when(&p, 1, 0);
			uint64_t until = prof_ticks() + 20000u;
			while (prof_ticks() < until) {
			}
			prof_mark(&p);
			prof_end(&p);
		}
		CHECK(atomic_load(&p.passes) == 3 && atomic_load(&p.cycles) > 0 && atomic_load(&p.cycle_ticks) > 0,
		      "counted: passes %" PRIu64 " cycles %" PRIu64, (uint64_t)atomic_load(&p.passes),
		      (uint64_t)atomic_load(&p.cycles));
	}
	prof_close(&p);
	CHECK(p.fd[0] == -1 && p.n_ev == 0, "closed");
	for (const char *bad = "abc"; bad != NULL; bad = strcmp(bad, "abc") == 0 ? "0" : strcmp(bad, "0") == 0 ? "" : NULL) {
		static struct loop_prof q;
		memset(&q, 0, sizeof q);
		setenv("AVB_LOOP_SLOW_US", bad, 1);
		prof_open(&q);
		CHECK(q.slow_us == PROF_SLOW_US, "AVB_LOOP_SLOW_US \"%s\": the default (%u)", bad, q.slow_us);
		prof_close(&q);
	}
	unsetenv("AVB_LOOP_SLOW_US");
	// AVB_LOOP_PREFETCH: on unless "0"; AVB_LOOP_PREFETCH_MIN_US: 0 to 1000, else 20
	static const struct {
		const char *on, *min;
		bool pf_on;
		unsigned min_us;
	} env[] = {
		{NULL, NULL, true, 20}, {"1", "35", true, 35}, {"0", NULL, false, 20}, {"", "x", true, 20},
		{"1", "1001", true, 20}, {"1", "0", true, 0},
	};
	for (unsigned i = 0; i < sizeof env / sizeof env[0]; ++i) {
		static struct loop_prof q;
		memset(&q, 0, sizeof q);
		if (env[i].on != NULL) {
			setenv("AVB_LOOP_PREFETCH", env[i].on, 1);
		} else {
			unsetenv("AVB_LOOP_PREFETCH");
		}
		if (env[i].min != NULL) {
			setenv("AVB_LOOP_PREFETCH_MIN_US", env[i].min, 1);
		} else {
			unsetenv("AVB_LOOP_PREFETCH_MIN_US");
		}
		prof_open(&q);
		CHECK(q.pf_on == env[i].pf_on && q.pf_min_us == env[i].min_us, "AVB_LOOP_PREFETCH %s, _MIN_US %s: %d %u",
		      env[i].on ? env[i].on : "unset", env[i].min ? env[i].min : "unset", q.pf_on, q.pf_min_us);
		prof_close(&q);
	}
	unsetenv("AVB_LOOP_PREFETCH");
	unsetenv("AVB_LOOP_PREFETCH_MIN_US");
	// AVB_LOOP_PROF=0: no counter opened, the passes timed and the slow ones recorded all the same; on otherwise
	static struct loop_prof t;
	setenv("AVB_LOOP_PROF", "0", 1);
	setenv("AVB_LOOP_SLOW_US", "1", 1);
	prof_open(&t);
	CHECK(!t.pmu_on && atomic_load(&t.mode) == PROF_NONE && t.err == 0 && t.n_ev == 0u && t.fd[0] == -1 &&
	      !prof_rearm_due(&t), "AVB_LOOP_PROF=0: no PMU");
	prof_begin(&t);
	for (uint64_t until = prof_ticks() + 5000u; prof_ticks() < until;) {
	}
	prof_end(&t);
	struct prof_rec r;
	CHECK(atomic_load(&t.passes) == 1u && prof_take(&t, &r) && r.have == 0u && r.phase[1] >= 5000u, "timed");
	prof_close(&t);
	unsetenv("AVB_LOOP_SLOW_US");
	const char *const on[] = {"1", "", NULL};
	for (unsigned i = 0; i < 3u; ++i) {
		static struct loop_prof q;
		memset(&q, 0, sizeof q);
		if (on[i] != NULL) {
			setenv("AVB_LOOP_PROF", on[i], 1);
		} else {
			unsetenv("AVB_LOOP_PROF");
		}
		prof_open(&q);
		CHECK(q.pmu_on, "AVB_LOOP_PROF %s: on", on[i] ? on[i] : "unset");
		prof_close(&q);
	}
	// not in busy mode: a no-op
	prof_begin(NULL);
	prof_when(NULL, 1, 2);
	prof_mark(NULL);
	prof_end(NULL);
}

int main(void)
{
	pmc();
	account();
	ring_full();
	ring_threads();
	longest();
	prefetch();
	rearm();
	describe();
	file();
	open_here();
	if (failures != 0) {
		printf("test_loop_prof: %d FAILED\n", failures);
		return 1;
	}
	printf("test_loop_prof: OK\n");
	return 0;
}
