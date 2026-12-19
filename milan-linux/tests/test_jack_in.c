// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_jack_in.c - the microphone tap (jack_in.h) on a fake codec, slot by
// slot as the talker reads it, in simulated time: deterministic, no thread.
//
// The codec captures a ramp on its left channel, 32 a frame (the right is
// another ramp), on a crystal PPM off the media clock. The talker takes 6
// frames a slot. Required:
//
//   - what the codec captured before the talker started goes at its restart,
//     not counted as an overrun;
//   - silence while it primes, then the ramp: every step between two frames
//     the talker takes is the codec's step times the crystal's rate, within
//     the converter's error (no frame skipped, none repeated);
//   - at +150 and -150 ppm the servo locks within 20 s, its pitch the crystal
//     against the media clock (1e6 - ppm, within 10), the level at its target;
//   - a lost stretch of the codec's frames (an xrun of its PCM) is counted and
//     the tap primes again; the ramp jumps there and the converter, started
//     over, rings for at most a few times its taps, then every step is right;
//   - a codec that stops is an underrun: silence, then primes again;
//   - a talker late on its slots (talker_tap late, as the talker sets it):
//     the frames the codec captured meanwhile are no excess, so a wake 1.5 ms
//     late for 2 s, 5 ms late, or 45 ms late for 1 s (more than the
//     converter's queue holds), then catching up at the pace of 1 Gb/s,
//     drops no frame and leaves the pitch where the crystal holds it; after
//     skipped slots (talker_tap skipped) their frames go at once, as the USB
//     channels' do, and the pitch stays;
//   - a tap made before its codec registered (jack_in_detached): silence, no
//     prime counted, while it has none; the capture handed over
//     (jack_in_attach) is taken up at the next slot, what the codec captured
//     before it goes, the tap primes and the ramp follows, every step right
//     once locked; a second capture is refused;
//   - the handover skips the codec's backlog in the caller's thread (the
//     housekeeping loop), not in a slot: the codec read to its position at
//     jack_in_attach, and no slot reads more than JACK_IN_SKIP_FRAMES of its
//     frames, as the outputs bound before the codec share each slot;
//   - a backlog that came after the handover, before the talker took it up
//     (that thread held off between the two), is skipped in silence at most
//     JACK_IN_SKIP_FRAMES a slot, none converted; then the tap primes and
//     the ramp follows, every step right once locked;
//   - a capture that loses its device (audio_src gone, as the ALSA port's
//     -ENODEV) is never published nor read again: lost while jack_in_attach
//     skips its backlog, it is refused (-ENODEV) and closed there; lost once
//     the talker took it up, or while that thread skips a held backlog, the
//     tap goes silent and detached, nothing is closed in the talker's thread,
//     jack_in_reclaim closes it once, a new capture is refused until then and
//     taken up after, and the ramp follows, every step right once locked.
//
// Built and run by make check. Exit 0 = pass, 1 = fail.

#include "jack_in.h"

#include "asrc.h"

#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FPP 6u
#define SLOTS_PER_S 8000u
#define STEP 32                         // the codec's left channel: 32 a frame
#define TARGET 96u                      // 2 ms queued for the talker
#define MAX (2u * TARGET)
#ifndef JACK_IN_SKIP_FRAMES
#define JACK_IN_SKIP_FRAMES 256u        // the bound this test holds the tap to
#endif

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	failures += !ok;
}

// ---- the fake codec: frames appear as simulated time passes -------------------------

struct codec {
	struct audio_src src;
	double ppm;
	double due;                     // frames captured, fractional
	uint64_t made, taken;           // whole frames captured, and read
	bool lose;                      // the next avail reports an xrun, and frames are lost
	bool stopped;
	long gone_in;                   // its device goes at the avail call this many from now; -1 never
};

static unsigned closes;                 // codec_close calls

