// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// media_clock.c - see media_clock.h.

#include "media_clock.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#define NOMINAL_PERIOD_NS (1e9 / MEDIA_CLOCK_RATE)
#define CRF_EVENT_FRAMES 96             // Milan v1.2 7.3.2: one CRF timestamp every 96 frames
// The shortest run a timeline follows: 200 ms, long enough for its mean period
// to be good to a few ppm even from stamps with tens of nanoseconds of jitter
#define MIN_RUN_SAMPLES 9600u

// mr: the new run starts at a toggled mr, a media clock restart of the input's
// talker, which the board's timeline must not hold over (media_clock_follow)
static void ref_point(struct media_ref *r, bool new_run, bool mr, bool locked, int64_t ts, uint64_t samples)
{
	shmblk_begin(r);
	if (new_run) {
		r->run++;
		r->mr += mr;
		r->first_ts = ts;
		samples = 0;
	}
	r->locked = locked && !new_run;
	r->last_ts = ts;
	r->samples = samples;
	shmblk_end(r);
}

void media_ref_point(struct media_ref *r, bool new_run, bool locked, int64_t ts, uint64_t samples)
{
	ref_point(r, new_run, false, locked, ts, samples);
}

void media_ref_unlock(struct media_ref *r)
{
	shmblk_begin(r);
	r->locked = false;
	shmblk_end(r);
}

bool media_ref_read(const struct media_ref *r, struct media_ref *copy)
{
	return shmblk_snapshot(r, copy, sizeof *copy);
}

void media_track_end(struct media_track *t, struct media_ref *r)
{
	t->have = false;
	if (r != NULL) {
		media_ref_unlock(r);
	}
}

void media_track_pdu(struct media_track *t, struct media_ref *r, bool restart, uint8_t seq, int64_t ts,
		     unsigned frames)
{
	if (r == NULL) {
		return;
	}
	if (t->have && !restart) {
		// the PDUs from the last stamp: by sequence_num; across a sequence_num
		// gap (PDUs lost, or a sequence_num skipped: SEQ_NUM_MISMATCH), by the
		// stamps themselves, which carry the clock
		uint8_t dseq = (uint8_t)(seq - t->seq);
		double pdu_ns = (double)frames * NOMINAL_PERIOD_NS;
		long n = dseq != 1u ? lround((double)(ts - t->ts) / pdu_ns) : 1;
		double expect = (double)n * pdu_ns;
		double err = (double)(ts - t->ts) - expect;
		if (n >= 1 && n <= 255 && fabs(err) <= MEDIA_TRACK_TOL_NS + expect * 1e-3) {
			t->seq = seq;
			t->ts = ts;
			t->samples += (uint64_t)n * frames;
			t->steps++;
			media_ref_point(r, false, t->steps >= MEDIA_TRACK_LOCK_STEPS, ts, t->samples);
			return;
		}
	}
	// the first stamp, a restart, or a stamp off the run's line: a new run from it
	*t = (struct media_track){.have = true, .seq = seq, .ts = ts};
	ref_point(r, true, restart, false, ts, 0);
}

void media_clock_init(struct media_clock *mc)
{
	memset(mc, 0, sizeof *mc);
	mc->locked = 1;
	mc->period_ns = NOMINAL_PERIOD_NS;
}

// The readers run above the writer's priority (the talker, the listener and the
// playout at SCHED_FIFO, the main loop not), so a reader can find the writer
// stopped mid-update on its CPU. It then keeps its last view, a timeline at
// most one 100 ms update old, rather than wait on a thread below it or take a
// half-written one or INTERNAL's: the copy is made aside, and kept only whole.
void media_clock_read(const struct media_clock *mc, struct media_clock *view)
{
	struct media_clock copy;
	if (shmblk_snapshot(mc, &copy, sizeof copy)) {
		*view = copy;
	}
}

int64_t media_clock_time_of(const struct media_clock *v, int64_t f)
{
	if (!v->following) {
		return (int64_t)((__int128)(f - v->origin) * 1000000000 / MEDIA_CLOCK_RATE);
	}
	return v->anchor_ts + llround((double)(f - v->anchor_f) * v->period_ns);
}

int64_t media_clock_frame_at(const struct media_clock *v, int64_t t)
{
	if (!v->following) {
		return v->origin + (int64_t)(((__int128)t * MEDIA_CLOCK_RATE + 500000000) / 1000000000);
	}
	return v->anchor_f + llround((double)(t - v->anchor_ts) / v->period_ns);
}

static int64_t mod(int64_t a, int64_t m)
{
	int64_t r = a % m;
	return r < 0 ? r + m : r;
}

bool media_clock_crf_event(const struct media_clock *v, int64_t f)
{
	return mod(f - v->origin, CRF_EVENT_FRAMES) == 0;
}

int64_t media_clock_rate_ppb(const struct media_clock *v)
{
	return v->following ? llround((NOMINAL_PERIOD_NS / v->period_ns - 1.0) * 1e9) : 0;
}

