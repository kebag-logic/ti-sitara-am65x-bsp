// SPDX-License-Identifier: Apache-2.0
// The real playout loop on a virtual clock, fed by a listener that drains its
// ring on its own 125 us grid, as the AF_XDP one does (playout.h,
// playout_drained). Every PDU comes 60 us before its presentation time, three
// times the guard: on time. Each scenario puts the arrivals at another phase of
// the listener's grid, the playout's thread starting where the two loops' old
// free-running grids lost them, and one makes every 7th listener wake 80 us
// late. No frame of an on-time PDU may be lost: the writer must have taken
// none it refused, and the sink must play every frame's sample.
#define _GNU_SOURCE
#include <stdint.h>
#include <time.h>
static int fake_clock_gettime(clockid_t id, struct timespec *ts);
static int fake_clock_nanosleep(clockid_t id, int flags, const struct timespec *t, struct timespec *rem);
#define clock_gettime fake_clock_gettime
#define clock_nanosleep fake_clock_nanosleep
#include "../src/playout.c"
#undef clock_gettime
#undef clock_nanosleep
#include <stdio.h>

#define TICK 125000
#define MARGIN_NS 60000         // a PDU comes this long before its presentation time
#define PDU_FRAMES 6
#define PLAYOUT_TICKS 3000

static int64_t instant, started, played;
static struct playout *current;
static unsigned ticks;

// the listener: its next wake on its grid (phase 0), the next PDU to come
static int64_t grid, next_wake;
static unsigned late_every;
static int64_t pdu_frame;       // first frame of the next PDU
static long refused, written_pdus, wrong;
static int64_t expect;          // the next sample the sink should play, 0 before the first

static int fake_clock_gettime(clockid_t id, struct timespec *ts)
{
	(void)id;
	ts->tv_sec = instant / 1000000000;
	ts->tv_nsec = instant % 1000000000;
	return 0;
}

static int64_t time_of(int64_t f)
{
	return (int64_t)((__int128)f * 1000000000 / 48000);
}

// one listener wake at `at`: every PDU come by then is written, as listener.c
// writes a drain's PDUs, then playout_drained (the fix; absent before it)
static void drain(int64_t at)
{
	for (;;) {
		int64_t arrival = time_of(pdu_frame) - MARGIN_NS;
		if (arrival > at) {
			break;
		}
		int32_t s[PDU_FRAMES];
		for (unsigned i = 0; i < PDU_FRAMES; ++i) {
			s[i] = (int32_t)(pdu_frame + i);
		}
		long w = playout_write(current, pdu_frame, 0, 1, 1, s, PDU_FRAMES);
		if (w >= 0) {
			written_pdus++;
			refused += PDU_FRAMES - w;
		}
		pdu_frame += PDU_FRAMES;
	}
#ifdef PLAYOUT_HOLD_MAX_NS
	playout_drained(current, at);
#endif
}

// the playout sleeps to t: the listener's wakes up to t run first
static int fake_clock_nanosleep(clockid_t id, int flags, const struct timespec *t, struct timespec *rem)
{
	(void)id;
	(void)flags;
	(void)rem;
	int64_t to = ts_ns(t);
	while (next_wake <= to) {
		int64_t at = next_wake;
		if (late_every && (next_wake - grid) / TICK % late_every == 0) {
			at += 80000;    // held off its core
		}
		if (at > to) {
			break;          // still asleep when the playout wakes
		}
		instant = at > instant ? at : instant;
		drain(at);
		next_wake += TICK;
	}
	instant = to > instant ? to : instant;
	if (++ticks == PLAYOUT_TICKS) {
		atomic_store(&current->stop, true);
	}
	return 0;
}

static long delay(struct audio_sink *s)
{
	(void)s;
	return played - (instant - started) * 48000 / 1000000000;
}

static long write_frames(struct audio_sink *s, const int32_t *b, unsigned n)
{
	(void)s;
	for (unsigned i = 0; i < n; ++i) {
		if (expect == 0 && b[i] != 0) {
			expect = b[i];
		}
		if (expect != 0) {
			if (b[i] != (int32_t)expect) {
				wrong++;
			}
			expect++;
		}
	}
	played += n;
	return n;
}

static int start(struct audio_sink *s)
{
	(void)s;
	started = instant;
	played = 0;
	return 0;
}

static void stop(struct audio_sink *s)
{
	(void)s;
}

static int pitch(struct audio_sink *s, long p)
{
	(void)s;
	(void)p;
	return 0;
}

// arrivals at `phase_frames` frames past the listener's grid, the playout's
// thread started `start_ns` past it
static int scenario(unsigned phase_frames, int64_t start_ns, unsigned late)
{
	int64_t base = 1000000000000LL; // on the listener's grid and on a PDU boundary
	instant = base + start_ns;
	grid = base;
	next_wake = base + TICK;
	ticks = 0;
	late_every = late;
	pdu_frame = base / 1000000000 * 48000 + phase_frames + 2 * PDU_FRAMES;
	refused = written_pdus = wrong = 0;
	expect = 0;
	struct audio_sink sink = {.delay = delay,
				  .write = write_frames,
				  .start = start,
				  .stop = stop,
				  .set_pitch = pitch,
				  .pitch_min = 1000000,
				  .pitch_max = 1000000};
	struct gptp_time clk = {.phc_fd = -1};
	// the board's playout: 0.5 ms queued and 0.5 ms in flight, one frame's guard
	struct playout p = {.cfg = {.channels = 1,
				    .queue_ns = 500000,
				    .in_flight_ns = 500000,
				    .post_ns = 1000000,
				    .guard_frames = 1,
				    .clk = &clk,
				    .snk = &sink},
			    .ring_frames = 8192};
	p.ring = calloc(p.ring_frames, sizeof(int32_t));
	current = &p;
	atomic_store(&p.want, 1);
	playout_main(&p);
	struct milan_media_playout rep = p.live.p;
	free(p.ring);
	int bad = refused != 0 || wrong != 0 || written_pdus < 2000 || rep.placements != 1 || rep.jumps != 0;
	printf("[%s] arrivals %u frames past the listener's wake, playout started %lld us past it%s: "
	       "%ld PDUs written, %ld frames refused, %ld samples wrong at the sink, placements %llu jumps %llu\n",
	       bad ? "FAIL" : "PASS", phase_frames, (long long)start_ns / 1000, late ? ", every 7th wake 80 us late" : "",
	       written_pdus, refused, wrong, (unsigned long long)rep.placements, (unsigned long long)rep.jumps);
	return bad;
}

int main(void)
{
	int fails = 0;
	// the playout's old grid where it started: from just after the listener's
	// wake round to just before it
	const int64_t starts[] = {10000, 62500, 100000, 120000};
	for (unsigned s = 0; s < sizeof starts / sizeof starts[0]; ++s) {
		for (unsigned ph = 0; ph < PDU_FRAMES; ++ph) {
			fails += scenario(ph, starts[s], 0);
		}
	}
	for (unsigned ph = 0; ph < PDU_FRAMES; ++ph) {
		fails += scenario(ph, 100000, 7);
	}
	printf("%s: %d scenario(s) lost frames of on-time PDUs\n", fails ? "FAIL" : "PASS", fails);
	return fails != 0;
}