static long codec_avail(struct audio_src *s)
{
	struct codec *c = (struct codec *)s;
	if (c->gone_in >= 0 && c->gone_in-- == 0) {
		s->gone = true;
	}
	if (s->gone) {
		return 0;               // as the ALSA port's avail on -ENODEV
	}
	if (c->lose) {
		c->lose = false;
		c->taken = c->made;     // what the buffer held is gone
		return -EPIPE;
	}
	return (long)(c->made - c->taken);
}

static long codec_read(struct audio_src *s, int32_t *buf, unsigned frames)
{
	struct codec *c = (struct codec *)s;
	if (s->gone) {
		return -ENODEV;
	}
	unsigned n = c->made - c->taken < frames ? (unsigned)(c->made - c->taken) : frames;
	for (unsigned k = 0; k < n; ++k, ++c->taken) {
		buf[2 * k] = (int32_t)(uint32_t)(c->taken * STEP);
		buf[2 * k + 1] = (int32_t)(uint32_t)(c->taken * STEP + 7);
	}
	return n;
}

static int codec_pitch(struct audio_src *s, long pitch)
{
	(void)s;
	(void)pitch;
	return 0;
}

static void codec_close(struct audio_src *s)
{
	(void)s;
	closes++;
}

static struct codec codec;

static struct audio_src *codec_open(double ppm)
{
	memset(&codec, 0, sizeof codec);
	codec.src = (struct audio_src){.avail = codec_avail, .read = codec_read, .set_pitch = codec_pitch, .close = codec_close,
		.channels = 2, .pitch_min = 1000000, .pitch_max = 1000000, .buffer_frames = 4096};
	codec.ppm = ppm;
	codec.gone_in = -1;
	return &codec.src;
}

// one slot of media time: the codec captures 6 x its crystal's rate
static void codec_slot(void)
{
	if (codec.stopped) {
		return;
	}
	codec.due += FPP * (1.0 + codec.ppm * 1e-6);
	while (codec.due >= 1.0) {
		codec.due -= 1.0;
		codec.made++;
	}
}

// ---- the talker's side ---------------------------------------------------------------

struct run {
	int64_t f;
	bool have;                      // a sample of the ramp was taken before
	int32_t last;
	uint64_t steps, bad;            // steps checked, and outside the bound
	double lo, hi;                  // the bound of a good step
	uint64_t silent;                // slots of silence
	uint64_t most;                  // the codec's frames read in one slot, at most
};

static void slots(struct jack_in *j, struct run *r, unsigned n)
{
	int32_t buf[FPP];
	for (unsigned s = 0; s < n; ++s, r->f += FPP) {
		codec_slot();
		uint64_t before = codec.taken;
		j->tap.read(&j->tap, r->f, buf, FPP);
		r->most = codec.taken - before > r->most ? codec.taken - before : r->most;
		bool silent = true;
		for (unsigned k = 0; k < FPP; ++k) {
			silent = silent && buf[k] == 0;
		}
		if (silent) {
			r->silent++;
			r->have = false;
			continue;
		}
		for (unsigned k = 0; k < FPP; ++k) {
			if (r->have) {
				double d = (double)(int32_t)((uint32_t)buf[k] - (uint32_t)r->last);
				r->steps++;
				r->bad += d < r->lo || d > r->hi;
			}
			r->last = buf[k];
			r->have = true;
		}
	}
}

// The talker's slots against the time it really runs them: slot k at k x 125 us plus its lateness. The codec
// captures on that time, and the talker tells the tap how late it is, as talker.c does.
struct late_run {
	struct run r;
	double t_ns;                    // the slot grid, ns
	long pitch_lo, pitch_hi;        // the pitch's range over the run
	uint64_t big;                   // steps past the bound
};

static void codec_at(double t_ns)
{
	double want = t_ns * 48e-6 * (1.0 + codec.ppm * 1e-6);
	while ((double)codec.made + 1.0 <= want) {
		codec.made++;
	}
}

