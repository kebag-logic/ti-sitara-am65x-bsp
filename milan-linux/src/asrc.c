// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// asrc.c - see asrc.h.
//
// After input frame n is taken, the history holds frames n - TAPS + 1 .. n, and
// the converter puts out every output instant p = n - TAPS / 2 + t with t in
// [0, 1): the sum over the history of frame k's sample times the kernel at
// its distance from p. Each output instant is the last one plus the pitch, in
// input frames (the codec takes the media clock's frames pitch / 1e6 times as
// fast as its own). The kernel is precomputed at PHASES + 1 values of t, and
// interpolated linearly between the two around the instant's.

#include "asrc.h"

#include <errno.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define TAPS ASRC_TAPS
#define PHASES ASRC_PHASES
#define MAX_CH ASRC_MAX_CHANNELS
#define CUTOFF 0.95                     // of the input's Nyquist frequency: 22.8 kHz at 48 kHz
#define KAISER_BETA 10.0
#define IN_CHUNK 64u                    // input frames converted at once
// output frames IN_CHUNK input frames make at the lowest pitch (1/8 below nominal), with room
#define OUT_CHUNK (IN_CHUNK + IN_CHUNK / 4u + 2u)
#define PENDING_MAX OUT_CHUNK           // output frames the raw sink left over, kept for the next write

struct asrc {
	struct audio_sink snk;          // first: what the playout holds
	struct audio_sink *raw;
	double step;                    // input frames per output frame: pitch / 1e6
	double t;                       // the next output instant, after the history's centre
	double hist[2 * TAPS][MAX_CH];  // each frame twice, at h and h + TAPS: a window never wraps
	unsigned head;                  // where the next frame goes
	int32_t pending[PENDING_MAX * MAX_CH];
	unsigned n_pending;
	int32_t out[OUT_CHUNK * MAX_CH];
	double kernel[PHASES + 1][TAPS];
};

// The zeroth-order modified Bessel function of the first kind, for the window.
static double bessel_i0(double x)
{
	double sum = 1.0, term = 1.0;
	for (unsigned k = 1; k < 50 && term > 1e-12 * sum; ++k) {
		term *= (x / (2.0 * k)) * (x / (2.0 * k));
		sum += term;
	}
	return sum;
}

// Row j: the weight of history frame k for an output instant j / PHASES of a
// frame after the centre, scaled to a gain of exactly 1 at DC.
static void make_kernel(struct asrc *a)
{
	const double half = TAPS / 2.0;
	for (unsigned j = 0; j <= PHASES; ++j) {
		double t = (double)j / PHASES, sum = 0.0;
		for (unsigned k = 0; k < TAPS; ++k) {
			double d = (double)k + 1.0 - half - t;  // frame k's distance from the instant
			double x = M_PI * CUTOFF * d;
			double sinc = d == 0.0 ? 1.0 : sin(x) / x;
			double r = d / half;
			double w = r > -1.0 && r < 1.0 ? bessel_i0(KAISER_BETA * sqrt(1.0 - r * r)) / bessel_i0(KAISER_BETA) : 0.0;
			a->kernel[j][k] = sinc * w;
			sum += a->kernel[j][k];
		}
		for (unsigned k = 0; k < TAPS; ++k) {
			a->kernel[j][k] /= sum;
		}
	}
}

// Silence in the history, the next instant at the centre, nothing left over:
// a placement starts from here.
static void reset(struct asrc *a)
{
	memset(a->hist, 0, sizeof a->hist);
	a->head = 0;
	a->t = 0.0;
	a->n_pending = 0;
}

static int32_t saturate(double v)
{
	v = v >= 0.0 ? v + 0.5 : v - 0.5;
	return v >= 2147483647.0 ? INT32_MAX : v <= -2147483648.0 ? INT32_MIN : (int32_t)v;
}

// One output frame at instant t of the history ending at head.
static void interpolate(const struct asrc *a, double t, int32_t *out)
{
	const unsigned ch = a->snk.channels;
	double x = t * PHASES;
	unsigned j = (unsigned)x;
	if (j >= PHASES) {
		j = PHASES - 1u;
	}
	double frac = x - j;
	const double *k0 = a->kernel[j], *k1 = a->kernel[j + 1u];
	const double (*h)[MAX_CH] = &a->hist[a->head];   // oldest first
	double acc[MAX_CH] = {0};
	for (unsigned k = 0; k < TAPS; ++k) {
		double w = k0[k] + (k1[k] - k0[k]) * frac;
		for (unsigned c = 0; c < ch; ++c) {
			acc[c] += w * h[k][c];
		}
	}
	for (unsigned c = 0; c < ch; ++c) {
		out[c] = saturate(acc[c]);
	}
}

