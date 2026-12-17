// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// jack_in.c - see jack_in.h.

#include "jack_in.h"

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

static void jack_read(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames)
{
	(void)f;
	struct jack_in *j = (struct jack_in *)t;
	memset(buf, 0, sizeof(int32_t) * frames);
	long level = j->src->avail(j->src);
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
		take(j, buf, frames);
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
	take(j, buf, frames);
	steer(j, seen);
}

// The talker starts its slots: what the codec captured while it did not run
// goes, all of it (the converter's queue refills from the codec's buffer as it
// drains), and none of it counts as an overrun.
#define RESTART_DRAINS 64u              // queues of up to 2048 frames: seconds of backlog

static void jack_restart(struct talker_tap *t)
{
	struct jack_in *j = (struct jack_in *)t;
	for (unsigned k = 0; k < RESTART_DRAINS; ++k) {
		long level = j->src->avail(j->src);
		if (level == 0) {
			break;
		}
		drop(j, level);
	}
	start_over(j);
}

struct jack_in *jack_in_open(struct audio_src *raw, unsigned target, unsigned max)
{
	struct audio_src *src = audio_asrc_src_open(raw, JACK_IN_RANGE_PPM);
	struct jack_in *j = NULL;
	if (src == NULL || target < 2u * 6u || max <= target || max > src->buffer_frames ||
	    (j = calloc(1, sizeof *j)) == NULL) {
		if (src != NULL) {
			src->close(src);
		}
		return NULL;
	}
	j->tap = (struct talker_tap){.channels = 1, .read = jack_read, .restart = jack_restart};
	j->src = src;
	j->target = target;
	j->max = max;
	j->n.pitch = NOMINAL;
	servo_init(&j->servo, target, -(double)JACK_IN_RANGE_PPM, (double)JACK_IN_RANGE_PPM);
	publish(j);
	return j;
}

void jack_in_close(struct jack_in *j)
{
	if (j != NULL) {
		j->src->close(j->src);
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
