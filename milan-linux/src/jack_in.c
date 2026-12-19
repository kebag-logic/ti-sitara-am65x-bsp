// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// jack_in.c - see jack_in.h.

#include "jack_in.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

#include "asrc.h"

#define SERVO_SLOTS 400u                // a servo update every 50 ms, as the talker's
#define SLOT_S 125e-6
#define MAX_FRAMES 64u
#define NOMINAL 1000000L

static void publish(struct jack_in *j)
{
	shmblk_begin(&j->live);
	j->live.n = j->n;
	shmblk_end(&j->live);
}

static void drop(struct jack_in *j, long frames)
{
	int32_t scratch[MAX_FRAMES * ASRC_MAX_CHANNELS];
	while (frames > 0) {
		long n = frames < (long)MAX_FRAMES ? frames : (long)MAX_FRAMES;
		if (j->src->read(j->src, scratch, (unsigned)n) <= 0) {
			return;
		}
		frames -= n;
	}
}

// Prime again from what waits: the servo keeps what it learnt of the crystal.
static void start_over(struct jack_in *j)
{
	j->n.running = false;
	j->n.locked = false;
	j->n.primes++;
	j->level_sum = 0;
	j->level_n = 0;
	publish(j);
}

// The microphone's frames: channel 0 of the codec's.
static void take(struct jack_in *j, int32_t *buf, unsigned frames)
{
	int32_t in[MAX_FRAMES * ASRC_MAX_CHANNELS];
	const unsigned ch = j->src->channels;
	long got = j->src->read(j->src, in, frames);
	for (long k = 0; k < got; ++k) {
		buf[k] = in[(size_t)k * ch];
	}
	j->n.frames += (uint64_t)(got > 0 ? got : 0);
}

static void steer(struct jack_in *j, long level)
{
	j->level_sum += (double)level;
	if (++j->level_n < SERVO_SLOTS) {
		return;
	}
	double avg = j->level_sum / j->level_n;
	double out = servo_step(&j->servo, avg, j->level_n * SLOT_S);
	j->n.pitch = NOMINAL + (long)(out >= 0 ? out + 0.5 : out - 0.5);
	j->src->set_pitch(j->src, j->n.pitch);
	j->n.level = (long)avg;
	j->n.locked = j->servo.locked;
	j->level_sum = 0;
	j->level_n = 0;
	publish(j);
}

// The capture lost its device (audio_src gone): the talker thread lets it go,
// handing it back to the housekeeping thread, which closes it
// (jack_in_reclaim) and opens the codec again. Released first, then the
// handover cleared: whoever sees no capture handed over sees it released.
// Silence until a capture is handed over again.
static void let_go(struct jack_in *j)
{
	struct audio_src *src = j->src;
	j->src = NULL;
	j->skipping = false;
	start_over(j);
	atomic_store_explicit(&j->released, src, memory_order_release);
	atomic_store_explicit(&j->attach, NULL, memory_order_release);
}

static void jack_restart(struct talker_tap *t);

// The slot's frames. Silence, and the capture let go, if it lost its device
// while they were read: false then.
static bool take_or_let_go(struct jack_in *j, int32_t *buf, unsigned frames)
{
	take(j, buf, frames);
	if (!j->src->gone) {
		return true;
	}
	memset(buf, 0, sizeof(int32_t) * frames);
	let_go(j);
	return false;
}

static void jack_read(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames)
{
	(void)f;
	struct jack_in *j = (struct jack_in *)t;
	memset(buf, 0, sizeof(int32_t) * frames);
	if (j->src == NULL) {
		// No codec yet: silence. A capture handed over (jack_in_attach,
		// which skipped what it held then) is taken up here, at the start
		// of a slot; what the codec captured since is skipped below
		j->src = atomic_load_explicit(&j->attach, memory_order_acquire);
		if (j->src == NULL) {
			return;
		}
		j->skipping = true;
		start_over(j);
	}
	if (j->skipping) {
		// silence while a backlog goes: at most JACK_IN_SKIP_FRAMES of the
		// codec's frames a slot, dropped unconverted, so that the other
		// outputs' slots keep their time; then it primes as after a restart
		j->skipping = audio_asrc_src_skip(j->src, JACK_IN_SKIP_FRAMES) > (long)frames;
		if (j->src->gone) {
			let_go(j);
		}
		return;
	}
	long level = j->src->avail(j->src);
	if (j->src->gone) {
		let_go(j);
		return;
	}
	if (level < 0) {
		j->n.lost++;
		start_over(j);
		return;
	}
	// The frames the codec captured after the slot was due, because the talker
	// was late, up to this read, are not an excess: judge, and steer, the level
	// the slot was due to see. The frames of the slots skipped go with them, so what is sent next
	// is what the codec captures now (as the talker does for the USB channels)
	long late = t->late > 0 ? t->late : 0;
	long seen = level > late ? level - late : 0;
	if (!j->n.running && seen < (long)j->target) {
		return;
	}
	if (!j->n.running) {
		j->n.running = true;
		publish(j);
	}
	// Later than the tap holds (max), the converter's queue may be full and the
	// rest still in the codec's buffer: its level says nothing. The slot's
	// frames are taken, nothing dropped or steered; once the talker is back
	// within max, what is still in excess goes as above
	if (late > (long)j->max) {
		if (level < (long)frames) {
			j->n.underruns++;
			start_over(j);
			return;
		}
		(void)take_or_let_go(j, buf, frames);
		return;
	}
	if (seen > (long)j->max || (t->skipped && seen > (long)j->target)) {
		long excess = seen - (long)j->target;
		drop(j, excess);
		j->n.overruns += (uint64_t)excess;
		level -= excess;
		seen = j->target;
	}
	if (level < (long)frames) {
		j->n.underruns++;
		start_over(j);
		return;
	}
	if (take_or_let_go(j, buf, frames)) {
		steer(j, seen);
	}
}