// What the raw sink did not take last time, first. False on an error, which
// *err then holds.
static bool flush(struct asrc *a, long *err)
{
	const unsigned ch = a->snk.channels;
	if (a->n_pending == 0) {
		return true;
	}
	long w = a->raw->write(a->raw, a->pending, a->n_pending);
	a->snk.underruns = a->raw->underruns;
	if (w < 0) {
		if (w == -EAGAIN) {
			return true;
		}
		*err = w;
		return false;
	}
	a->n_pending -= (unsigned)w;
	memmove(a->pending, a->pending + (size_t)w * ch, sizeof(int32_t) * a->n_pending * ch);
	return true;
}

static long asrc_write(struct audio_sink *snk, const int32_t *buf, unsigned frames)
{
	struct asrc *a = (struct asrc *)snk;
	const unsigned ch = snk->channels;
	long err = 0;
	if (!flush(a, &err)) {
		reset(a);
		return err;
	}
	for (unsigned done = 0; done < frames;) {
		unsigned n = frames - done < IN_CHUNK ? frames - done : IN_CHUNK, m = 0;
		for (unsigned i = 0; i < n; ++i) {
			const int32_t *in = &buf[(size_t)(done + i) * ch];
			for (unsigned c = 0; c < ch; ++c) {
				a->hist[a->head][c] = a->hist[a->head + TAPS][c] = in[c];
			}
			a->head = (a->head + 1u) % TAPS;
			while (a->t < 1.0 && m < OUT_CHUNK) {
				interpolate(a, a->t, &a->out[(size_t)m * ch]);
				m++;
				a->t += a->step;
			}
			a->t -= 1.0;
		}
		done += n;
		// the raw sink takes what it has room for; the rest waits for the next
		// write, and what does not fit there either is lost (a queue that full
		// is the playout's error to place again, not this sink's)
		long w = a->n_pending == 0 ? a->raw->write(a->raw, a->out, m) : 0;
		a->snk.underruns = a->raw->underruns;
		if (w < 0 && w != -EAGAIN) {
			reset(a);
			return w;
		}
		unsigned taken = w > 0 ? (unsigned)w : 0u;
		unsigned keep = m - taken;
		if (keep > PENDING_MAX - a->n_pending) {
			keep = PENDING_MAX - a->n_pending;
		}
		memcpy(&a->pending[(size_t)a->n_pending * ch], &a->out[(size_t)taken * ch], sizeof(int32_t) * keep * ch);
		a->n_pending += keep;
	}
	return (long)frames;
}

// Input frames written and not yet heard: those the history still holds past
// the next instant, and the raw sink's queue and what waits for it, in input
// frames.
static long asrc_delay(struct audio_sink *snk)
{
	struct asrc *a = (struct asrc *)snk;
	double held = TAPS / 2.0 - a->t;
	double queued = (double)(a->raw->delay(a->raw) + (long)a->n_pending) * a->step;
	return lround(held + queued);
}

static int asrc_start(struct audio_sink *snk)
{
	struct asrc *a = (struct asrc *)snk;
	return a->raw->start(a->raw);
}

static void asrc_stop(struct audio_sink *snk)
{
	struct asrc *a = (struct asrc *)snk;
	a->raw->stop(a->raw);
	a->snk.underruns = a->raw->underruns;
	reset(a);
}

static int asrc_set_pitch(struct audio_sink *snk, long pitch)
{
	struct asrc *a = (struct asrc *)snk;
	pitch = pitch < snk->pitch_min ? snk->pitch_min : pitch > snk->pitch_max ? snk->pitch_max : pitch;
	a->step = (double)pitch / 1e6;
	return 0;
}

static void asrc_close(struct audio_sink *snk)
{
	struct asrc *a = (struct asrc *)snk;
	a->raw->close(a->raw);
	free(a);
}

struct audio_sink *audio_asrc_open(struct audio_sink *raw, long range_ppm)
{
	if (raw == NULL) {
		return NULL;
	}
	struct asrc *a = NULL;
	// at most 1/8 off nominal: OUT_CHUNK holds what IN_CHUNK frames make
	if (raw->pitch_min != 1000000 || raw->pitch_max != 1000000 || raw->channels == 0 ||
	    raw->channels > MAX_CH || range_ppm < 0 || range_ppm > 125000 || (a = calloc(1, sizeof *a)) == NULL) {
		raw->close(raw);
		return NULL;
	}
	a->snk = (struct audio_sink){
		.delay = asrc_delay,
		.write = asrc_write,
		.start = asrc_start,
		.stop = asrc_stop,
		.set_pitch = asrc_set_pitch,
		.close = asrc_close,
		.channels = raw->channels,
		.pitch_min = 1000000 - range_ppm,
		.pitch_max = 1000000 + range_ppm,
	};
	a->raw = raw;
	a->step = 1.0;
	make_kernel(a);
	reset(a);
	return &a->snk;
}
