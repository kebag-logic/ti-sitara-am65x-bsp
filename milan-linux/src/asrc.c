// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// asrc.c - see asrc.h.
//
// The converter: after input frame n is taken, the history holds frames
// n - TAPS + 1 .. n, and it puts out every output instant p = n - TAPS / 2 + t
// with t in [0, 1): the sum over the history of frame k's sample times the
// kernel at its distance from p. Each output instant is the last one plus the
// step, in input frames. The kernel is precomputed at PHASES + 1 values of t,
// and interpolated linearly between the two around the instant's.
//
// The sink feeds it the media clock's frames and gives what comes out to the
// codec (step = pitch / 1e6); the source feeds it the codec's and keeps what
// comes out for the talker (step = 1e6 / pitch).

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
#define NOMINAL 1000000L

// ---- the converter ---------------------------------------------------------------

struct converter {
	unsigned channels;
	double step;                    // input frames per output frame
	double t;                       // the next output instant, after the history's centre
	double hist[2 * TAPS][MAX_CH];  // each frame twice, at h and h + TAPS: a window never wraps
	unsigned head;                  // where the next frame goes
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
static void make_kernel(struct converter *cv)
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
			cv->kernel[j][k] = sinc * w;
			sum += cv->kernel[j][k];
		}
		for (unsigned k = 0; k < TAPS; ++k) {
			cv->kernel[j][k] /= sum;
		}
	}
}

// Silence in the history, the next instant at the centre: a placement starts from here.
static void converter_reset(struct converter *cv)
{
	memset(cv->hist, 0, sizeof cv->hist);
	cv->head = 0;
	cv->t = 0.0;
}

static void converter_init(struct converter *cv, unsigned channels)
{
	cv->channels = channels;
	cv->step = 1.0;
	make_kernel(cv);
	converter_reset(cv);
}

static int32_t saturate(double v)
{
	v = v >= 0.0 ? v + 0.5 : v - 0.5;
	return v >= 2147483647.0 ? INT32_MAX : v <= -2147483648.0 ? INT32_MIN : (int32_t)v;
}

// One output frame at instant t of the history ending at head.
static void interpolate(const struct converter *cv, double t, int32_t *out)
{
	const unsigned ch = cv->channels;
	double x = t * PHASES;
	unsigned j = (unsigned)x;
	if (j >= PHASES) {
		j = PHASES - 1u;
	}
	double frac = x - j;
	const double *k0 = cv->kernel[j], *k1 = cv->kernel[j + 1u];
	const double (*h)[MAX_CH] = &cv->hist[cv->head];   // oldest first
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

// Take one input frame; put out the frames due before the next one, at most
// `room` of them (those past it are lost). Returns the frames put out.
static unsigned converter_push(struct converter *cv, const int32_t *in, int32_t *out, unsigned room)
{
	const unsigned ch = cv->channels;
	for (unsigned c = 0; c < ch; ++c) {
		cv->hist[cv->head][c] = cv->hist[cv->head + TAPS][c] = in[c];
	}
	cv->head = (cv->head + 1u) % TAPS;
	unsigned m = 0;
	while (cv->t < 1.0 && m < room) {
		interpolate(cv, cv->t, &out[(size_t)m * ch]);
		m++;
		cv->t += cv->step;
	}
	cv->t -= 1.0;
	return m;
}

// Input frames taken and not yet put out: those past the next instant.
static double converter_held(const struct converter *cv)
{
	return TAPS / 2.0 - cv->t;
}

static long clamp(long v, long lo, long hi)
{
	return v < lo ? lo : v > hi ? hi : v;
}

// ---- the sink: media clock frames into a codec's playback ------------------------

struct asrc {
	struct audio_sink snk;          // first: what the playout holds
	struct audio_sink *raw;
	int32_t pending[PENDING_MAX * MAX_CH];
	unsigned n_pending;
	int32_t out[OUT_CHUNK * MAX_CH];
	struct converter cv;
};

static void reset(struct asrc *a)
{
	converter_reset(&a->cv);
	a->n_pending = 0;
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

// The raw sink takes what it has room for; the rest waits for the next write,
// and what does not fit there either is lost (a queue that full is the
// playout's error to place again, not this sink's). 0, or the raw sink's error.
static long give(struct asrc *a, unsigned m)
{
	const unsigned ch = a->snk.channels;
	long w = a->n_pending == 0 ? a->raw->write(a->raw, a->out, m) : 0;
	a->snk.underruns = a->raw->underruns;
	if (w < 0 && w != -EAGAIN) {
		return w;
	}
	unsigned taken = w > 0 ? (unsigned)w : 0u;
	unsigned keep = m - taken;
	if (keep > PENDING_MAX - a->n_pending) {
		keep = PENDING_MAX - a->n_pending;
	}
	memcpy(&a->pending[(size_t)a->n_pending * ch], &a->out[(size_t)taken * ch], sizeof(int32_t) * keep * ch);
	a->n_pending += keep;
	return 0;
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
			m += converter_push(&a->cv, &buf[(size_t)(done + i) * ch], &a->out[(size_t)m * ch], OUT_CHUNK - m);
		}
		done += n;
		err = give(a, m);
		if (err < 0) {
			reset(a);
			return err;
		}
	}
	return (long)frames;
}

