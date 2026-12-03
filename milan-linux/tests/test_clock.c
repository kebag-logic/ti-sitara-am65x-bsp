// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_clock.c - the board's media clock timeline (media_clock), against a
// reference that runs 100 ppm slow (its 96-sample CRF events 2 000 200 ns
// apart):
//
//   - INTERNAL maps frames and gPTP time exactly as the playout always did
//     (f x 1e9 / 48 000), slots on the 125 us grid, CRF events on 2 ms;
//   - a run shorter than 200 ms is not followed; then the timeline follows the
//     reference: six frames 125 012.5 ns apart, each frame on the reference's
//     own sample, rate -100 ppm, one new epoch;
//   - the same run moving on keeps the epoch; a new run is a new one;
//   - the reference unlocked: the timeline holds over, unlocked, unmoved;
//   - every anchor keeps the frame LEAD ahead within half a frame (an input)
//     or three frames (INTERNAL) of its time, and INTERNAL again puts the
//     slots back on the 125 us grid;
//   - a reader that finds the writer mid-update keeps its last view, at once,
//     and takes the new timeline once the writer is done.

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "media_clock.h"

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

#define T0 1700000000000000000ll        // the reference's run starts here, gPTP ns
#define EVENT_SAMPLES 96
#define EVENT_NS 2000200                // 96 samples of a clock 100 ppm slow
#define SLOW_FRAME_NS (EVENT_NS / 96.0)

// The reference's point after `events` CRF events of its run
static void point(struct media_ref *r, unsigned events, bool locked)
{
	media_ref_point(r, events == 0u, locked, T0 + (int64_t)events * EVENT_NS, (uint64_t)events * EVENT_SAMPLES);
}

static void test_internal(void)
{
	struct media_clock mc, v;
	media_clock_init(&mc);
	media_clock_read(&mc, &v);
	int same = 1;
	for (int64_t t = T0; t < T0 + 3000000; t += 7919) {
		int64_t f_old = (int64_t)(((__int128)t * 48000 + 500000000) / 1000000000);
		int64_t t_old = (int64_t)((__int128)f_old * 1000000000 / 48000);
		same = same && media_clock_frame_at(&v, t) == f_old && media_clock_time_of(&v, f_old) == t_old;
	}
	check("INTERNAL: frame_at and time_of as the playout's f x 1e9 / 48 000", same, "");
	int64_t f = media_clock_frame_at(&v, T0);
	f -= f % 6;
	check("INTERNAL: six frames are one 125 us slot", media_clock_time_of(&v, f + 6) - media_clock_time_of(&v, f) == 125000,
	      "");
	int events = 1;
	for (int64_t g = f; g < f + 960; g += 6) {
		events = events && media_clock_crf_event(&v, g) == (media_clock_time_of(&v, g) % 2000000 == 0);
	}
	check("INTERNAL: CRF events where gPTP time is a multiple of 2 ms", events, "");
	check("INTERNAL: locked, rate 0, epoch 0", v.locked && media_clock_rate_ppb(&v) == 0 && v.epoch == 0, "");
}

