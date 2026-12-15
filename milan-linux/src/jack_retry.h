// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// jack_retry.h - when milan-mediad's housekeeping loop tries again to open one
// direction of the jack's codec (-j), its playback or its capture: each on its
// own, until it is attached. A direction that does not open may be one whose
// driver still probes (at boot, seconds after the daemon), one that another
// process holds for a while, or one the device tree does not have: none of
// these can be told apart from the failed open, so no direction is given up.
// Tried at once, then each second for JACK_RETRY_FAST tries (the codec's probe
// at boot), then at twice the interval after each failure, at most
// JACK_RETRY_CAP_TICKS apart: a direction that never opens costs one failed
// open every 10 s. Its failure is logged once (jack_retry_failed).

#ifndef MILAN_JACK_RETRY_H
#define MILAN_JACK_RETRY_H

#include <stdbool.h>

#define JACK_RETRY_FIRST_TICKS 10u      // housekeeping ticks (100 ms) between the first tries: 1 s
#define JACK_RETRY_FAST 30u             // failed tries at that interval: 30 s
#define JACK_RETRY_CAP_TICKS 100u       // the longest interval: 10 s

struct jack_retry {
	bool want;                      // not attached yet: tried again
	unsigned wait;                  // housekeeping ticks before the next try
	unsigned failed;                // tries that failed
	bool told;                      // its failure was logged
};

// A direction wanted (or not): its first try at the next housekeeping tick.
static inline void jack_retry_init(struct jack_retry *r, bool want)
{
	*r = (struct jack_retry){.want = want};
}

// Once per housekeeping tick: whether to try to open the direction now.
static inline bool jack_retry_due(struct jack_retry *r)
{
	if (!r->want) {
		return false;
	}
	if (r->wait > 0) {
		r->wait--;
		return false;
	}
	return true;
}

// Housekeeping ticks to wait after `failed` failed tries.
static inline unsigned jack_retry_interval(unsigned failed)
{
	unsigned ticks = JACK_RETRY_FIRST_TICKS;
	for (unsigned k = JACK_RETRY_FAST; k < failed && ticks < JACK_RETRY_CAP_TICKS; ++k) {
		ticks *= 2u;
	}
	return ticks < JACK_RETRY_CAP_TICKS ? ticks : JACK_RETRY_CAP_TICKS;
}

// The try failed: the next is due after jack_retry_interval. True once, when
// to log it: at the first failure where `refused` (the device opened but could
// not be attached), or else once the first-second tries are spent; then never.
static inline bool jack_retry_failed(struct jack_retry *r, bool refused)
{
	r->failed++;
	r->wait = jack_retry_interval(r->failed) - 1u;
	if (r->told || (!refused && r->failed < JACK_RETRY_FAST)) {
		return false;
	}
	r->told = true;
	return true;
}

// Attached, or no longer wanted: never tried again.
static inline void jack_retry_done(struct jack_retry *r)
{
	r->want = false;
}

#endif // MILAN_JACK_RETRY_H