// Back on gPTP's own grid: the frame LEAD ahead stays within three frames of
// its time, and the origin keeps its phase of six, so the talker's slots fall
// on the 125 us grid again
static void anchor_grid(struct media_clock *next, const struct media_clock *old, int64_t now)
{
	int64_t fa = media_clock_frame_at(old, now + MEDIA_CLOCK_LEAD_NS);
	int64_t ta = media_clock_time_of(old, fa);
	int64_t origin = fa - (int64_t)(((__int128)ta * MEDIA_CLOCK_RATE + 500000000) / 1000000000);
	int64_t moved = origin - old->origin;
	next->origin = old->origin + MEDIA_CLOCK_SLOT_FRAMES * llround((double)moved / MEDIA_CLOCK_SLOT_FRAMES);
	next->following = 0;
	next->period_ns = NOMINAL_PERIOD_NS;
}

// On an input's run: the frame LEAD ahead is the input's sample nearest its
// time, so the frame moves by half a frame at most
static void anchor_input(struct media_clock *next, const struct media_clock *old, const struct media_ref *v,
			 unsigned source, int64_t now)
{
	double period = (double)(v->last_ts - v->first_ts) / (double)v->samples;
	int64_t fa = media_clock_frame_at(old, now + MEDIA_CLOCK_LEAD_NS);
	int64_t ta = media_clock_time_of(old, fa);
	int64_t p = (int64_t)v->samples + llround((double)(ta - v->last_ts) / period);
	next->anchor_f = fa;
	next->anchor_p = p;
	next->anchor_ts = v->last_ts + llround((double)(p - (int64_t)v->samples) * period);
	next->period_ns = period;
	next->run = v->run;
	next->ref_mr = v->mr;
	next->ref_source = (uint16_t)source;
	next->following = 1;
}

// The same run: its latest point, at its mean period
static void track(struct media_clock *next, const struct media_ref *v)
{
	next->anchor_f += (int64_t)v->samples - next->anchor_p;
	next->anchor_p = (int64_t)v->samples;
	next->anchor_ts = v->last_ts;
	next->period_ns = (double)(v->last_ts - v->first_ts) / (double)v->samples;
}

// A new run of the AAF clock source, back within its holdover: whether it lies
// on the held timeline (media_clock.h), next anchored on it by anchor_input.
// The held timeline put frame anchor_f at time_of(old, anchor_f); the new run's
// sample nearest it is next->anchor_ts. If they are within MEDIA_TRACK_TOL_NS,
// at a period within 1 000 ppm of the held one, the input's talker kept its
// media clock across the gap and the re-anchoring moves the timeline less than
// a tracking step does: no restart to signal.
static bool resumes(const struct media_clock *old, const struct media_clock *next, const struct media_ref *v,
		    int64_t now)
{
	if (next->source < MEDIA_CLOCK_AAF0 || !old->following || !old->lost || old->ref_source != next->source ||
	    v->mr != old->ref_mr || now - old->lost_at >= MEDIA_CLOCK_LOSS_NS + MEDIA_CLOCK_HOLDOVER_NS) {
		return false;
	}
	double phase = (double)(next->anchor_ts - media_clock_time_of(old, next->anchor_f));
	return fabs(phase) <= MEDIA_TRACK_TOL_NS && fabs(next->period_ns / old->period_ns - 1.0) <= 1e-3;
}

static void publish(struct media_clock *mc, const struct media_clock *next)
{
	const size_t at = sizeof mc->hdr;
	if (memcmp((const char *)mc + at, (const char *)next + at, sizeof *mc - at) == 0) {
		return;
	}
	shmblk_begin(mc);
	memcpy((char *)mc + at, (const char *)next + at, sizeof *mc - at);
	shmblk_end(mc);
}

void media_clock_follow(struct media_clock *mc, unsigned source, const struct media_ref *ref, int64_t now)
{
	// the only writer: its own copy is current
	struct media_clock next = *mc;
	next.source = (uint16_t)source;
	struct media_ref v;
	bool usable = source != MEDIA_CLOCK_INTERNAL && ref != NULL && media_ref_read(ref, &v) && v.locked &&
		      v.run != 0u && v.samples >= MIN_RUN_SAMPLES && v.last_ts > v.first_ts;
	bool restart = false;
	if (source == MEDIA_CLOCK_INTERNAL) {
		restart = mc->following != 0;
		if (restart) {
			anchor_grid(&next, mc, now);
		}
		next.locked = 1;
	} else if (usable) {
		restart = !mc->following || mc->ref_source != source || v.run != mc->run;
		if (restart) {
			anchor_input(&next, mc, &v, source, now);
			restart = !resumes(mc, &next, &v, now);
		} else {
			track(&next, &v);
		}
		next.locked = 1;
		next.lost = 0;
	} else {
		// holding over at the last period, or still on the grid: not locked to the source set
		next.locked = 0;
		// a followed reference lost for longer than a new run takes to be followed: the
		// holdover is a restart, once (media_clock.h); an AAF clock source is held
		// over for MEDIA_CLOCK_HOLDOVER_NS first, for it to come back on the timeline
		int64_t hold = MEDIA_CLOCK_LOSS_NS + (source >= MEDIA_CLOCK_AAF0 ? MEDIA_CLOCK_HOLDOVER_NS : 0);
		if (mc->following && mc->locked) {
			next.lost = 1;
			next.lost_at = now;
		} else if (mc->following && mc->lost && now - mc->lost_at >= hold) {
			next.lost = 0;
			restart = true;
		}
	}
	if (restart) {
		next.epoch++;
		next.restarts++;
	}
	publish(mc, &next);
}
