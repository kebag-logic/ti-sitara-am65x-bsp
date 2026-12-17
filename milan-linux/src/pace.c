// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// pace.c - see pace.h.
#include "pace.h"

#include <errno.h>
#include <time.h>

#include "media.h"

int64_t pace_wait(int64_t until)
{
	int64_t now = milan_mono_ns();
	if (until - now > PACE_SPIN_NS) {
		int64_t to = until - PACE_SPIN_NS;
		struct timespec ts = {.tv_sec = (time_t)(to / 1000000000), .tv_nsec = (long)(to % 1000000000)};
		while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {
			// a signal woke it early: sleep on to the same instant
		}
		now = milan_mono_ns();
	}
	while (now < until) {
		now = milan_mono_ns();
	}
	return now;
}

static void sent(struct pace *p, int64_t at)
{
	p->sent[p->next] = at;
	p->next = (p->next + 1u) % PACE_WINDOW;
	if (p->count < PACE_WINDOW) {
		p->count++;
	}
}

int64_t pace_slot(struct pace *p, int64_t spacing)
{
	int64_t now = milan_mono_ns();
	if (spacing <= 0 || p->mark == 0) {
		p->mark = now;
		sent(p, now);
		return now;
	}
	int64_t scheduled = p->mark + spacing;
	int64_t earliest = scheduled;
	if (p->count == PACE_WINDOW) {
		// sent[next] is the oldest: PACE_WINDOW slots before this one
		int64_t window = p->sent[p->next] + (int64_t)PACE_WINDOW * spacing - PACE_LATE_NS;
		earliest = window > earliest ? window : earliest;
	}
	if (now < earliest) {
		// the schedule moves on by the spacing, whatever held this slot up to
		// PACE_SHORT_NS later; past that, the schedule keeps the rest
		now = pace_wait(earliest);
		p->mark = now - PACE_SHORT_NS > scheduled ? now - PACE_SHORT_NS : scheduled;
	} else {
		p->mark = now;
	}
	sent(p, now);
	return now;
}