static void test_follow(void)
{
	char d[160];
	struct media_clock mc, v;
	media_clock_init(&mc);
	struct media_ref ref = {0};

	// 50 ms locked: not yet a run to follow
	for (unsigned k = 0; k <= 25; ++k) {
		point(&ref, k, k >= 25);
	}
	int64_t now = T0 + 25 * (int64_t)EVENT_NS - 2000000;
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now);
	media_clock_read(&mc, &v);
	check("a 50 ms run is not followed yet: INTERNAL's grid, not locked, no new epoch",
	      !v.following && !v.locked && v.epoch == 0, "");

	struct media_clock before = v;
	for (unsigned k = 26; k <= 250; ++k) {
		point(&ref, k, true);
	}
	now = T0 + 250 * (int64_t)EVENT_NS - 2000000;
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now);
	media_clock_read(&mc, &v);
	int64_t fa = media_clock_frame_at(&before, now + MEDIA_CLOCK_LEAD_NS);
	int64_t moved = media_clock_time_of(&v, fa) - media_clock_time_of(&before, fa);
	snprintf(d, sizeof d, "epoch %u, frame moved %lld ns", v.epoch, (long long)moved);
	check("500 ms locked: followed, locked, one new epoch, the frame LEAD ahead moved half a frame at most",
	      v.following && v.locked && v.epoch == 1 && llabs(moved) <= 10417, d);

	int64_t f = fa - fa % 6;
	int64_t step = media_clock_time_of(&v, f + 600) - media_clock_time_of(&v, f);
	snprintf(d, sizeof d, "100 slots %lld ns", (long long)step);
	check("following: 100 slots of six frames take 12 501 250 ns (100 ppm slow)", llabs(step - 12501250) <= 1, d);
	// each frame lands on one of the reference's samples
	int64_t on = media_clock_time_of(&v, fa) - T0;
	double samples = (double)on / SLOW_FRAME_NS;
	snprintf(d, sizeof d, "%.6f samples after the run's first point", samples);
	check("following: a frame's time is one of the reference's samples", fabs(samples - llround(samples)) < 1e-3, d);
	snprintf(d, sizeof d, "%lld ppb", (long long)media_clock_rate_ppb(&v));
	check("following: rate -100 ppm", llabs(media_clock_rate_ppb(&v) + 99990) <= 20, d);

	for (unsigned k = 251; k <= 300; ++k) {
		point(&ref, k, true);
	}
	struct media_clock prev = v;
	now += 50 * (int64_t)EVENT_NS;
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now);
	media_clock_read(&mc, &v);
	int64_t g = media_clock_frame_at(&prev, now);
	moved = media_clock_time_of(&v, g) - media_clock_time_of(&prev, g);
	snprintf(d, sizeof d, "epoch %u, moved %lld ns", v.epoch, (long long)moved);
	check("the same run, 100 ms on: the same epoch, the frames where they were", v.epoch == 1 && llabs(moved) <= 1, d);

	// unlocked: holdover
	media_ref_unlock(&ref);
	prev = v;
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now + 100000000);
	media_clock_read(&mc, &v);
	check("the reference unlocked: holding over, not locked, the timeline unmoved, the same epoch",
	      !v.locked && v.following && v.epoch == 1 && v.anchor_ts == prev.anchor_ts && v.period_ns == prev.period_ns,
	      "");

	// lost for MEDIA_CLOCK_LOSS_NS: the holdover is a restart, once, the timeline still unmoved
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now + 100000000 + MEDIA_CLOCK_LOSS_NS - 1);
	media_clock_read(&mc, &v);
	check("lost a nanosecond less than MEDIA_CLOCK_LOSS_NS: the same epoch", v.epoch == 1, "");
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now + 100000000 + MEDIA_CLOCK_LOSS_NS);
	media_clock_read(&mc, &v);
	check("lost MEDIA_CLOCK_LOSS_NS: a new epoch, holding over, not locked, the timeline unmoved",
	      v.epoch == 2 && !v.locked && v.following && v.anchor_ts == prev.anchor_ts && v.period_ns == prev.period_ns,
	      "");
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now + 200000000 + 2 * MEDIA_CLOCK_LOSS_NS);
	media_clock_read(&mc, &v);
	check("still lost: no other epoch", v.epoch == 2, "");

	// a new run of it: a new epoch
	for (unsigned k = 0; k <= 250; ++k) {
		media_ref_point(&ref, k == 0, k >= 25, T0 + 1000000000 + (int64_t)k * EVENT_NS + 777, (uint64_t)k * 96u);
	}
	now = T0 + 1000000000 + 250 * (int64_t)EVENT_NS - 2000000;
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now);
	media_clock_read(&mc, &v);
	check("a new run: a new epoch, locked", v.epoch == 3 && v.locked, "");

	// an mr toggled on the reference: its run ends, and the next, 250 ms of points, is followed 300 ms after
	// the loss, within MEDIA_CLOCK_LOSS_NS: one restart
	media_ref_unlock(&ref);
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now + 100000000);
	int64_t r0 = now + 150000000;
	for (unsigned k = 0; k <= 125; ++k) {
		media_ref_point(&ref, k == 0, k >= 25, r0 + (int64_t)k * EVENT_NS + 333, (uint64_t)k * 96u);
	}
	now = r0 + 125 * (int64_t)EVENT_NS;
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now);
	media_clock_read(&mc, &v);
	snprintf(d, sizeof d, "epoch %u", v.epoch);
	check("a new run after a shorter loss (an mr toggled on the reference): one new epoch, locked",
	      v.epoch == 4 && v.locked, d);

	// back to INTERNAL
	prev = v;
	media_clock_follow(&mc, MEDIA_CLOCK_INTERNAL, NULL, now);
	media_clock_read(&mc, &v);
	fa = media_clock_frame_at(&prev, now + MEDIA_CLOCK_LEAD_NS);
	moved = media_clock_time_of(&v, fa) - media_clock_time_of(&prev, fa);
	int64_t s = fa - (fa - v.origin) % 6;
	snprintf(d, sizeof d, "epoch %u, moved %lld ns, slot at %lld", v.epoch, (long long)moved,
		 (long long)(media_clock_time_of(&v, s) % 125000));
	check("INTERNAL again: a new epoch, the frame LEAD ahead within three frames, slots on the 125 us grid",
	      !v.following && v.locked && v.epoch == 5 && llabs(moved) <= 62500 && media_clock_time_of(&v, s) % 125000 == 0,
	      d);

	// on INTERNAL's grid, an input set that is not usable yet: the grid holds, and the loss pending from
	// before is no restart (only a followed reference's loss is)
	media_ref_unlock(&ref);
	media_clock_follow(&mc, MEDIA_CLOCK_CRF, &ref, now + 2 * MEDIA_CLOCK_LOSS_NS);
	media_clock_read(&mc, &v);
	check("INTERNAL's grid, an input set that is not usable yet: no restart, not following, not locked",
	      v.epoch == 5 && !v.following && !v.locked, "");
}

