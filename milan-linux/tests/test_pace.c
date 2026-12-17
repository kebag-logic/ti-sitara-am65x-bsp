// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_pace.c - pace_wait and pace_slot (pace.h) on a fake monotonic clock and a fake clock_nanosleep:
//   - a wait no further out than the spin never sleeps, and one past it sleeps once; it ends no sooner than its time;
//   - a sleep target crossing a second boundary splits into sound seconds and nanoseconds;
//   - a signal interrupts the sleep, and the wait sleeps on to the same instant;
//   - a slot entered already past its time does not wait and marks the time it found;
//   - a sleep that ends late shortens only the next spacing, by its lateness but by PACE_SHORT_NS at most, and
//     never puts ten sends inside nine spacings less PACE_LATE_NS, 1.014 ms at 1 Gb/s (a first wake 120 us late,
//     40 us of work a slot, one timer 40, 10 or 120 us late);
//   - a clock read's overshoot does not add up across thirty slots;
//   - a catch-up's lag closes although its waits end late: a first wake 2 ms late, at 1 Gb/s with every sleep
//     30 us late, and at 10 Gb/s with every tenth 40 us late. Marking every late wait's end kept every overshoot,
//     and that lag did not close (the microphone input then took it for frames in excess).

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
		CHECK(m >= e && m < e + 100, "d %lld: ended %lld, expected %lld to %lld", (long long)d, (long long)m,
		      (long long)e, (long long)(e + 99));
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
	CHECK(m >= e && m < e + 100, "ended %lld, expected %lld to %lld", (long long)m, (long long)e, (long long)(e + 99));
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
	CHECK(m >= e && m < e + 100, "ended %lld, expected %lld to %lld", (long long)m, (long long)e, (long long)(e + 99));
	CHECK(sleeps == 2, "sleeps %d, expected 2", sleeps);
	CHECK(eintr_target == expected, "eintr target %lld, expected %lld", (long long)eintr_target, (long long)expected);
	CHECK(bad_args == 0, "bad args %d, expected 0", bad_args);
}

// Case 4: already past.
static void already_past(void)
{
	const int64_t spacing = 112824;
	for (int64_t past = 500; past <= 5000; past += 4500) {
		reset(7000000000, 50);
		struct pace p = {0};
		(void)pace_slot(&p, spacing);
		int64_t m0 = p.mark;
		now_ns = m0 + spacing + past;
		int64_t found = now_ns;
		int64_t at = pace_slot(&p, spacing);
		CHECK(at == found && p.mark == found, "past %lld: went %lld, mark %lld, expected both %lld", (long long)past,
		      (long long)at, (long long)p.mark, (long long)found);
		CHECK(sleeps == 0, "past %lld: sleeps %d, expected 0", (long long)past, sleeps);
	}
}

// Case 5's slot rhythm: a send every SLOT ns, WORK ns of work per slot, and the
// wait holds the marks GAP = SLOT - PACE apart.
#define SLOT 125000
#define PACE 12176
#define GAP (SLOT - PACE)
#define WORK 40000

// Case 5: a late sleep shortens only the next spacing, by its lateness but by PACE_SHORT_NS at most (a sleep 120 us
// late, a thread preempted, would otherwise send the next slot 100 us short of the spacing), and ten sends never fit
// in nine spacings less PACE_LATE_NS.
static void late_sleep(int64_t latency)
{
	reset(1000000000 + 120000, 50);
	int64_t start = 1000000000;
	struct pace p = {0};
	int64_t sends[40];
	int late_at = -1;
	for (int i = 0; i < 40; i++) {
		int64_t wake = start + (int64_t)i * SLOT;
		if (now_ns < wake) {
			now_ns = wake;
		}
		now_ns += WORK;
		if (i == 1 || i == 15) {
			sleep_late_ns = latency;
			late_at = i;
		}
		int s0 = sleeps;
		sends[i] = pace_slot(&p, GAP);
		if (late_at == i && sleeps == s0) {
			sleep_late_ns = 0;   // no sleep took it
			late_at = -1;
		}
	}
	int64_t over = latency > PACE_SPIN_NS ? latency - PACE_SPIN_NS : 0;
	for (int i = 1; i < 40; i++) {
		int64_t gap = sends[i] - sends[i - 1];
		int64_t want = GAP - (over < PACE_SHORT_NS ? over : PACE_SHORT_NS) - PACE_LATE_NS;
		CHECK(gap >= want, "latency %lld, slot %d: gap %lld, expected at least %lld", (long long)latency, i,
		      (long long)gap, (long long)want);
	}
	for (int i = 9; i < 40; i++) {
		int64_t span = sends[i] - sends[i - 9];
		CHECK(span >= 9 * GAP - PACE_LATE_NS && span >= 1000000, "latency %lld, slot %d: span %lld, expected at "
		      "least %lld", (long long)latency, i, (long long)span, (long long)(9 * GAP - PACE_LATE_NS));
	}
}

// Case 6: a clock read's overshoot does not add up.
static void read_overshoot(void)
{
	reset(3000000000, 800);
	struct pace p = {0};
	(void)pace_slot(&p, 112824);
	int64_t m0 = p.mark;
	for (int i = 1; i <= 30; i++) {
		(void)pace_slot(&p, 112824);
		CHECK(p.mark == m0 + (int64_t)i * 112824, "i %d: mark %lld, expected %lld", i, (long long)p.mark,
		      (long long)(m0 + (int64_t)i * 112824));
	}
}

// Case 7: a catch-up's lag closes although its waits end late. The talker wakes for slot i at start + i x SLOT, or
// at once when it is behind; WORK2 ns of work a slot; the lag is how late a slot's PDUs go after its time.
#define WORK2 20000
static void catch_up(int64_t pace, int every, int64_t latency, int slots, int64_t want_lag)
{
	reset(5000000000, 50);
	const int64_t start = 5000000000 - 2000000;   // the first wake 2 ms late
	struct pace p = {0};
	int64_t lag = 0, worst_end = 0;
	for (int i = 0; i < slots; i++) {
		int64_t wake = start + (int64_t)i * SLOT;
		if (now_ns < wake) {
			now_ns = wake;
		}
		now_ns += WORK2;
		if (i % every == 0) {
			sleep_late_ns = latency;
		}
		int64_t at = pace_slot(&p, SLOT - pace);
		sleep_late_ns = 0;
		lag = at - wake;
		if (i >= slots - 100 && lag > worst_end) {
			worst_end = lag;
		}
	}
	CHECK(worst_end <= want_lag, "pace %lld, every %d waits %lld ns late: lag over the last 100 of %d slots up to "
	      "%lld ns, expected at most %lld", (long long)pace, every, (long long)latency, slots, (long long)worst_end,
	      (long long)want_lag);
}

int main(void)
{
	spin_threshold();
	second_boundary();
	a_signal();
	already_past();
	late_sleep(40000);
	late_sleep(10000);
	late_sleep(120000);
	read_overshoot();
	catch_up(12176, 1, 30000, 1000, 2 * WORK2);
	catch_up(1217, 10, 40000, 4000, 2 * WORK2);
	if (failures != 0) {
		printf("test_pace: %d FAILED\n", failures);
		return 1;
	}
	printf("test_pace: OK\n");
	return 0;
}