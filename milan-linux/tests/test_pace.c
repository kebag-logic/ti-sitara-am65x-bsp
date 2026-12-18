// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_pace.c - pace_wait (pace.h) on a fake monotonic clock and a fake clock_nanosleep:
//   - a wait no further out than the spin never sleeps, and one past it sleeps once;
//   - a sleep target crossing a second boundary splits into sound seconds and nanoseconds;
//   - a signal interrupts the sleep, and the wait sleeps on to the same instant;
//   - a wait entered already past its time marks its time within PACE_LATE_NS of it, else the time less that;
//   - a sleep that ends late does not shorten the next spacing, nor puts ten sends inside 1 ms (at 1 Gb/s: a
//     first wake 120 us late, 40 us of work a slot, one timer 40 us or 10 us late);
//   - a clock read's overshoot does not add up across thirty waits;
//   - pace_spin never sleeps, and marks its time as pace_wait does.

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
static int fake_sleep(clockid_t clk, int flags, const struct timespec *ts, struct timespec *rem);
#define clock_nanosleep fake_sleep
#include "../src/pace.c"
#undef clock_nanosleep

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

// The fake clock and the fake sleep's state.
static int64_t now_ns;
static int64_t read_cost_ns;
static int64_t sleep_late_ns;
static int eintr_once;
static int sleeps;
static int64_t last_target;
static int64_t eintr_target; // 0 = none
static int bad_args;

// The monotonic clock: every read returns now_ns and costs read_cost_ns.
int64_t milan_mono_ns(void)
{
	int64_t t = now_ns;
	now_ns += read_cost_ns;
	return t;
}

// The fake sleep: checks its arguments, then moves the clock to the target.
static int fake_sleep(clockid_t clk, int flags, const struct timespec *ts, struct timespec *rem)
{
	if (clk != CLOCK_MONOTONIC || flags != TIMER_ABSTIME || rem != NULL) {
		bad_args++;
	}
	int64_t target = ts->tv_sec * 1000000000LL + ts->tv_nsec;
	if (ts->tv_nsec < 0 || ts->tv_nsec >= 1000000000) {
		bad_args++;
	}
	sleeps++;
	last_target = target;
	if (eintr_once) {
		eintr_once = 0;
		eintr_target = target;
		now_ns += (target - now_ns) / 2;
		return EINTR;
	}
	if (eintr_target != 0 && target != eintr_target) {
		bad_args++;
	}
	if (now_ns < target) {
		now_ns = target;
	}
	now_ns += sleep_late_ns;
	sleep_late_ns = 0;
	return 0;
}

// Back to a known state: the clock at now, every read costing cost.
static void reset(int64_t now, int64_t cost)
{
	now_ns = now;
	read_cost_ns = cost;
	sleep_late_ns = 0;
	eintr_once = 0;
	sleeps = 0;
	last_target = 0;
	eintr_target = 0;
	bad_args = 0;
}

// Case 1: the spin threshold.
static void spin_threshold(void)
{
	for (int64_t d = 19999; d <= 20001; d++) {
		reset(1000000000, 50);
		int64_t e = now_ns + d;
		int expected_sleeps = d > 20000;
		int64_t m = pace_wait(e);
		CHECK(m == e, "d %lld: mark %lld, expected %lld", (long long)d, (long long)m, (long long)e);
		CHECK(now_ns >= e, "d %lld: clock %lld, expected at least %lld", (long long)d, (long long)now_ns, (long long)e);
		CHECK(sleeps == expected_sleeps, "d %lld: sleeps %d, expected %d", (long long)d, sleeps, expected_sleeps);
		CHECK(bad_args == 0, "d %lld: bad args %d, expected 0", (long long)d, bad_args);
	}
}

// Case 2: the second boundary.
static void second_boundary(void)
{
	reset(1999990000, 50);
	int64_t e = 2000050000;
	int64_t expected = e - PACE_SPIN_NS;
	int64_t m = pace_wait(e);
	CHECK(m == e, "mark %lld, expected %lld", (long long)m, (long long)e);
	CHECK(sleeps == 1, "sleeps %d, expected 1", sleeps);
	CHECK(last_target == expected, "last target %lld, expected %lld", (long long)last_target, (long long)expected);
	CHECK(bad_args == 0, "bad args %d, expected 0", bad_args);
}

