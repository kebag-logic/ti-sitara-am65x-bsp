// SPDX-License-Identifier: Apache-2.0
// Execute the real playout loop on a virtual clock. A scheduling gap inside
// the PCM delay read must not look like a clock jump; a real jump still must.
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

static int64_t instant, started, written;
static unsigned ticks, reads, starts;
static bool fault;
static struct playout *current;
static int fake_clock_gettime(clockid_t id, struct timespec *ts)
{
	(void)id;
	ts->tv_sec = instant / 1000000000;
	ts->tv_nsec = instant % 1000000000;
	return 0;
}
static int fake_clock_nanosleep(clockid_t id, int flags, const struct timespec *t, struct timespec *rem)
{
	(void)id;
	(void)flags;
	(void)rem;
	int64_t next = ts_ns(t);
	instant = next > instant ? next : instant;
	if (++ticks == 4000)
		atomic_store(&current->stop, true);
	return 0;
}
static long delay(struct audio_sink *s)
{
	(void)s;
	// A 3 ms preemption while reading a healthy 20 ms PCM queue.
	if (++reads % 503 == 0)
		instant += 3000000;
	return written - (instant - started) * 48000 / 1000000000 + (fault ? 240 : 0);
}
static long write_frames(struct audio_sink *s, const int32_t *b, unsigned n)
{
	(void)s;
	(void)b;
	written += n;
	return n;
}
static int start(struct audio_sink *s)
{
	(void)s;
	started = instant;
	starts++;
	return 0;
}
static void stop(struct audio_sink *s)
{
	(void)s;
	written = 0;
}
static int pitch(struct audio_sink *s, long p)
{
	(void)s;
	(void)p;
	return 0;
}
static int exercise(bool plant)
{
	instant = 1000000000;
	ticks = reads = starts = 0;
	written = 0;
	fault = plant;
	struct audio_sink sink = {.delay = delay,
				  .write = write_frames,
				  .start = start,
				  .stop = stop,
				  .set_pitch = pitch,
				  .pitch_min = 1000000,
				  .pitch_max = 1000000};
	struct gptp_time clk = {.phc_fd = -1};
	struct playout p = {.cfg = {.channels = 1, .queue_ns = 20000000, .clk = &clk, .snk = &sink},
			    .ring_frames = 8192};
	p.ring = calloc(p.ring_frames, sizeof(int32_t));
	current = &p;
	atomic_store(&p.want, 1);
	playout_main(&p);
	struct milan_media_playout rep = p.live.p;
	printf("sampling plant=%d: placements=%llu jumps=%llu frames=%llu\n", plant, (unsigned long long)rep.placements,
	       (unsigned long long)rep.jumps, (unsigned long long)rep.frames);
	free(p.ring);
	printf("starts=%u\n", starts);
	return plant ? starts < 2 : starts != 1 || rep.frames < 20000;
}
int main(void)
{
	int normal = exercise(false);
	int plant = exercise(true);
	return normal || plant;
}
