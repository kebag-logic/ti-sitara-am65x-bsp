// SPDX-License-Identifier: Apache-2.0
// The jack's playout on a virtual clock: a codec path whose delay counts 1.1 ms
// past the frames it holds keeps its first placement, and a 3 ms presentation
// step after lock is still a jump that places it again.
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

#define LATENCY_FRAMES (1100u * 48u / 1000u)    // the SK-AM62B-P1's codec path, as -j sim:PPM+1100 sets it
#define STEP_TICK 80000u                        // 10 s: the presentation steps 3 ms
#define END_TICK 160000u
#define STEP_FRAMES 144                         // 3 ms

static int64_t instant;
static unsigned ticks, starts;
static int (*real_start)(struct audio_sink *);
static struct playout *current;
static struct media_clock mclock;
static struct milan_media_playout before_step;
static unsigned long long measured_n;           // the playout's published measurements
static long long measured_ns;
static unsigned measured_skipped;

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
	if (++ticks == STEP_TICK) {
		before_step = current->live.p;
		// the media clock's frames are presented 3 ms earlier: what the
		// codec holds now plays 3 ms late
		shmblk_begin(&mclock);
		mclock.origin += STEP_FRAMES;
		shmblk_end(&mclock);
	}
	if (ticks == END_TICK)
		atomic_store(&current->stop, true);
	return 0;
}

// Each placement starts the sink: counted here, as a placement that jumps
// before the servo's first window is never in the playout's report
static int start_sink(struct audio_sink *s)
{
	starts++;
	return real_start(s);
}

// The jack's playout (milan-mediad's jcfg) into a simulated codec, its path
// `latency` frames past its buffer; measured or not at each placement
static struct milan_media_playout exercise(unsigned latency, bool measured)
{
	instant = 1000000000;
	ticks = starts = 0;
	memset(&before_step, 0, sizeof before_step);
	media_clock_init(&mclock);
	struct audio_sink *sink = audio_sim_sink_open(2, 48000, 80.0, NULL);
	audio_sim_sink_latency(sink, latency);
	real_start = sink->start;
	sink->start = start_sink;
	struct gptp_time clk = {.phc_fd = -1};
	struct playout p = {.cfg = {.channels = 2, .queue_ns = 4000000, .post_ns = 4000000, .measure_latency = measured,
				    .clk = &clk, .mc = &mclock, .snk = sink},
			    .ring_frames = 8192};
	p.ring = calloc(p.ring_frames * 2u, sizeof(int32_t));
	current = &p;
	atomic_store(&p.want, 1);
	playout_main(&p);
	struct milan_media_playout rep = p.live.p;
	measured_n = atomic_load(&p.latency_n);
	measured_ns = atomic_load(&p.latency_ns);
	measured_skipped = atomic_load(&p.latency_skipped);
	free(p.ring);
	sink->close(sink);
	printf("latency=%u measured=%d: before the step placements=%llu jumps=%llu locked=%u err=%d; "
	       "at the end placements=%llu jumps=%llu locked=%u err=%d underruns=%llu; sink started %u times; "
	       "%llu measurements, the last %lld ns, %u frames skipped\n",
	       latency, measured, (unsigned long long)before_step.placements, (unsigned long long)before_step.jumps,
	       before_step.locked, before_step.err_avg_ns, (unsigned long long)rep.placements,
	       (unsigned long long)rep.jumps, rep.locked, rep.err_avg_ns, (unsigned long long)rep.underruns, starts, measured_n,
	       measured_ns, measured_skipped);
	return rep;
}

static int check(bool ok, const char *what)
{
	printf("%s %s\n", ok ? "PASS" : "FAIL", what);
	return !ok;
}

int main(void)
{
	int bad = 0;
	struct milan_media_playout rep = exercise(LATENCY_FRAMES, true);
	bad |= check(before_step.placements == 1 && before_step.jumps == 0 && before_step.locked,
		     "the codec path's 1.1 ms is measured at placement: one placement, no jump, locked");
	bad |= check(before_step.err_avg_ns > -100000 && before_step.err_avg_ns < 100000,
		     "and the jack presents on time: its error within 100 us");
	bad |= check(rep.jumps == 1 && rep.placements == 2 && starts == 2,
		     "a 3 ms presentation step after lock is a jump, and the playout is placed again");
	bad |= check(rep.locked && rep.underruns == 0, "and locks again, with no underrun");
	bad |= check(measured_n == 2 && measured_ns > 1000000 && measured_ns < 1200000 && measured_skipped >= 48 &&
		     measured_skipped <= 57, "each placement's measurement is published: 1.1 ms, about 52 frames skipped");

	// the gadget's playout does not measure: the same 1.1 ms past its frames
	// is a presentation error past 1 ms, placed again every backoff
	rep = exercise(LATENCY_FRAMES, false);
	bad |= check(starts > 50 && measured_n == 0, "a playout that does not measure keeps the 1 ms reset at placement");
	return bad;
}