// Input frames written and not yet heard: those the converter holds, and the
// raw sink's queue and what waits for it, in input frames.
static long asrc_delay(struct audio_sink *snk)
{
	struct asrc *a = (struct asrc *)snk;
	double queued = (double)(a->raw->delay(a->raw) + (long)a->n_pending) * a->cv.step;
	return lround(converter_held(&a->cv) + queued);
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
	a->cv.step = (double)clamp(pitch, snk->pitch_min, snk->pitch_max) / 1e6;
	return 0;
}

static void asrc_close(struct audio_sink *snk)
{
	struct asrc *a = (struct asrc *)snk;
	a->raw->close(a->raw);
	free(a);
}

// At most 1/8 off nominal: OUT_CHUNK holds what IN_CHUNK frames make.
static bool fits(long pitch_min, long pitch_max, unsigned channels, long range_ppm)
{
	return pitch_min == NOMINAL && pitch_max == NOMINAL && channels > 0 && channels <= MAX_CH && range_ppm >= 0 &&
	       range_ppm <= 125000;
}

struct audio_sink *audio_asrc_open(struct audio_sink *raw, long range_ppm)
{
	if (raw == NULL) {
		return NULL;
	}
	struct asrc *a = NULL;
	if (!fits(raw->pitch_min, raw->pitch_max, raw->channels, range_ppm) || (a = calloc(1, sizeof *a)) == NULL) {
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
		.pitch_min = NOMINAL - range_ppm,
		.pitch_max = NOMINAL + range_ppm,
	};
	a->raw = raw;
	converter_init(&a->cv, raw->channels);
	reset(a);
	return &a->snk;
}

// ---- the source: a codec's capture onto the media clock ---------------------------

#define FIFO_FRAMES ASRC_SRC_FIFO_FRAMES

struct asrc_src {
	struct audio_src src;           // first: what the talker holds
	struct audio_src *raw;
	unsigned long raw_overruns;     // the raw source's count at the last pull
	int32_t fifo[FIFO_FRAMES * MAX_CH];
	unsigned head, count;           // the oldest frame kept, and how many
	int32_t in[IN_CHUNK * MAX_CH];
	int32_t out[OUT_CHUNK * MAX_CH];
	struct converter cv;
};

static void fifo_put(struct asrc_src *s, const int32_t *frames, unsigned n)
{
	const unsigned ch = s->src.channels;
	for (unsigned i = 0; i < n && s->count < FIFO_FRAMES; ++i) {
		unsigned at = (s->head + s->count) % FIFO_FRAMES;
		memcpy(&s->fifo[(size_t)at * ch], &frames[(size_t)i * ch], sizeof(int32_t) * ch);
		s->count++;
	}
}

// Input frames that fit what the fifo has room for, at the lowest pitch.
static unsigned want_in(const struct asrc_src *s)
{
	unsigned room = FIFO_FRAMES - s->count;
	return room > OUT_CHUNK ? (room - OUT_CHUNK) * IN_CHUNK / OUT_CHUNK : 0;
}

