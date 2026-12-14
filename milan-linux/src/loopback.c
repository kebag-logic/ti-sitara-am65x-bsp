// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loopback.c - see loopback.h.

#include "loopback.h"

#include <errno.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

static void want(struct loopback *l, bool on)
{
	if (atomic_load_explicit(&l->active, memory_order_relaxed) != on) {
		atomic_store_explicit(&l->active, on, memory_order_relaxed);
		playout_want(l->out, on ? 1 : -1);
	}
}

static int32_t *line_at(struct loopback *l, int64_t g)
{
	return l->line[(uint64_t)g & (l->line_frames - 1u)];
}

static void line_clear(struct loopback *l)
{
	memset(l->line, 0, sizeof l->line[0] * l->line_frames);
}

// The slot's frames into the delay line, at their frame plus delay_frames: the
// host's tap channels, or silence for a slot that took none (usb NULL).
static void line_put(struct loopback *l, int64_t f, const int32_t *usb, unsigned frames, unsigned usb_channels)
{
	if (f != l->line_next) {
		line_clear(l);
	}
	l->line_next = f + (int64_t)frames;
	const size_t bytes = sizeof(int32_t) * l->tap.channels;
	for (unsigned j = 0; j < frames; ++j) {
		int32_t *at = line_at(l, f + l->delay_frames + (int64_t)j);
		if (usb == NULL) {
			memset(at, 0, bytes);
		} else {
			memcpy(at, &usb[(size_t)j * usb_channels], bytes);
		}
	}
}

static void loop_write(struct talker_loopback *hook, int64_t f, const int32_t *usb, unsigned frames,
		       unsigned usb_channels)
{
	struct loopback *l = (struct loopback *)hook;
	line_put(l, f, usb, frames, usb_channels);
	if (usb == NULL) {
		if (l->idle < LOOPBACK_IDLE_SLOTS && ++l->idle == LOOPBACK_IDLE_SLOTS) {
			want(l, false);
		}
		return;
	}
	l->idle = 0;
	want(l, true);
	long w = playout_write(l->out, f + l->delay_frames, l->first, l->channels, usb_channels, usb, frames);
	if (w >= 0) {
		atomic_fetch_add_explicit(&l->frames, (unsigned long long)w, memory_order_relaxed);
		atomic_fetch_add_explicit(&l->late, (unsigned long long)(frames - (unsigned long)w), memory_order_relaxed);
	}
}

static struct loopback *of_tap(struct talker_tap *t)
{
	return (struct loopback *)((char *)t - offsetof(struct loopback, tap));
}

// The talker reads slot f's taps right after it hands the loopback slot f's
// frames, so frames f .. f + frames - 1 were written delay_frames earlier
static void tap_read(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames)
{
	struct loopback *l = of_tap(t);
	for (unsigned j = 0; j < frames; ++j) {
		memcpy(&buf[(size_t)j * t->channels], line_at(l, f + (int64_t)j), sizeof(int32_t) * t->channels);
	}
}

static void tap_restart(struct talker_tap *t)
{
	struct loopback *l = of_tap(t);
	line_clear(l);
	l->line_next = INT64_MIN;
}

int loopback_init(struct loopback *l, struct playout *out, unsigned channels, unsigned first, int64_t delay_frames)
{
	memset(l, 0, sizeof *l);
	if (channels == 0 || first + channels > out->cfg.channels ||
	    delay_frames <= (int64_t)playout_guard(&out->cfg) || delay_frames >= (int64_t)out->ring_frames / 2) {
		return EINVAL;
	}
	// allocated here, before milan-mediad locks its memory, never on the talker's thread
	l->line_frames = out->ring_frames;
	l->line = calloc(l->line_frames, sizeof l->line[0]);
	if (l->line == NULL) {
		return ENOMEM;
	}
	l->hook.write = loop_write;
	l->tap = (struct talker_tap){
		.channels = channels < LOOPBACK_CLUSTERS ? channels : LOOPBACK_CLUSTERS,
		.from_end = LOOPBACK_CLUSTERS,  // the port's last two, whatever taps come before
		.read = tap_read,
		.restart = tap_restart,
	};
	l->out = out;
	l->channels = channels;
	l->first = first;
	l->delay_frames = delay_frames;
	l->idle = LOOPBACK_IDLE_SLOTS;
	l->line_next = INT64_MIN;
	return 0;
}

void loopback_close(struct loopback *l)
{
	if (l->out != NULL) {
		want(l, false);
	}
	free(l->line);
	l->line = NULL;
}

void loopback_report(const struct loopback *l, struct loopback_counts *out)
{
	out->frames = atomic_load_explicit(&l->frames, memory_order_relaxed);
	out->late = atomic_load_explicit(&l->late, memory_order_relaxed);
	out->active = atomic_load_explicit(&l->active, memory_order_relaxed);
}
