// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_asrc.c - the software-pitch sink (asrc.c) in front of a fake codec PCM:
// a sink of fixed pitch that keeps every frame it is given and reports the
// queue it is told to.
//
//   - rate: N frames in at pitch p make N / p frames out, within a frame, at
//     the nominal pitch and 1000 ppm either side; a pitch past the range is
//     taken at its end
//   - response: sines in at a pitch 100 ppm off come out at their frequency
//     times the pitch (in output frames), at the gain and with the residue
//     (images, aliases, interpolation error) asrc.h states
//   - linearity: two channels a constant apart stay exactly that apart (the
//     jack test, run-netns-jack.sh, grades its mapping by it)
//   - delay: what delay() reports is the fake's queue in input frames plus the
//     frames the converter holds
//   - a full codec queue: what it does not take now, it takes at the next
//     write, none lost; an underrun is returned, and the converter starts over
//     from silence

#include <assert.h>
#include <errno.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "asrc.h"

#define CH 2u
#define MAX_OUT (1u << 20)

// The fake codec PCM.
struct fake {
	struct audio_sink snk;
	int32_t *frames;                // everything it took, interleaved
	unsigned n;
	long queue;                     // what delay() reports
	long room;                      // frames the next writes may take, -1 for any
	long fail;                      // the next write's error, 0 for none
	bool closed;
};

static long fake_delay(struct audio_sink *s) { return ((struct fake *)s)->queue; }

static long fake_write(struct audio_sink *s, const int32_t *buf, unsigned frames)
{
	struct fake *f = (struct fake *)s;
	if (f->fail != 0) {
		long e = f->fail;
		f->fail = 0;
		s->underruns++;
		return e;
	}
	if (f->room >= 0 && frames > (unsigned long)f->room) {
		frames = (unsigned)f->room;
	}
	if (frames == 0) {
		return -EAGAIN;
	}
	assert(f->n + frames <= MAX_OUT);
	memcpy(&f->frames[(size_t)f->n * CH], buf, sizeof(int32_t) * frames * CH);
	f->n += frames;
	if (f->room >= 0) {
		f->room -= frames;
	}
	return (long)frames;
}

static int fake_start(struct audio_sink *s) { (void)s; return 0; }
static void fake_stop(struct audio_sink *s) { (void)s; }
static int fake_pitch(struct audio_sink *s, long p) { (void)s; (void)p; return 0; }
static void fake_close(struct audio_sink *s) { ((struct fake *)s)->closed = true; }

static struct fake fake;

static struct audio_sink *open_fake(void)
{
	static int32_t store[MAX_OUT * CH];
	fake = (struct fake){
		.snk = {.delay = fake_delay, .write = fake_write, .start = fake_start, .stop = fake_stop,
			.set_pitch = fake_pitch, .close = fake_close, .channels = CH,
			.pitch_min = 1000000, .pitch_max = 1000000},
		.frames = store, .room = -1,
	};
	return audio_asrc_open(&fake.snk, 1000);
}

// Feed `frames` input frames, value(n, c) for frame n, in the playout's 64-frame chunks.
static void feed(struct audio_sink *a, unsigned frames, double (*value)(unsigned n, unsigned c, double arg), double arg)
{
	static int32_t buf[64 * CH];
	for (unsigned n = 0; n < frames;) {
		unsigned k = frames - n < 64u ? frames - n : 64u;
		for (unsigned i = 0; i < k; ++i) {
			for (unsigned c = 0; c < CH; ++c) {
				buf[i * CH + c] = (int32_t)lround(value(n + i, c, arg));
			}
		}
		assert(a->write(a, buf, k) == (long)k);
		n += k;
	}
}

static double ramp(unsigned n, unsigned c, double arg) { (void)arg; return 32.0 * n + (c == 0 ? 2.0 : 5.0); }
static double sine(unsigned n, unsigned c, double f) { (void)c; return 1e9 * sin(2.0 * M_PI * f * n / 48000.0); }

static void test_rate(void)
{
	static const long pitches[] = {1000000, 999000, 1001000, 990000, 1010000};
	for (unsigned k = 0; k < sizeof pitches / sizeof pitches[0]; ++k) {
		struct audio_sink *a = open_fake();
		assert(a != NULL && a->pitch_min == 999000 && a->pitch_max == 1001000);
		a->set_pitch(a, pitches[k]);
		const unsigned in = 480000;
		feed(a, in, ramp, 0);
		long p = pitches[k] < a->pitch_min ? a->pitch_min : pitches[k] > a->pitch_max ? a->pitch_max : pitches[k];
		double want = in / (p / 1e6);
		printf("rate: pitch %ld (taken as %ld): %u in, %u out, %.2f expected\n", pitches[k], p, in, fake.n, want);
		assert(fabs(fake.n - want) <= 1.0);
		a->close(a);
		assert(fake.closed);
	}
}

