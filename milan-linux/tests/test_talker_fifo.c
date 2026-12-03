// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_talker_fifo.c - the talker's FIFO (talker_fifo.h) against a modelled
// USB host: 6 frames per slot, its packets sometimes a slot or two late.
//
// Each slot logs the PDU it sends: silence, or the index of its first frame.
//
//   - a start and a stop count no underrun, and the PDUs carry every frame in
//     order without silence between them. Before, each session counted 73;
//   - a 3 ms gap: one run of silence, all of it counted, and the late packets
//     after it absorbed by the cushion primed again;
//   - a host that stops while the stream primes: its frames are dropped, not
//     sent first in its next session.
//
// Built and run by make check.

#include "talker_fifo.h"

#include <stdio.h>

#define FPP 6u
#define TARGET 48u
#define IDLE_SLOTS 80u
#define SLOTS 4000u
#define SILENT (-1L)

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

// Frames the host's packets put in the buffer before slot k's wake.
typedef unsigned (*arrivals_fn)(unsigned k);

struct run {
	long pdu[SLOTS];                // SILENT, or the first frame's index
	uint64_t underruns;
	unsigned stopped;               // slots that returned TFIFO_STOPPED
	unsigned first_stop;            // the first of them, SLOTS if none
};

static void play(struct run *r, arrivals_fn host)
{
	struct tfifo f;
	tfifo_init(&f, TARGET, FPP, IDLE_SLOTS, false);
	uint64_t sent = 0;
	long level = 0;
	r->stopped = 0;
	r->first_stop = SLOTS;
	for (unsigned k = 0; k < SLOTS; ++k) {
		unsigned a = host(k);
		sent += a;
		level += (long)a;
		r->pdu[k] = SILENT;
		switch (tfifo_slot(&f, sent, level)) {
		case TFIFO_TAKE:
			r->pdu[k] = (long)(sent - (uint64_t)level);
			level -= (long)FPP;
			break;
		case TFIFO_STOPPED:
			level = 0;
			r->stopped++;
			r->first_stop = r->first_stop < k ? r->first_stop : k;
			break;
		case TFIFO_SILENCE:
			break;
		}
	}
	r->underruns = f.underruns;
}

// The silent PDUs between the first and the last that carry frames, the runs
// they form, and whether the frames carried follow each other.
struct shape {
	unsigned silent, runs;
	int in_order;
	long first_frame;
};

static struct shape shape_of(const struct run *r, unsigned from, unsigned to)
{
	struct shape s = {0, 0, 1, SILENT};
	unsigned first = to, last = from;
	for (unsigned k = from; k < to; ++k) {
		if (r->pdu[k] != SILENT) {
			first = first < k ? first : k;
			last = k;
		}
	}
	long next = SILENT;
	for (unsigned k = first; k <= last && first < to; ++k) {
		if (r->pdu[k] == SILENT) {
			s.silent++;
			if (r->pdu[k - 1] != SILENT) {
				s.runs++;
			}
			continue;
		}
		if (next != SILENT && r->pdu[k] != next) {
			s.in_order = 0;
		}
		if (s.first_frame == SILENT) {
			s.first_frame = r->pdu[k];
		}
		next = r->pdu[k] + (long)FPP;
	}
	return s;
}

// a host that sends from slot 100 to slot 3000, on time
static unsigned steady(unsigned k)
{
	return k >= 100 && k < 3000 ? FPP : 0;
}

// the same with a 3 ms pause at slot 1000, and from slot 1044 each 7th packet
// two slots late
static unsigned gap(unsigned k)
{
	if (k >= 1000 && k < 1024) {
		return 0;
	}
	if (k >= 1044 && k < 3000) {
		unsigned p = (k - 1044) % 7;
		return p == 0 || p == 1 ? 0 : p == 2 ? 3 * FPP : FPP;
	}
	return steady(k);
}

// 24 frames at slot 100, then nothing until a session from slot 1000 to 3000
static unsigned stops_priming(unsigned k)
{
	if (k >= 100 && k < 104) {
		return FPP;
	}
	return k >= 1000 && k < 3000 ? FPP : 0;
}

static struct run r;

int main(void)
{
	char d[160];

	play(&r, steady);
	struct shape s = shape_of(&r, 0, SLOTS);
	snprintf(d, sizeof d, "underruns %llu, %u silent PDUs inside the stream, frames in order %d",
		 (unsigned long long)r.underruns, s.silent, s.in_order);
	check("a start and a stop count no underrun", r.underruns == 0 && s.silent == 0 && s.in_order, d);
	snprintf(d, sizeof d, "stopped at slot %u, %u slots after the last frame", r.first_stop, r.first_stop - 3000);
	check("the stop is seen after the idle slots", r.stopped == 1 && r.first_stop == 3000 + IDLE_SLOTS - 1, d);

	play(&r, gap);
	s = shape_of(&r, 0, SLOTS);
	snprintf(d, sizeof d, "%u silent PDUs in %u runs, underruns %llu, frames in order %d", s.silent, s.runs,
		 (unsigned long long)r.underruns, s.in_order);
	check("a 3 ms gap is one run of silence, all of it counted", s.runs == 1 && r.underruns == s.silent && s.in_order,
	      d);
	struct shape after = shape_of(&r, 1100, 2990);
	snprintf(d, sizeof d, "%u silent PDUs from 1100 to 2990", after.silent);
	check("the late packets after it cost nothing", after.silent == 0, d);

	play(&r, stops_priming);
	s = shape_of(&r, 1000, SLOTS);
	snprintf(d, sizeof d, "first frame sent %ld (the session's first is 24), stopped %u times, underruns %llu",
		 s.first_frame, r.stopped, (unsigned long long)r.underruns);
	check("frames left by a stop in priming are dropped", s.first_frame == 24 && r.underruns == 0, d);

	printf("%s\n", failures ? "FAIL" : "PASS");
	return failures ? 1 : 0;
}