static void late_slots(struct jack_in *j, struct late_run *L, unsigned n, double lag_ns, double gain_ns, bool skipped)
{
	int32_t buf[FPP];
	for (unsigned s = 0; s < n; ++s, L->r.f += FPP, L->t_ns += 125000.0) {
		codec_at(L->t_ns + lag_ns);
		j->tap.late = (long)(lag_ns * 48e-6);
		j->tap.skipped = skipped && s == 0;
		j->tap.read(&j->tap, L->r.f, buf, FPP);
		for (unsigned k = 0; k < FPP; ++k) {
			if (L->r.have) {
				double d = (double)(int32_t)((uint32_t)buf[k] - (uint32_t)L->r.last);
				L->r.steps++;
				L->big += d < L->r.lo || d > L->r.hi;
			}
			L->r.last = buf[k];
			L->r.have = buf[k] != 0;
		}
		struct jack_in_counts c;
		jack_in_report(j, &c);
		L->pitch_lo = c.pitch < L->pitch_lo ? c.pitch : L->pitch_lo;
		L->pitch_hi = c.pitch > L->pitch_hi ? c.pitch : L->pitch_hi;
		lag_ns = lag_ns > gain_ns ? lag_ns - gain_ns : 0.0;
	}
}

static void late_talker(double ppm)
{
	char d[240];
	struct jack_in *j = jack_in_open(codec_open(ppm), TARGET, MAX);
	if (j == NULL) {
		check("jack_in_open", 0, "NULL");
		return;
	}
	j->tap.restart(&j->tap);
	double step = STEP * (1.0 + ppm * 1e-6);
	struct late_run L = {.r = {.lo = step - 2.0, .hi = step + 2.0}};
	late_slots(j, &L, 20u * SLOTS_PER_S, 0, 0, false);
	struct jack_in_counts a, n;
	jack_in_report(j, &a);
	static const struct {
		const char *what;
		double lag_ns, hold_s;
	} cases[] = {
		{"1.5 ms late for 2 s, then the catch-up at 12.176 us a slot", 1500000, 2},
		{"5 ms late at once, then the catch-up", 5000000, 0},
		{"45 ms late for 1 s, past the converter's queue, then the catch-up", 45000000, 1},
	};
	for (unsigned c = 0; c < 3; ++c) {
		L.pitch_lo = L.pitch_hi = a.pitch;
		L.big = 0;
		jack_in_report(j, &a);
		late_slots(j, &L, (unsigned)(cases[c].hold_s * SLOTS_PER_S), cases[c].lag_ns, 0, false);
		late_slots(j, &L, 6u * SLOTS_PER_S, cases[c].lag_ns, 12176.0, false);
		late_slots(j, &L, 2u * SLOTS_PER_S, 0, 0, false);
		jack_in_report(j, &n);
		snprintf(d, sizeof d, "%+.0f ppm, %s: overruns +%llu, underruns +%llu, %llu wrong steps, pitch %ld..%ld (want "
			 "%.0f +- 20), locked %d", ppm, cases[c].what, (unsigned long long)(n.overruns - a.overruns),
			 (unsigned long long)(n.underruns - a.underruns), (unsigned long long)L.big, L.pitch_lo, L.pitch_hi,
			 1e6 - ppm, n.locked);
		check("a late talker: no frame dropped, the pitch the crystal's", n.overruns == a.overruns &&
		      n.underruns == a.underruns && L.big == 0 && fabs((double)L.pitch_lo - (1e6 - ppm)) <= 20.0 &&
		      fabs((double)L.pitch_hi - (1e6 - ppm)) <= 20.0 && n.locked, d);
	}
	// 16 slots skipped (2 ms): the talker's next slot is 2 ms of media time on, the codec's frames of them waiting
	jack_in_report(j, &a);
	L.pitch_lo = L.pitch_hi = a.pitch;
	L.big = 0;
	L.r.f += 16 * FPP;
	L.t_ns += 16 * 125000.0;
	late_slots(j, &L, 1, 0, 0, true);
	uint64_t at_skip = L.big;
	late_slots(j, &L, 4u * SLOTS_PER_S, 0, 0, false);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%+.0f ppm: %llu frames dropped (want %u +- 2), %llu jump at the skip, %llu wrong steps "
		 "after, pitch %ld..%ld (want %.0f +- 20)", ppm, (unsigned long long)(n.overruns - a.overruns), 16 * FPP,
		 (unsigned long long)at_skip, (unsigned long long)(L.big - at_skip), L.pitch_lo, L.pitch_hi, 1e6 - ppm);
	check("skipped slots: their frames go at once, the pitch stays",
	      llabs((long long)(n.overruns - a.overruns) - 16 * FPP) <= 2 && at_skip <= 1 && L.big == at_skip &&
	      fabs((double)L.pitch_lo - (1e6 - ppm)) <= 20.0 && fabs((double)L.pitch_hi - (1e6 - ppm)) <= 20.0, d);
	jack_in_close(j);
}