// A reader that finds the writer mid-update keeps its last view, at once: not
// a half-written timeline, not INTERNAL's; once the writer is done, the next
// read takes the new one
static void test_reader_keeps_its_view(void)
{
	struct media_clock mc, view;
	media_clock_init(&mc);
	mc.following = 1;
	mc.period_ns = SLOW_FRAME_NS;
	mc.epoch = 1;
	media_clock_init(&view);
	media_clock_read(&mc, &view);
	shmblk_begin(&mc);
	mc.epoch = 2;
	mc.period_ns = 0.0;             // half written
	struct timespec t0, t1;
	clock_gettime(CLOCK_MONOTONIC, &t0);
	media_clock_read(&mc, &view);
	clock_gettime(CLOCK_MONOTONIC, &t1);
	long long took = ((long long)(t1.tv_sec - t0.tv_sec) * 1000000000 + (t1.tv_nsec - t0.tv_nsec)) / 1000;
	char d[80];
	snprintf(d, sizeof d, "epoch %u, returned in %lld us", view.epoch, took);
	check("a reader that finds the writer mid-update keeps its last view, at once, not INTERNAL's",
	      view.following == 1 && view.epoch == 1 && view.period_ns == SLOW_FRAME_NS && took < 1000, d);
	mc.period_ns = SLOW_FRAME_NS;
	shmblk_end(&mc);
	media_clock_read(&mc, &view);
	check("the writer done: the next read takes the new timeline", view.epoch == 2, "");
}

int main(void)
{
	test_internal();
	test_follow();
	test_reader_keeps_its_view();
	printf("test_clock: %s (%d failures)\n", failures == 0 ? "PASS" : "FAIL", failures);
	return failures == 0 ? 0 : 1;
}