// Everything the raw source holds, converted into the fifo while it has room.
// False after the raw source lost frames (an overrun it recovered from): the
// converter starts over, and the fifo keeps what came before.
static bool pull(struct asrc_src *s)
{
	long avail = s->raw->avail(s->raw);
	s->src.gone |= s->raw->gone;
	bool lost = avail < 0 || s->raw->overruns != s->raw_overruns;
	s->raw_overruns = s->raw->overruns;
	if (lost) {
		s->src.overruns++;
		converter_reset(&s->cv);
		return false;
	}
	unsigned left = (unsigned)avail < want_in(s) ? (unsigned)avail : want_in(s);
	while (left > 0) {
		unsigned n = left < IN_CHUNK ? left : IN_CHUNK, m = 0;
		long got = s->raw->read(s->raw, s->in, n);
		s->src.gone |= s->raw->gone;
		if (got <= 0) {
			break;
		}
		for (long i = 0; i < got; ++i) {
			m += converter_push(&s->cv, &s->in[(size_t)i * s->src.channels], &s->out[(size_t)m * s->src.channels],
					    OUT_CHUNK - m);
		}
		fifo_put(s, s->out, m);
		left -= (unsigned)got;
	}
	return true;
}

static long src_avail(struct audio_src *src)
{
	struct asrc_src *s = (struct asrc_src *)src;
	return pull(s) ? (long)s->count : -1;
}

static long src_read(struct audio_src *src, int32_t *buf, unsigned frames)
{
	struct asrc_src *s = (struct asrc_src *)src;
	const unsigned ch = src->channels;
	(void)pull(s);
	unsigned n = frames < s->count ? frames : s->count;
	for (unsigned i = 0; i < n; ++i) {
		memcpy(&buf[(size_t)i * ch], &s->fifo[(size_t)s->head * ch], sizeof(int32_t) * ch);
		s->head = (s->head + 1u) % FIFO_FRAMES;
	}
	s->count -= n;
	return (long)n;
}

long audio_asrc_src_skip(struct audio_src *src, unsigned most)
{
	struct asrc_src *s = (struct asrc_src *)src;
	s->head = s->count = 0;
	converter_reset(&s->cv);
	long avail = s->raw->avail(s->raw);
	unsigned left = avail <= 0 ? 0 : (unsigned long)avail < most ? (unsigned)avail : most;
	while (left > 0) {
		long got = s->raw->read(s->raw, s->in, left < IN_CHUNK ? left : IN_CHUNK);
		if (got <= 0) {
			break;
		}
		left -= (unsigned)got;
	}
	avail = s->raw->avail(s->raw);
	// a loss while skipping is no loss: what it lost was to go
	s->raw_overruns = s->raw->overruns;
	src->gone |= s->raw->gone;
	return src->gone ? -1 : avail < 0 ? 0 : avail;
}

static int src_set_pitch(struct audio_src *src, long pitch)
{
	struct asrc_src *s = (struct asrc_src *)src;
	s->cv.step = 1e6 / (double)clamp(pitch, src->pitch_min, src->pitch_max);
	return 0;
}

static void src_close(struct audio_src *src)
{
	struct asrc_src *s = (struct asrc_src *)src;
	s->raw->close(s->raw);
	free(s);
}

struct audio_src *audio_asrc_src_open(struct audio_src *raw, long range_ppm)
{
	if (raw == NULL) {
		return NULL;
	}
	struct asrc_src *s = NULL;
	if (!fits(raw->pitch_min, raw->pitch_max, raw->channels, range_ppm) || (s = calloc(1, sizeof *s)) == NULL) {
		raw->close(raw);
		return NULL;
	}
	s->src = (struct audio_src){
		.avail = src_avail,
		.read = src_read,
		.set_pitch = src_set_pitch,
		.close = src_close,
		.channels = raw->channels,
		.pitch_min = NOMINAL - range_ppm,
		.pitch_max = NOMINAL + range_ppm,
		.buffer_frames = FIFO_FRAMES,
	};
	s->raw = raw;
	s->raw_overruns = raw->overruns;
	converter_init(&s->cv, raw->channels);
	return &s->src;
}
