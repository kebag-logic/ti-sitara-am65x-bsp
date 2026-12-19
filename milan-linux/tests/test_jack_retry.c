// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_jack_retry.c - the retry schedule of jack_retry.h, one housekeeping
// tick per loop iteration, in simulated time: deterministic, no thread.
//
// A direction that is wanted is tried again to open until it is attached.
// Required:
//
//   - a direction that is not wanted is never due, at any tick;
//   - the interval table: 10 ticks for the first 30 failed tries, then
//     doubled after each failure, at most JACK_RETRY_CAP_TICKS apart;
//   - a direction that always fails, never refused: tries at 0,10,...,300,
//     then at 320,360,440,540,640,740, the gap between two consecutive
//     tries never above the cap; the failure is logged once, on the 30th
//     failed try;
//   - a direction that is refused: its first failure is logged at once,
//     and never logged again;
//   - two directions staggered: the one done at its first try is never due
//     again; the other is done at its first try at or after tick 55, and
//     its failures were never logged.
//
// Built and run by make check. Exit 0 = pass, 1 = fail.

#include "jack_retry.h"

#include <stdio.h>
#include <string.h>

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	failures += !ok;
}

// ---- case 1: a direction that is not wanted is never due --------------------------

static void case_not_wanted(void)
{
	struct jack_retry r;
	unsigned due = 0;
	char detail[64];

	jack_retry_init(&r, false);
	for (unsigned t = 0; t < 1000u; ++t) {
		due += jack_retry_due(&r);
	}
	snprintf(detail, sizeof detail, "%u of 1000 ticks due, want 0", due);
	check("not wanted: never due", due == 0u, detail);
}

// ---- case 2: the interval table ---------------------------------------------------

static void case_interval_table(void)
{
	unsigned bad_failed = 0, bad_got = 0, bad_want = 0;
	bool found = false;
	char detail[128];

	for (unsigned failed = 0; failed <= 1000u; ++failed) {
		unsigned want;
		unsigned got;

		if (failed <= 30u) {
			want = 10u;
		} else if (failed == 31u) {
			want = 20u;
		} else if (failed == 32u) {
			want = 40u;
		} else if (failed == 33u) {
			want = 80u;
		} else {
			want = 100u;
		}
		got = jack_retry_interval(failed);
		if (got != want && !found) {
			found = true;
			bad_failed = failed;
			bad_got = got;
			bad_want = want;
		}
	}
	if (found) {
		snprintf(detail, sizeof detail, "interval(%u) = %u, want %u",
			 bad_failed, bad_got, bad_want);
	} else {
		snprintf(detail, sizeof detail,
			 "interval(0..30) = 10, (31) = 20, (32) = 40, (33) = 80, (34..1000) = 100");
	}
	check("interval table", !found, detail);
}

// ---- case 3: a direction that always fails ----------------------------------------

static void case_always_fails(void)
{
	struct jack_retry r;
	unsigned t[1024];
	unsigned n = 0;
	unsigned max_gap = 0;
	unsigned told_times = 0;
	unsigned told_try = 0;
	bool ok;
	char detail[192];

	jack_retry_init(&r, true);
	for (unsigned tick = 0; tick < 10000u; ++tick) {
		if (!jack_retry_due(&r)) {
			continue;
		}
		if (n < 1024u) {
			t[n] = tick;
		}
		++n;
		if (jack_retry_failed(&r, false)) {
			++told_times;
			told_try = n;
		}
	}
	for (unsigned i = 1; i < n && i < 1024u; ++i) {
		unsigned gap = t[i] - t[i - 1];

		if (gap > max_gap) {
			max_gap = gap;
		}
	}
	ok = n >= 37u;
	for (unsigned i = 0; ok && i < 31u; ++i) {
		ok = t[i] == 10u * i;
	}
	static const unsigned later[6] = {320u, 360u, 440u, 540u, 640u, 740u};

	for (unsigned i = 0; ok && i < 6u; ++i) {
		ok = t[31u + i] == later[i];
	}
	ok = ok && max_gap <= 100u && told_times == 1u && told_try == 30u;
	if (n >= 37u) {
		snprintf(detail, sizeof detail,
			 "%u tries, tries 31..37 at %u,%u,%u,%u,%u,%u,%u, max gap %u, failed logged %u time(s) on try %u",
			 n, t[30], t[31], t[32], t[33], t[34], t[35], t[36],
			 max_gap, told_times, told_try);
	} else {
		snprintf(detail, sizeof detail,
			 "%u tries, fewer than 37, max gap %u, failed logged %u time(s) on try %u",
			 n, max_gap, told_times, told_try);
	}
	check("always failing: backoff to the cap, logged once", ok, detail);
}

