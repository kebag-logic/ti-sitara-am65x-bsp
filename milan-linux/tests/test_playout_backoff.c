// SPDX-License-Identifier: Apache-2.0
// Real playout and simulated USB sink on a virtual clock: no scheduler lottery.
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

static int64_t instant;
static unsigned ticks, starts;
static unsigned minpitch,maxpitch;
static uint64_t pitches, samples;
static int scenario;
static long (*real_write)(struct audio_sink *, const int32_t *, unsigned);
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
	if (ticks > 50000 && current->live.p.pitch) { unsigned p=current->live.p.pitch; if(p<minpitch) minpitch=p; if(p>maxpitch) maxpitch=p; pitches+=p; samples++; }
	if (++ticks == 120000)
		atomic_store(&current->stop, true);
	if (scenario == 2 && ticks == 10000) instant += 25000000;
	return 0;
}
static long write_frames(struct audio_sink *s, const int32_t *b, unsigned n)
{
	if (scenario == 1 && !starts) instant += 3000000;
	starts = 1;
	return real_write(s,b,n);
}
static int exercise(void)
{
	instant = 1000000000;
	minpitch=2000000;maxpitch=0;pitches=samples=0;
	ticks = starts = 0;
	struct audio_sink *sink = audio_sim_sink_open(1,48000, scenario == 3 ? 200.0 : 80.0,NULL);
	real_write = sink->write;
	sink->write = write_frames;
	struct gptp_time clk = {.phc_fd = -1};
	struct playout p = {.cfg = {.channels = 1, .queue_ns = 20000000, .clk = &clk, .snk = sink},
			    .ring_frames = 8192};
	p.ring = calloc(p.ring_frames, sizeof(int32_t));
	current = &p;
	atomic_store(&p.want, 1);
	playout_main(&p);
	struct milan_media_playout rep = p.live.p;
	printf("sampling plant=%d: placements=%llu jumps=%llu frames=%llu\n", scenario, (unsigned long long)rep.placements,
	       (unsigned long long)rep.jumps, (unsigned long long)rep.frames);
	free(p.ring);
	printf("scenario=%d pitch=%u underruns=%llu err=%d starts=%u\n", scenario,rep.pitch,(unsigned long long)rep.underruns,rep.err_avg_ns,starts);
	printf("pitch min=%u max=%u avg=%llu\n",minpitch,maxpitch,(unsigned long long)(pitches/samples));
	sink->close(sink);
	// A phase re-placement is stopped deliberately; only real starvation
	// may count an underrun. A single pitch sample is not a rate verdict:
	// microframe quantization alone takes it outside the +/-50 ppm band.
	// The 25 ms stall starves the sink for 41 microframes when the writer
	// wakes on the sink's 125 us microframe grid (both from t = 1 s here),
	// 42 at any other phase: the last write before the stall left up to one
	// microframe less queued. The writer's grid is PLAYOUT_TICK_PHASE_NS
	// past whole ticks, and a gadget's microframes have no fixed phase to
	// it, so both are the same real starvation.
	unsigned mean = (unsigned)(pitches / samples);
	int bad = scenario == 1 ? rep.underruns != 0 :
	          scenario == 2 ? rep.underruns < 41 || rep.underruns > 42 : rep.underruns != 0;
	if (scenario == 0) bad |= minpitch >= 999870 || mean < 999870 || mean > 999970;
	if (scenario == 3) bad |= mean >= 999870;
	return bad;
}
int main(void)
{
	media_diagnostics = true;
	int bad = 0;
	for (scenario = 0; scenario < 4; scenario++) bad |= exercise();
	return bad;
}