static void drift(double ppm)
{
	char d[200];
	struct jack_in *j = jack_in_open(codec_open(ppm), TARGET, MAX);
	if (j == NULL) {
		check("jack_in_open", 0, "NULL");
		return;
	}
	// 2 s captured before the talker's first slot: stale, all of it goes at the restart, none an overrun
	for (unsigned s = 0; s < 2u * SLOTS_PER_S; ++s) {
		codec_slot();
	}
	j->tap.restart(&j->tap);
	// the step the talker sees: the codec's, times its rate against the media clock
	double step = STEP * (1.0 + ppm * 1e-6);
	struct run r = {.lo = step - 2.0, .hi = step + 2.0};
	// 15 slots, 90 frames: under the target
	slots(j, &r, 15u);
	struct jack_in_counts n;
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%llu silent slots of 15, running %d", (unsigned long long)r.silent, n.running);
	check("primes first: silence until target frames wait", r.silent == 15 && !n.running, d);
	slots(j, &r, 5u);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "running %d after 20 slots, %llu silent", n.running, (unsigned long long)r.silent);
	check("then runs", n.running && r.silent < 20, d);

	slots(j, &r, 20u * SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%+.0f ppm: locked %d pitch %ld (want %.0f) level %ld (target %u)", ppm, n.locked, n.pitch,
		 1e6 - ppm, n.level, TARGET);
	check("drift followed: locked, pitch the crystal's, level at target",
	      n.locked && fabs((double)n.pitch - (1e6 - ppm)) <= 10.0 && labs(n.level - (long)TARGET) <= 6, d);

	// measured once locked: no frame skipped or repeated
	r.steps = r.bad = 0;
	uint64_t primes = n.primes;
	slots(j, &r, 10u * SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%+.0f ppm: %llu of %llu steps outside %.2f +/- 2, primes %llu -> %llu, overruns %llu",
		 ppm, (unsigned long long)r.bad, (unsigned long long)r.steps, step, (unsigned long long)primes,
		 (unsigned long long)n.primes, (unsigned long long)n.overruns);
	check("the ramp, every step right once locked", r.bad == 0 && r.steps > 0 && n.primes == primes && n.overruns == 0, d);

	// an xrun of the codec's PCM: its frames lost
	uint64_t lost = n.lost;
	codec.lose = true;
	r.steps = r.bad = 0;
	r.silent = 0;
	slots(j, &r, 100u);
	uint64_t ring = r.bad;
	r.steps = r.bad = 0;
	slots(j, &r, 2u * SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "lost %llu -> %llu, primes %llu -> %llu, %llu silent slots, %llu wrong steps at the jump, "
		 "then %llu of %llu", (unsigned long long)lost, (unsigned long long)n.lost, (unsigned long long)primes,
		 (unsigned long long)n.primes, (unsigned long long)r.silent, (unsigned long long)ring,
		 (unsigned long long)r.bad, (unsigned long long)r.steps);
	check("xrun: counted, primes again, the ramp resumes", n.lost == lost + 1 && n.primes == primes + 1 && r.silent > 0 &&
	      r.silent < 200 && ring <= 3u * ASRC_TAPS && r.bad == 0 && r.steps > 0 && n.running, d);

	// the codec stops
	uint64_t under = n.underruns;
	codec.stopped = true;
	r.silent = 0;
	slots(j, &r, 100u);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "underruns %llu -> %llu, %llu silent slots of 100, running %d", (unsigned long long)under,
		 (unsigned long long)n.underruns, (unsigned long long)r.silent, n.running);
	check("a codec that stops: an underrun, then silence", n.underruns == under + 1 && r.silent >= 80 && !n.running, d);
	codec.stopped = false;
	r.steps = r.bad = 0;
	slots(j, &r, SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "running %d, %llu bad steps of %llu", n.running, (unsigned long long)r.bad,
		 (unsigned long long)r.steps);
	check("and the ramp again once it captures", n.running && r.bad == 0 && r.steps > 0, d);
	jack_in_close(j);
}

