// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_cushion.c - the talker's cushion and its servo (talker.c) against a
// modelled USB host that stops sending for a while, as a busy host does.
//
// The model runs the talker's slot loop on the real FIFO (talker_fifo.c), servo
// (servo.c) and guard (cushion.c). The host follows the feedback, its clock
// HOST_PPM off, and its packets come a slot or two late now and then. Its
// frames go into a capture buffer of the gadget's size, which overruns, and
// loses what it holds, when full.
//
// The requirement: the profile's cushion, 144 frames (3 ms), the most the
// owner's 5 ms bound from the USB host to presentation leaves beside the 2 ms
// presentation time offset, rides a host gap of GAP_MS ms, the frames delayed,
// not lost, bit-exactly:
//
//   - no silent PDU once the stream runs, no frame dropped, no overrun of the
//     capture buffer;
//   - the feedback never asked outside the gadget's range (fb_max 5: +0.5 %);
//   - the servo locked again within RELOCK_S seconds of the gap.
//
// A gap of LIMIT_MS ms is past what the cushion holds: it must send silent
// PDUs, so the limit the profile documents is the one it has.
//
// usage: test_cushion [TARGET MAX]   (the profile's levels; 144 288 by default)
// Built and run by make check. Exit 0 = pass, 1 = fail.

#include "cushion.h"
#include "servo.h"
#include "talker_fifo.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define FPP 6u
#define SLOT_S 125e-6
#define SLOTS_PER_S 8000u
#define SERVO_SLOTS 400u                // talker.c: a servo update every 50 ms
#define IDLE_SLOTS 80u                  // talker.c: 10 ms without a frame, the host stopped
#define PITCH_MIN 750000L               // the gadget's "Capture Pitch" range with fb_max 5
#define PITCH_MAX 1005000L
#define BUFFER 672u                     // the capture PCM: 16 periods of 42 frames, 64 KiB
#define RING 8u
#define GAP_MS 2u                       // the host gap the profile rides
#define LIMIT_MS 3u                     // a host gap it does not ride
#define RELOCK_S 30u
#define RUN_S 90u
#define GAP_AT_S 40u

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

struct result {
	uint64_t silent;                // silent PDUs after the stream first ran
	uint64_t dropped;               // frames the guard dropped
	uint64_t xruns;                 // capture buffer overruns
	long level_min, level_max;      // after the first lock
	long pitch_min, pitch_max;
	double relock_s;                // from the gap's end to the servo locked again; -1 never
	double lock_s;                  // from the start to the first lock
};

struct host {
	double ppm;                     // its bus clock against gPTP
	double acc;                     // frames owed, fractional
	uint32_t rng;
	unsigned arrive[RING];          // frames landing in each coming slot
};

static unsigned jitter(struct host *h)
{
	h->rng = h->rng * 1664525u + 1013904223u;
	unsigned r = (h->rng >> 8) % 100u;
	return r < 90u ? 0u : r < 98u ? 1u : 2u;
}

// One run: `gaps` host gaps of `gap_ms` ms, the first at `gap_at_s`, `every_s` apart.
static struct result play(unsigned target, unsigned max, double ppm, unsigned gap_ms, unsigned gap_at_s,
			  unsigned gaps, unsigned every_s)
{
	struct result r = {.level_min = 1L << 30, .level_max = 0, .pitch_min = 1000000, .pitch_max = 1000000,
			   .relock_s = -1, .lock_s = -1};
	struct host h = {.ppm = ppm, .rng = 12345u};
	struct tfifo f;
	struct servo s;
	tfifo_init(&f, target, FPP, IDLE_SLOTS, false);
	servo_init(&s, target, (double)PITCH_MIN - 1e6, (double)PITCH_MAX - 1e6);
	long pitch = 1000000, level = 0;
	uint64_t taken = 0;
	double sum = 0;
	unsigned n = 0;
	int ran = 0, locked_once = 0;
	uint64_t last_gap_end = 0;
	int relock_pending = 0;
	for (uint64_t k = 0; k < (uint64_t)RUN_S * SLOTS_PER_S; ++k) {
		// the host: one packet a microframe at the pitch it is told, unless it is in a gap
		int in_gap = 0;
		for (unsigned g = 0; g < gaps; ++g) {
			uint64_t a = (uint64_t)(gap_at_s + g * every_s) * SLOTS_PER_S;
			if (k >= a && k < a + gap_ms * 8u) {
				in_gap = 1;
			}
			if (k == a + gap_ms * 8u) {
				last_gap_end = k;
				relock_pending = 1;
			}
		}
		if (!in_gap) {
			h.acc += FPP * (double)pitch / 1e6 * (1.0 + h.ppm * 1e-6);
			unsigned frames = (unsigned)h.acc;
			h.acc -= frames;
			h.arrive[(k + jitter(&h)) % RING] += frames;
		}
		level += h.arrive[k % RING];
		h.arrive[k % RING] = 0;
		if (level > (long)BUFFER) {
			r.xruns++;
			level = 0;              // the PCM stopped: what it held is lost
		}

		// the talker's slot, as talker.c runs it
		uint64_t total = taken + (uint64_t)level;
		long seen = level;
		if (seen > (long)max) {
			long excess = seen - (long)target;
			r.dropped += (uint64_t)excess;
			taken += (uint64_t)excess;
			level -= excess;
			seen = target;
		}
		enum tfifo_action act = tfifo_slot(&f, total, level);
		if (act == TFIFO_TAKE) {
			taken += FPP;
			level -= FPP;
			ran = 1;
		} else if (ran) {
			r.silent++;
		}
		if (act == TFIFO_STOPPED) {
			servo_init(&s, target, s.lo, s.hi);
			pitch = 1000000;
		}
		if (f.state == TFIFO_RUNNING) {
			sum += (double)seen;
			n++;
			if (locked_once) {
				r.level_min = seen < r.level_min ? seen : r.level_min;
				r.level_max = seen > r.level_max ? seen : r.level_max;
			}
		}
		if ((k + 1) % SERVO_SLOTS == 0u && f.state == TFIFO_RUNNING && n > 0) {
			double o = servo_step(&s, sum / n, n * SLOT_S);
			pitch = 1000000 + lround(o);
			pitch = pitch < PITCH_MIN ? PITCH_MIN : pitch > PITCH_MAX ? PITCH_MAX : pitch;
			r.pitch_min = pitch < r.pitch_min ? pitch : r.pitch_min;
			r.pitch_max = pitch > r.pitch_max ? pitch : r.pitch_max;
			sum = 0;
			n = 0;
			if (s.locked && !locked_once) {
				locked_once = 1;
				r.lock_s = (double)k * SLOT_S;
			}
			if (s.locked && relock_pending) {
				relock_pending = 0;
				r.relock_s = (double)(k - last_gap_end) * SLOT_S;
			}
		}
	}
	return r;
}