// Case 3: a signal.
static void a_signal(void)
{
	reset(5000000000, 50);
	eintr_once = 1;
	int64_t e = now_ns + 100000;
	int64_t expected = e - PACE_SPIN_NS;
	int64_t m = pace_wait(e);
	CHECK(m == e, "mark %lld, expected %lld", (long long)m, (long long)e);
	CHECK(sleeps == 2, "sleeps %d, expected 2", sleeps);
	CHECK(eintr_target == expected, "eintr target %lld, expected %lld", (long long)eintr_target, (long long)expected);
	CHECK(bad_args == 0, "bad args %d, expected 0", bad_args);
}

// Case 4: already past.
static void already_past(void)
{
	const int64_t e0 = 7000000000;
	int64_t expected = e0 + 5000 - PACE_LATE_NS;
	reset(e0 + 5000, 50);
	int64_t m = pace_wait(e0);
	CHECK(m == expected, "mark %lld, expected %lld", (long long)m, (long long)expected);
	CHECK(sleeps == 0, "sleeps %d, expected 0", sleeps);
	reset(e0 + 500, 50);
	m = pace_wait(e0);
	CHECK(m == e0, "mark %lld, expected %lld", (long long)m, (long long)e0);
}

// Case 5's slot rhythm: a send every SLOT ns, WORK ns of work per slot, and the
// wait holds the marks GAP = SLOT - PACE apart.
#define SLOT 125000
#define PACE 12176
#define GAP (SLOT - PACE)
#define WORK 40000

// Case 5: a late sleep must not shorten the next spacing.
static void late_sleep(int64_t latency)
{
	reset(1000000000 + 120000, 50);
	int64_t start = 1000000000;
	int64_t mark = 0;
	int64_t sends[20];
	for (int i = 0; i < 20; i++) {
		int64_t wake = start + (int64_t)i * SLOT;
		if (now_ns < wake) {
			now_ns = wake;
		}
		now_ns += WORK;
		if (i == 1) {
			sleep_late_ns = latency;
		}
		if (mark == 0) {
			mark = milan_mono_ns();
		} else {
			mark = pace_wait(mark + GAP);
		}
		sends[i] = now_ns;
	}
	for (int i = 1; i < 20; i++) {
		int64_t gap = sends[i] - sends[i - 1];
		CHECK(gap >= GAP - PACE_LATE_NS, "latency %lld, slot %d: gap %lld, expected %lld", (long long)latency, i,
		      (long long)gap, (long long)(GAP - PACE_LATE_NS));
	}
	for (int i = 9; i < 20; i++) {
		int64_t span = sends[i] - sends[i - 9];
		CHECK(span >= 1000000, "latency %lld, slot %d: span %lld, expected at least 1000000", (long long)latency, i,
		      (long long)span);
	}
}

// Case 6: a clock read's overshoot does not add up.
static void read_overshoot(void)
{
	reset(3000000000, 800);
	int64_t mark = milan_mono_ns();
	int64_t m0 = mark;
	for (int i = 1; i <= 30; i++) {
		mark = pace_wait(mark + 112824);
		CHECK(mark == m0 + (int64_t)i * 112824, "i %d: mark %lld, expected %lld", i, (long long)mark,
		      (long long)(m0 + (int64_t)i * 112824));
	}
}

// pace_spin (milan-mediad -Z): never sleeps, however far the wait, and marks its time as pace_wait does
static void spin_only(void)
{
	now_ns = 1000000000LL;
	read_cost_ns = 700;
	sleeps = 0;
	int64_t mark = pace_spin(now_ns + 500000);
	CHECK(sleeps == 0, "pace_spin slept %d times", sleeps);
	CHECK(mark == 1000500000LL, "a spin on time marks its time: %lld", (long long)mark);
	CHECK(now_ns >= 1000500000LL, "the spin ended before its time: %lld", (long long)now_ns);
	now_ns = 2000000000LL;
	mark = pace_spin(now_ns - 3 * PACE_LATE_NS);
	CHECK(sleeps == 0, "pace_spin slept %d times", sleeps);
	CHECK(mark == 2000000000LL - PACE_LATE_NS, "entered past its time: the time less PACE_LATE_NS, %lld",
	      (long long)mark);
	read_cost_ns = 0;
}

int main(void)
{
	spin_only();
	spin_threshold();
	second_boundary();
	a_signal();
	already_past();
	late_sleep(40000);
	late_sleep(10000);
	read_overshoot();
	if (failures != 0) {
		printf("test_pace: %d FAILED\n", failures);
		return 1;
	}
	printf("test_pace: OK\n");
	return 0;
}