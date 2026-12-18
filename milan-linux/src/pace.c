// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// pace.c - see pace.h.
#include "pace.h"

#include <errno.h>
#include <time.h>

#include "media.h"

int64_t pace_wait(int64_t earliest)
{
	int64_t now = milan_mono_ns();
	if (earliest - now > PACE_SPIN_NS) {
		int64_t until = earliest - PACE_SPIN_NS;
		struct timespec ts = {.tv_sec = (time_t)(until / 1000000000), .tv_nsec = (long)(until % 1000000000)};
		while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {
			// a signal woke it early: sleep on to the same instant
		}
		now = milan_mono_ns();
	}
	while (now < earliest) {
		now = milan_mono_ns();
	}
	return now - earliest > PACE_LATE_NS ? now - PACE_LATE_NS : earliest;
}

int64_t pace_spin(int64_t earliest)
{
	int64_t now = milan_mono_ns();
	while (now < earliest) {
		now = milan_mono_ns();
	}
	return now - earliest > PACE_LATE_NS ? now - PACE_LATE_NS : earliest;
}