// The gain and residue of a sine of f Hz in, at pitch 1000100: a least-squares
// fit of a sine of f x 1.0001 (output frame m is input instant m x pitch) to
// the output's settled part.
static void response(double f, double *gain_db, double *residue_db)
{
	struct audio_sink *a = open_fake();
	a->set_pitch(a, 1000100);
	feed(a, 96000, sine, f);
	double w = 2.0 * M_PI * f * 1.0001 / 48000.0;
	double ss = 0, cc = 0, sc = 0, ys = 0, yc = 0, yy = 0;
	const unsigned from = 4800;
	for (unsigned n = from; n < fake.n; ++n) {
		double s = sin(w * n), c = cos(w * n), y = fake.frames[n * CH];
		ss += s * s; cc += c * c; sc += s * c; ys += y * s; yc += y * c; yy += y * y;
	}
	double det = ss * cc - sc * sc, A = (ys * cc - yc * sc) / det, B = (yc * ss - ys * sc) / det;
	double fit = A * ys + B * yc;   // the fitted sine's energy
	*gain_db = 20.0 * log10(sqrt(A * A + B * B) / 1e9);
	*residue_db = 10.0 * log10((yy - fit) / fit);
	a->close(a);
}

static void test_response(void)
{
	static const double freqs[] = {100, 1000, 10000, 16000, 18000, 20000};
	for (unsigned k = 0; k < sizeof freqs / sizeof freqs[0]; ++k) {
		double g, r;
		response(freqs[k], &g, &r);
		printf("response: %6.0f Hz at pitch 1000100: gain %+.3f dB, residue %.1f dB\n", freqs[k], g, r);
		assert(fabs(g) < (freqs[k] <= 18000 ? 0.01 : 0.3));
		assert(r < -95.0);
	}
}

static void test_linear(void)
{
	struct audio_sink *a = open_fake();
	a->set_pitch(a, 1000600);
	feed(a, 48000, ramp, 0);
	for (unsigned n = ASRC_TAPS; n < fake.n; ++n) {
		assert(fake.frames[n * CH + 1] - fake.frames[n * CH] == 3);
	}
	printf("linearity: %u frames, the two channels exactly 3 apart in every one\n", fake.n - ASRC_TAPS);
	a->close(a);
}

static void test_delay(void)
{
	struct audio_sink *a = open_fake();
	a->set_pitch(a, 1000000);
	fake.queue = 192;
	feed(a, 100, ramp, 0);
	long d = a->delay(a);
	// at pitch 1 the next instant stays at the centre: half the taps held, and the queue
	printf("delay: queue 192, %ld reported (%u held)\n", d, ASRC_TAPS / 2u);
	assert(d == 192 + (long)ASRC_TAPS / 2);
	a->set_pitch(a, 1001000);
	long d2 = a->delay(a);
	assert(labs(d2 - lround(192 * 1.001 + ASRC_TAPS / 2.0)) <= 1);
	a->close(a);
}

static void test_full_and_underrun(void)
{
	struct audio_sink *a = open_fake();
	fake.room = 10;
	feed(a, 64, ramp, 0);
	assert(fake.n == 10);
	fake.room = -1;
	feed(a, 64, ramp, 0);
	assert(fake.n == 128);          // the 54 left over, then the next 64
	printf("full queue: 10 of 64 taken, the other 54 at the next write, none lost\n");
	fake.fail = -EPIPE;
	int32_t buf[64 * CH] = {0};
	assert(a->write(a, buf, 64) == -EPIPE && a->underruns == 1);
	unsigned before = fake.n;
	for (unsigned i = 0; i < 64; ++i) {
		buf[i * CH] = buf[i * CH + 1] = 1000000;
	}
	assert(a->write(a, buf, 64) == 64);
	// started over from silence: the history fills from zero, so the first
	// frame out is far below the step that came in
	assert(fake.frames[before * CH] < 1000);
	printf("underrun: returned, counted, and the converter starts over from silence\n");
	a->close(a);
}

static void test_refusals(void)
{
	struct fake pitched = fake;
	pitched.snk.pitch_max = 1000500;
	pitched.closed = false;
	assert(audio_asrc_open(&pitched.snk, 1000) == NULL && pitched.closed);
	assert(audio_asrc_open(NULL, 1000) == NULL);
	printf("refused: a sink that takes a pitch of its own\n");
}

int main(void)
{
	setvbuf(stdout, NULL, _IONBF, 0);
	test_rate();
	test_response();
	test_linear();
	test_delay();
	test_full_and_underrun();
	test_refusals();
	printf("test_asrc: all passed\n");
	return 0;
}