// The codec registers after the talker started: the tap runs silent until its
// capture is handed over, then as one opened with it
static void late(double ppm)
{
	char d[200];
	struct jack_in *j = jack_in_detached(TARGET, MAX);
	if (j == NULL) {
		check("jack_in_detached", 0, "NULL");
		return;
	}
	j->tap.restart(&j->tap);
	struct run r = {0};
	slots(j, &r, 2u * SLOTS_PER_S);
	struct jack_in_counts n;
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%llu silent slots of %u, attached %d, primes %llu", (unsigned long long)r.silent,
		 2u * SLOTS_PER_S, jack_in_attached(j), (unsigned long long)n.primes);
	check("no codec yet: silence, nothing primed", r.silent == 2u * SLOTS_PER_S && !jack_in_attached(j) &&
	      n.primes == 0 && !n.running, d);

	// 1 s captured before the handover reaches the tap: stale, it goes
	struct audio_src *raw = codec_open(ppm);
	for (unsigned s = 0; s < SLOTS_PER_S; ++s) {
		codec_slot();
	}
	int rc = jack_in_attach(j, raw);
	uint64_t left = codec.made - codec.taken;
	snprintf(d, sizeof d, "%llu of the codec's %llu frames left after jack_in_attach", (unsigned long long)left,
		 (unsigned long long)codec.made);
	check("the backlog skipped by the attaching thread, not in a slot", rc == 0 && left == 0, d);
	static struct codec other;
	other.src = (struct audio_src){.avail = codec_avail, .read = codec_read, .set_pitch = codec_pitch, .close = codec_close,
		.channels = 2, .pitch_min = 1000000, .pitch_max = 1000000, .buffer_frames = 4096};
	other.gone_in = -1;
	int again = jack_in_attach(j, &other.src);
	snprintf(d, sizeof d, "attach %d, attached %d, a second attach %d", rc, jack_in_attached(j), again);
	check("the capture handed over once, a second refused", rc == 0 && jack_in_attached(j) && again == -1, d);

	double step = STEP * (1.0 + ppm * 1e-6);
	r = (struct run){.f = r.f, .lo = step - 2.0, .hi = step + 2.0};
	slots(j, &r, 15u);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%llu silent slots of 15, running %d, primes %llu, overruns %llu, codec taken %llu of %llu",
		 (unsigned long long)r.silent, n.running, (unsigned long long)n.primes, (unsigned long long)n.overruns,
		 (unsigned long long)codec.taken, (unsigned long long)codec.made);
	check("taken up at the next slot: the stale capture gone, primes", r.silent == 15 && !n.running && n.primes == 1 &&
	      n.overruns == 0, d);
	snprintf(d, sizeof d, "at most %llu of the codec's frames read in a slot (bound %u)", (unsigned long long)r.most,
		 JACK_IN_SKIP_FRAMES);
	check("the take-up slot bounded", r.most <= JACK_IN_SKIP_FRAMES, d);
	slots(j, &r, 20u * SLOTS_PER_S);
	r.steps = r.bad = 0;
	slots(j, &r, 5u * SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%+.0f ppm: locked %d pitch %ld, %llu of %llu steps outside %.2f +/- 2", ppm, n.locked, n.pitch,
		 (unsigned long long)r.bad, (unsigned long long)r.steps, step);
	check("then the ramp, locked on the crystal, every step right", n.locked && fabs((double)n.pitch - (1e6 - ppm)) <= 10.0 &&
	      r.bad == 0 && r.steps > 0 && n.running, d);
	jack_in_close(j);
}

