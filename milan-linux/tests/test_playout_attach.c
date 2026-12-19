// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_playout_attach.c - a playout started with no sink, as milan-mediad
// starts the jack's when the codec has not registered yet, and the sink handed
// over later (playout_attach). The writer runs on a virtual clock in this
// thread; at each of its ticks the test acts as the listener (routing six
// stereo frames at next + 84, as the jack's map does) and as the housekeeping
// loop (the attach): every interleaving is the same at each run. Required:
//
//   - while it has no sink the playout is not placed: running stays false
//     and every input write is refused (-1), so no input is inside the ring
//     when the writer clears it for the first placement;
//   - the sink handed over is taken up at the writer's next tick: one
//     placement, the sink started;
//   - every frame an input write reports written reaches the sink: none is
//     cleared by the placement after it was admitted.
//
// Built and run by make check. Exit 0 = pass, 1 = fail.
#define _GNU_SOURCE
#include <stdint.h>
#include <time.h>
static int fake_clock_gettime(clockid_t id, struct timespec *ts);
static int fake_clock_nanosleep(clockid_t id, int flags, const struct timespec *t, struct timespec *rem);
#define clock_gettime fake_clock_gettime
#define clock_nanosleep fake_clock_nanosleep
#include "../src/audio_sim.c"
#include "../src/playout.c"
#undef clock_gettime
#undef clock_nanosleep
#include <stdio.h>

#define ATTACH_TICK 400u                // 50 ms without a sink
#define END_TICK 4000u
#define MARK 0x5a000000

static int64_t instant;
static unsigned ticks;
static struct playout *current;
static struct audio_sink *sink;
static long (*real_write)(struct audio_sink *, const int32_t *, unsigned);
static int (*real_start)(struct audio_sink *);

static unsigned running_before, admitted_before; // ticks without a sink: running seen, writes not refused
static unsigned starts;
static long reported;                   // frames the marked writes reported written
static unsigned marks_written;          // marked writes made
static long played;                     // marked frames that reached the sink, both channels right

static int fake_clock_gettime(clockid_t id, struct timespec *ts)
{
	(void)id;
	ts->tv_sec = instant / 1000000000;
	ts->tv_nsec = instant % 1000000000;
	return 0;
}

// six stereo frames at next + 84, each sample marked with its write and frame
static long route_six(struct playout *p, unsigned write)
{
	static const struct playout_route routes[2] = {{.channel = 0, .out = 0}, {.channel = 1, .out = 1}};
	int32_t samples[6 * 2];
	for (unsigned k = 0; k < 6; ++k) {
		samples[2 * k] = MARK + (int32_t)(write * 64u + k * 2u);
		samples[2 * k + 1] = MARK + (int32_t)(write * 64u + k * 2u + 1u);
	}
	int64_t next = atomic_load(&p->next);
	return playout_write_routed(p, next + 84, routes, 2, 2, samples, 6);
}

static void marked(long w)
{
	marks_written++;
	reported += w > 0 ? w : 0;
}

// the writer's tick: the listener and the housekeeping loop act between two
static int fake_clock_nanosleep(clockid_t id, int flags, const struct timespec *t, struct timespec *rem)
{
	(void)id;
	(void)flags;
	(void)rem;
	int64_t next = ts_ns(t);
	instant = next > instant ? next : instant;
	struct playout *p = current;
	++ticks;
	if (ticks < ATTACH_TICK) {
		// no sink: the listener routes into the jack's ring each tick
		running_before += atomic_load(&p->running);
		long w = route_six(p, 0);
		admitted_before += w >= 0;
	} else if (ticks == ATTACH_TICK) {
		// a write the listener had admitted just before the codec is handed
		// over: whatever it reports written must reach the sink
		if (atomic_load(&p->running)) {
			marked(route_six(p, 1));
		}
		if (playout_attach(p, sink) != 0) {
			printf("FAIL playout_attach refused the first sink\n");
		}
	} else if (marks_written < 3 && atomic_load(&p->running)) {
		// the first write once placed with the sink, and one more
		marked(route_six(p, 2 + marks_written));
	}
	if (ticks == END_TICK) {
		atomic_store(&p->stop, true);
	}
	return 0;
}

static long write_frames(struct audio_sink *s, const int32_t *b, unsigned n)
{
	for (unsigned k = 0; k < n; ++k) {
		int32_t l = b[2 * k], r = b[2 * k + 1];
		if ((l & ~0xffff) == MARK && r == l + 1) {
			played++;
		}
	}
	return real_write(s, b, n);
}

static int start_sink(struct audio_sink *s)
{
	starts++;
	return real_start(s);
}

static int failures;

static void check(bool ok, const char *what, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	failures += !ok;
}

int main(void)
{
	char d[200];
	instant = 1000000000;
	static struct media_clock mclock;
	media_clock_init(&mclock);
	sink = audio_sim_sink_open(2, 48000, 0.0, NULL);
	real_write = sink->write;
	sink->write = write_frames;
	real_start = sink->start;
	sink->start = start_sink;
	static struct gptp_time clk = {.phc_fd = -1};
	// the jack's playout as milan-mediad starts it with no codec yet: stereo, a 4 ms queue
	static struct playout p = {.cfg = {.channels = 2, .queue_ns = 4000000, .post_ns = 4000000, .clk = &clk,
					   .mc = &mclock, .snk = NULL},
				   .ring_frames = 1024};
	p.ring = calloc(p.ring_frames * 2u, sizeof(int32_t));
	atomic_init(&p.attach, NULL);
	current = &p;
	atomic_store(&p.want, 1);
	playout_main(&p);
	struct milan_media_playout rep = p.live.p;

	snprintf(d, sizeof d, "running at %u of %u ticks, writes not refused at %u", running_before, ATTACH_TICK - 1,
		 admitted_before);
	check(running_before == 0 && admitted_before == 0, "no sink: not placed, every write refused", d);
	snprintf(d, sizeof d, "placements %llu, sink started %u times, locked %u", (unsigned long long)rep.placements,
		 starts, rep.locked);
	check(rep.placements == 1 && starts == 1, "the sink handed over: placed once, started", d);
	snprintf(d, sizeof d, "%u marked writes, %ld frames reported written, %ld reached the sink", marks_written,
		 reported, played);
	check(marks_written >= 2 && reported > 0 && played == reported,
	      "every frame reported written reaches the sink", d);
	free(p.ring);
	sink->close(sink);
	printf("test_playout_attach: %s\n", failures ? "FAIL" : "all passed");
	return failures ? 1 : 0;
}