static void scenario(const char *name, unsigned target, unsigned max, double ppm, unsigned gap_ms, unsigned gaps,
		     unsigned every_s, int need_relock)
{
	struct result r = play(target, max, ppm, gap_ms, GAP_AT_S, gaps, every_s);
	char d[320];
	snprintf(d, sizeof d,
		 "silent PDUs %llu, dropped %llu, buffer overruns %llu, level %ld..%ld, pitch %ld..%ld, "
		 "locked at %.1f s, again %.1f s after the gap",
		 (unsigned long long)r.silent, (unsigned long long)r.dropped, (unsigned long long)r.xruns,
		 r.level_min, r.level_max, r.pitch_min, r.pitch_max, r.lock_s, r.relock_s);
	int ok = r.silent == 0 && r.dropped == 0 && r.xruns == 0 && r.lock_s >= 0 && r.pitch_max <= PITCH_MAX &&
		 r.level_max < (long)BUFFER && (!need_relock || (r.relock_s >= 0 && r.relock_s <= RELOCK_S));
	check(name, ok, d);
}

// A gap past the cushion: silent PDUs, but nothing dropped and no overrun.
static void limit(const char *name, unsigned target, unsigned max, unsigned gap_ms)
{
	struct result r = play(target, max, 80, gap_ms, GAP_AT_S, 1, 0);
	char d[160];
	snprintf(d, sizeof d, "silent PDUs %llu, dropped %llu, buffer overruns %llu", (unsigned long long)r.silent,
		 (unsigned long long)r.dropped, (unsigned long long)r.xruns);
	check(name, r.silent > 0 && r.dropped == 0 && r.xruns == 0, d);
}

int main(int argc, char **argv)
{
	unsigned target = 144, max = 288;
	if (argc == 3) {
		target = (unsigned)strtoul(argv[1], NULL, 0);
		max = (unsigned)strtoul(argv[2], NULL, 0);
	} else if (argc != 1) {
		fprintf(stderr, "usage: test_cushion [TARGET MAX]\n");
		return 2;
	}
	printf("cushion: target %u frames (%.2f ms), drop past %u, capture buffer %u frames\n", target,
	       target / 48.0, max, BUFFER);

	// the guard against the buffer
	check("the guard fits the gadget's buffer", cushion_max(target, max, BUFFER, FPP) == max,
	      "the profile's drop level leaves 2 ms of the capture buffer free");
	check("a drop level past the buffer is lowered", cushion_max(408, 4u * 408u, BUFFER, FPP) == BUFFER - CUSHION_SPARE,
	      "4 x 408 = 1632 frames lowered to 576");
	check("no cushion when the target does not fit", cushion_max(600, 700, BUFFER, FPP) == 0,
	      "600 frames with 2 ms spare in 672");
	check("no buffer size: the drop level as given", cushion_max(48, 192, 0, FPP) == 192, "192");

	char name[96];
	scenario("a steady host 80 ppm fast", target, max, 80, 0, 0, 0, 0);
	scenario("a steady host 80 ppm slow", target, max, -80, 0, 0, 0, 0);
	snprintf(name, sizeof name, "a host gap of %u ms, 80 ppm fast", GAP_MS);
	scenario(name, target, max, 80, GAP_MS, 1, 0, 1);
	snprintf(name, sizeof name, "a host gap of %u ms, 80 ppm slow", GAP_MS);
	scenario(name, target, max, -80, GAP_MS, 1, 0, 1);
	snprintf(name, sizeof name, "two host gaps of %u ms, 20 s apart", GAP_MS);
	scenario(name, target, max, 80, GAP_MS, 2, 20, 1);
	snprintf(name, sizeof name, "a host gap of %u ms is past the cushion: silent PDUs", LIMIT_MS);
	limit(name, target, max, LIMIT_MS);

	printf("%s\n", failures == 0 ? "test_cushion: all passed" : "test_cushion: FAILED");
	return failures == 0 ? 0 : 1;
}