// The codec's frames pile up between the handover and the talker's take-up
// (the attaching thread held off between them): they go a bounded share a
// slot, in silence, before the tap primes
static void held(double ppm)
{
	char d[200];
	struct jack_in *j = jack_in_detached(TARGET, MAX);
	struct run r = {0};
	slots(j, &r, 100u);
	struct audio_src *raw = codec_open(ppm);
	int rc = jack_in_attach(j, raw);
	for (unsigned s = 0; s < SLOTS_PER_S; ++s) {
		codec_slot();
	}
	double step = STEP * (1.0 + ppm * 1e-6);
	r = (struct run){.f = r.f, .lo = step - 2.0, .hi = step + 2.0};
	uint64_t backlog = codec.made - codec.taken;
	slots(j, &r, SLOTS_PER_S / 4u);
	struct jack_in_counts n;
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "attach %d, %llu frames waiting at the take-up; at most %llu read in a slot (bound %u), "
		 "%llu silent slots of %u, running %d, overruns %llu", rc, (unsigned long long)backlog,
		 (unsigned long long)r.most, JACK_IN_SKIP_FRAMES, (unsigned long long)r.silent, SLOTS_PER_S / 4u, n.running,
		 (unsigned long long)n.overruns);
	check("a backlog after the handover: skipped a bounded share a slot, then primes",
	      rc == 0 && backlog >= SLOTS_PER_S * FPP * 99u / 100u && r.most <= JACK_IN_SKIP_FRAMES &&
	      r.silent >= backlog / JACK_IN_SKIP_FRAMES && r.silent < SLOTS_PER_S / 4u && n.running && n.overruns == 0, d);
	slots(j, &r, 20u * SLOTS_PER_S);
	r.steps = r.bad = 0;
	slots(j, &r, 5u * SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%+.0f ppm: locked %d pitch %ld, %llu of %llu steps outside %.2f +/- 2", ppm, n.locked, n.pitch,
		 (unsigned long long)r.bad, (unsigned long long)r.steps, step);
	check("then the ramp, every step right once locked", n.locked && fabs((double)n.pitch - (1e6 - ppm)) <= 10.0 &&
	      r.bad == 0 && r.steps > 0 && n.running, d);
	jack_in_close(j);
}

// After a loss: silent and detached, the capture closed by none but the
// reclaim, once; true if so
static bool let_go(struct jack_in *j, struct run *r, const char *when, char *d, size_t len)
{
	struct jack_in_counts n;
	unsigned before = closes;
	r->silent = 0;
	slots(j, r, 100u);
	jack_in_report(j, &n);
	unsigned in_slots = closes - before;
	bool ok = r->silent == 100u && !jack_in_attached(j) && !n.running && in_slots == 0;
	int refused = jack_in_attach(j, codec_open(0));         // closed by the refusal
	bool first = jack_in_reclaim(j), again = jack_in_reclaim(j);
	snprintf(d, len, "%s: %llu silent slots of 100, attached %d, running %d, closed %u in the slots; an attach "
		 "before the reclaim %d; reclaim %d then %d, closed %u", when, (unsigned long long)r->silent,
		 jack_in_attached(j), n.running, in_slots, refused, first, again, closes - before);
	return ok && refused == -1 && first && !again && closes == before + 2u;
}