// ---- case 4: a direction that is refused ------------------------------------------

static void case_refused(void)
{
	struct jack_retry r;
	unsigned n = 0;
	unsigned first_tick = 0;
	unsigned later_logs = 0;
	bool first_logged = false;
	char detail[96];

	jack_retry_init(&r, true);
	for (unsigned tick = 0; tick <= 2000u; ++tick) {
		if (!jack_retry_due(&r)) {
			continue;
		}
		if (n == 0) {
			first_tick = tick;
		}
		++n;
		if (jack_retry_failed(&r, true)) {
			if (n == 1) {
				first_logged = true;
			} else {
				++later_logs;
			}
		}
	}
	snprintf(detail, sizeof detail, "%u tries, first at %u, first logged: %s, later logs: %u",
		 n, first_tick, first_logged ? "yes" : "no", later_logs);
	check("refused: logged once at the first failure", first_logged && later_logs == 0u, detail);
}

// ---- case 5: two directions, staggered --------------------------------------------

static void case_staggered(void)
{
	struct jack_retry a, b;
	unsigned b_tick[16];
	unsigned na = 0, nb = 0;
	unsigned a_first = 0, b_done_tick = 0;
	unsigned a_after = 0, b_after = 0;
	unsigned b_told = 0;
	bool b_done = false;
	bool ok;
	char detail[192];

	jack_retry_init(&a, true);
	jack_retry_init(&b, true);
	for (unsigned tick = 0; tick < 2000u; ++tick) {
		bool da = jack_retry_due(&a);
		bool db = jack_retry_due(&b);

		if (b_done) {
			if (da) {
				++a_after;
			}
			if (db) {
				++b_after;
			}
		}
		if (da) {
			++na;
			if (na == 1) {
				a_first = tick;
				jack_retry_done(&a);
			}
		}
		if (db && !b_done) {
			if (nb < 16u) {
				b_tick[nb] = tick;
			}
			++nb;
			if (tick >= 55u) {
				b_done = true;
				b_done_tick = tick;
				jack_retry_done(&b);
			} else if (jack_retry_failed(&b, false)) {
				++b_told;
			}
		}
	}
	ok = na == 1u && a_first == 0u && nb == 7u && b_done && b_done_tick == 60u
		&& a_after == 0u && b_after == 0u && b_told == 0u;
	for (unsigned i = 0; ok && i < nb; ++i) {
		ok = b_tick[i] == 10u * i;
	}
	if (nb <= 16u) {
		char ticks[80];
		unsigned tlen = 0;

		ticks[0] = '\0';
		if (nb > 0) {
			tlen = (unsigned)snprintf(ticks, sizeof ticks, "%u", b_tick[0]);
			for (unsigned i = 1; i < nb; ++i) {
				int more = snprintf(ticks + tlen, sizeof ticks - tlen, ",%u", b_tick[i]);

				if (more < 0 || (unsigned)more >= sizeof ticks - tlen) {
					break;
				}
				tlen += (unsigned)more;
			}
		}
		snprintf(detail, sizeof detail,
			 "a: %u tries, first at %u; b: %u tries at %s, done at %u; due after done: a %u, b %u; b logs %u",
			 na, a_first, nb, ticks, b_done_tick, a_after, b_after, b_told);
	} else {
		snprintf(detail, sizeof detail,
			 "a: %u tries, first at %u; b: %u tries, done at %u; due after done: a %u, b %u; b logs %u",
			 na, a_first, nb, b_done_tick, a_after, b_after, b_told);
	}
	check("staggered: done ends the retries", ok, detail);
}

int main(void)
{
	case_not_wanted();
	case_interval_table();
	case_always_fails();
	case_refused();
	case_staggered();
	printf("test_jack_retry: %s\n", failures ? "FAIL" : "all passed");
	return failures ? 1 : 0;
}