// The talker starts its slots (before the first, no output sends yet): what
// the codec captured while it did not run goes, all of it, unconverted, and
// none of it counts as an overrun.
#define SKIP_ROUNDS 64u                 // of 4096 frames: seconds of backlog

// Skip src's backlog to the codec's current position, from a thread that sends
// no slot: the talker's restart, or jack_in_attach before the handover
static void skip_all(struct audio_src *src)
{
	for (unsigned k = 0; k < SKIP_ROUNDS && audio_asrc_src_skip(src, 4096u) > 0; ++k) {
	}
}

static void jack_restart(struct talker_tap *t)
{
	struct jack_in *j = (struct jack_in *)t;
	if (j->src == NULL) {
		return;
	}
	skip_all(j->src);
	j->skipping = false;
	if (j->src->gone) {
		let_go(j);
		return;
	}
	start_over(j);
}

struct jack_in *jack_in_detached(unsigned target, unsigned max)
{
	struct jack_in *j = NULL;
	if (target < 2u * 6u || max <= target || (j = calloc(1, sizeof *j)) == NULL) {
		return NULL;
	}
	j->tap = (struct talker_tap){.channels = 1, .read = jack_read, .restart = jack_restart};
	atomic_init(&j->attach, NULL);
	atomic_init(&j->released, NULL);
	j->target = target;
	j->max = max;
	j->n.pitch = NOMINAL;
	servo_init(&j->servo, target, -(double)JACK_IN_RANGE_PPM, (double)JACK_IN_RANGE_PPM);
	publish(j);
	return j;
}

// raw behind the converter, if `max` frames fit it; NULL with raw closed
static struct audio_src *converter(struct audio_src *raw, unsigned max)
{
	struct audio_src *src = audio_asrc_src_open(raw, JACK_IN_RANGE_PPM);
	if (src != NULL && max > src->buffer_frames) {
		src->close(src);
		src = NULL;
	}
	return src;
}

int jack_in_attach(struct jack_in *j, struct audio_src *raw)
{
	if (atomic_load_explicit(&j->released, memory_order_acquire) != NULL) {
		raw->close(raw);
		return -1;
	}
	struct audio_src *src = converter(raw, j->max);
	struct audio_src *none = NULL;
	if (src == NULL) {
		return -1;
	}
	// what the codec captured since its PCM opened goes here, not in the
	// talker's slots: the tap takes up the capture at the codec's position
	skip_all(src);
	if (src->gone) {
		// lost between its open and here: never handed over
		src->close(src);
		return -ENODEV;
	}
	if (!atomic_compare_exchange_strong_explicit(&j->attach, &none, src, memory_order_release,
						     memory_order_relaxed)) {
		src->close(src);
		return -1;
	}
	return 0;
}

bool jack_in_attached(struct jack_in *j)
{
	return atomic_load_explicit(&j->attach, memory_order_acquire) != NULL;
}

bool jack_in_reclaim(struct jack_in *j)
{
	struct audio_src *src = atomic_exchange_explicit(&j->released, NULL, memory_order_acquire);
	if (src == NULL) {
		return false;
	}
	src->close(src);
	return true;
}

struct jack_in *jack_in_open(struct audio_src *raw, unsigned target, unsigned max)
{
	struct jack_in *j = jack_in_detached(target, max);
	struct audio_src *src = j != NULL ? converter(raw, max) : NULL;
	if (src == NULL) {
		if (j == NULL) {
			raw->close(raw);
		}
		free(j);
		return NULL;
	}
	j->src = src;
	atomic_store_explicit(&j->attach, src, memory_order_relaxed);
	return j;
}

void jack_in_close(struct jack_in *j)
{
	if (j != NULL) {
		struct audio_src *src = atomic_load(&j->attach);
		if (src != NULL) {
			src->close(src);
		}
		(void)jack_in_reclaim(j);
		free(j);
	}
}

void jack_in_report(struct jack_in *j, struct jack_in_counts *out)
{
	struct jack_in_live copy;
	if (shmblk_snapshot(&j->live, &copy, sizeof copy)) {
		*out = copy.n;
	} else {
		memset(out, 0, sizeof *out);
	}
}