// Its device lost on either side of the handover
static void lost(double ppm)
{
	char d[300];
	struct jack_in *j = jack_in_detached(TARGET, MAX);
	struct run r = {0};
	j->tap.restart(&j->tap);
	slots(j, &r, 100u);

	// lost while jack_in_attach skips its backlog: never handed over
	struct audio_src *raw = codec_open(ppm);
	for (unsigned s = 0; s < SLOTS_PER_S; ++s) {
		codec_slot();
	}
	codec.gone_in = 0;
	unsigned before = closes;
	int rc = jack_in_attach(j, raw);
	r.silent = 0;
	slots(j, &r, 100u);
	struct jack_in_counts n;
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "attach %d (-ENODEV %d), closed %u, attached %d, %llu silent slots of 100, primes %llu", rc,
		 -ENODEV, closes - before, jack_in_attached(j), (unsigned long long)r.silent, (unsigned long long)n.primes);
	check("lost as it is handed over: refused, closed, never taken up", rc == -ENODEV && closes == before + 1u &&
	      !jack_in_attached(j) && r.silent == 100u && n.primes == 0 && !jack_in_reclaim(j), d);

	// lost once running
	double step = STEP * (1.0 + ppm * 1e-6);
	rc = jack_in_attach(j, codec_open(ppm));
	r = (struct run){.f = r.f, .lo = step - 2.0, .hi = step + 2.0};
	slots(j, &r, 2u * SLOTS_PER_S);
	jack_in_report(j, &n);
	bool ran = rc == 0 && n.running && r.steps > 0;
	codec.gone_in = 0;
	bool ok = let_go(j, &r, "lost running", d, sizeof d);
	check("lost once running: let go by the talker, closed by the reclaim, once", ran && ok, d);

	// lost while the talker skips a backlog held after the handover
	rc = jack_in_attach(j, codec_open(ppm));
	for (unsigned s = 0; s < SLOTS_PER_S; ++s) {
		codec_slot();
	}
	codec.gone_in = 4;
	ok = let_go(j, &r, "lost skipping", d, sizeof d);
	check("lost while a held backlog is skipped: the same", rc == 0 && ok, d);

	// and the next capture as the first
	rc = jack_in_attach(j, codec_open(ppm));
	r = (struct run){.f = r.f, .lo = step - 2.0, .hi = step + 2.0};
	slots(j, &r, 20u * SLOTS_PER_S);
	r.steps = r.bad = 0;
	slots(j, &r, 5u * SLOTS_PER_S);
	jack_in_report(j, &n);
	snprintf(d, sizeof d, "%+.0f ppm: attach %d, locked %d pitch %ld, %llu of %llu steps outside %.2f +/- 2", ppm, rc,
		 n.locked, n.pitch, (unsigned long long)r.bad, (unsigned long long)r.steps, step);
	check("then a new capture taken up, the ramp every step right once locked", rc == 0 && n.locked &&
	      fabs((double)n.pitch - (1e6 - ppm)) <= 10.0 && r.bad == 0 && r.steps > 0 && n.running, d);
	before = closes;
	jack_in_close(j);
	snprintf(d, sizeof d, "closed %u", closes - before);
	check("jack_in_close closes the capture it holds", closes == before + 1u, d);
}

int main(void)
{
	check("refused: a target under two slots", jack_in_open(codec_open(0), 11, 64) == NULL, "target 11");
	check("refused: max not above target", jack_in_open(codec_open(0), 96, 96) == NULL, "96, 96");
	drift(150.0);
	drift(-150.0);
	late_talker(150.0);
	late_talker(-150.0);
	late(150.0);
	late(-150.0);
	held(150.0);
	held(-150.0);
	lost(150.0);
	lost(-150.0);
	printf("test_jack_in: %s\n", failures ? "FAIL" : "all passed");
	return failures ? 1 : 0;
}
