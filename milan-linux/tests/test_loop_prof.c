// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loop_prof.c - milan-mediad -Z's per-pass record (loop_prof.h), what a host can run:
//   - prof_pmc_count: a user-space counter read, a 32-bit counter's wrap folded into the event's offset;
//   - prof_account: a pass under the slow threshold counted only; a slow one (counted from when its spin was due)
//     with its phases, its counter deltas and the spin's before it; the counts over the threshold, 100 and 150 us;
//     the core's cycles over its ticks; phases not marked; a pass without counts;
//   - the ring: 64 held, the rest dropped and counted, taken in order; a loop thread and a main thread at once,
//     every record in order and none lost but those counted;
//   - prof_format: the log line, exactly, and the longest a real one is within PROF_LINE; prof_describe for
//     each mode;
//   - the prefetch's part (loop_prefetch.h): made only with pf_min_us of the spin left, a skip counted and
//     recorded, its cost in the next pass's record and line, and gone from the one after;
//   - prof_open on this host: AVB_LOOP_SLOW_US, AVB_LOOP_PREFETCH and AVB_LOOP_PREFETCH_MIN_US, and either counters
//     that count (cycles and instructions, read()) or none with the reason. The Cortex-A53's events and the
//     user-space read need the board.

#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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
	// and its prefetch 10 us, 256 lines, 8 digits of cycles: it fits whole in rtc_poll's PROF_LINE, and behind
	// "rtc-poll: " in say()'s PROF_LINE + 64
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
	n = prof_format(&p, "listener", &r, b, sizeof b);
	CHECK(n == strlen(b) && n + sizeof "rtc-poll: " < PROF_LINE + 64u && n < sizeof b - 1u &&
	      strcmp(b + n - 17, ", 99999999 cycles") == 0, "%zu: %s", n, b);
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

static void describe(void)
{
	static struct loop_prof p;
	setup(&p);
	p.read_ns = 250;
	char b[480];
	prof_describe(&p, "talker", b, sizeof b);
	CHECK(strcmp(b, "talker loop PMU: 6 counters (cycles inst L1D-refill L2D-refill bus ld-stall), read in user "
			"space (perf_user_access 1), 0.25 us a read; arch counter 200000000 Hz; a slow pass: over 60 us; prefetch off "
			"(AVB_LOOP_PREFETCH=0)") == 0,
	      "%s", b);
	p.pf_on = true;
	p.pf_min_us = 20;
	prof_describe(&p, "talker", b, sizeof b);
	CHECK(strstr(b, "over 60 us; prefetch on (AVB_LOOP_PREFETCH=1), with 20 us or more of the spin left") != NULL,
	      "%s", b);
	atomic_store(&p.mode, PROF_READ);
	p.read_ns = 1200;
	prof_describe(&p, "talker", b, sizeof b);
	CHECK(strstr(b, "one read() of the group (no user-space read: perf_user_access 0), 1.20 us a read, 2.40 us a pass")
	      != NULL, "%s", b);
	atomic_store(&p.mode, PROF_READ_CI);
	p.n_ev = 2;
	p.read_ns_all = 2100;
	p.read_ns = 1500;
	prof_describe(&p, "listener", b, sizeof b);
	CHECK(strstr(b, "the 6 counters' read() took 4.20 us a pass (over 3.0 us): cycles inst only, 1.50 us a read; "
			"perf_user_access 1 reads all 6 in user space") != NULL, "%s", b);
	atomic_store(&p.mode, PROF_NONE);
	p.err = EACCES;
	prof_describe(&p, "listener", b, sizeof b);
	CHECK(strstr(b, "no counters (Permission denied): the passes are timed only") != NULL, "%s", b);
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
	char b[480];
	prof_describe(&p, "host", b, sizeof b);
	printf("test_loop_prof: %s\n", b);
	int mode = atomic_load(&p.mode);
	if (mode == PROF_NONE) {
		CHECK(p.err != 0 && p.n_ev == 0, "no counters: a reason (%d)", p.err);
	} else {
		CHECK(mode == PROF_READ && p.n_ev == 2u && p.read_ns < UINT32_MAX, "a host: cycles and instructions, read()");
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
	describe();
	open_here();
	if (failures != 0) {
		printf("test_loop_prof: %d FAILED\n", failures);
		return 1;
	}
	printf("test_loop_prof: OK\n");
	return 0;
}
