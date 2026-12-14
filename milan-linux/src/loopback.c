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

// n frames of silence into the line from frame g on, wrapping as line_at does
static void line_zero(struct loopback *l, int64_t g, uint64_t n)
{
	const uint64_t at = (uint64_t)g & (l->line_frames - 1u);
	const uint64_t first = n < l->line_frames - at ? n : l->line_frames - at;
	memset(l->line[at], 0, sizeof l->line[0] * first);
	memset(l->line[0], 0, sizeof l->line[0] * (n - first));
}

// The slot's frames into the delay line, at their frame plus delay_frames: the
// host's tap channels, or silence for a slot that took none (usb NULL).
//
// A slot that does not follow the last one: the talker skipped slots it woke
// too late for (talker.c), or it restarted. A forward skip shorter than the
// line silences only the skipped frames' places, so the frames already in the
// line still come out, as the USB return keeps its own (playout.c): the tap
// then differs from capture channels 33 and 34 by the skipped frames alone. A
// backward jump, a first slot or a skip as long as the line clears it whole:
// nothing in it belongs to the new timeline.
//
// Of the slot's frames, only those the playout wrote, frames from .. from +
// written - 1 (playout_write_span), take the host's samples: the others are
// silence, as channels 33 and 34 play none of them.
static void line_put(struct loopback *l, int64_t f, const int32_t *usb, unsigned frames, unsigned usb_channels,
		     int64_t from, long written)
{
	if (f != l->line_next) {
		if (l->line_next != INT64_MIN && f > l->line_next && (uint64_t)(f - l->line_next) < l->line_frames) {
			line_zero(l, l->line_next + l->delay_frames, (uint64_t)(f - l->line_next));
		} else {
			line_clear(l);
		}
	}
	l->line_next = f + (int64_t)frames;
	const size_t bytes = sizeof(int32_t) * l->tap.channels;
	for (unsigned j = 0; j < frames; ++j) {
		const int64_t g = f + (int64_t)j;
		int32_t *at = line_at(l, g + l->delay_frames);
		if (usb == NULL || g < from || g >= from + written) {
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
	if (usb == NULL) {
		line_put(l, f, NULL, frames, usb_channels, f, 0);
		// Let the playout go only once the last frame the host sent has
		// come out, of channels 33 and 34 and of the tap alike: after the
		// delay line's delay_frames, and never before the idle time. The
		// line holds nothing but silence by then.
		if (l->idle_frames < l->delay_frames + (int64_t)frames || l->idle_frames < LOOPBACK_IDLE_FRAMES) {
			l->idle_frames += frames;
			if (l->idle_frames >= l->delay_frames + (int64_t)frames && l->idle_frames >= LOOPBACK_IDLE_FRAMES) {
				want(l, false);
			}
		}
		return;
	}
	l->idle_frames = 0;
	want(l, true);
	int64_t from;
	long w = playout_write_span(l->out, f + l->delay_frames, l->first, l->channels, usb_channels, usb, frames, &from);
	if (w >= 0) {
		atomic_fetch_add_explicit(&l->frames, (unsigned long long)w, memory_order_relaxed);
		atomic_fetch_add_explicit(&l->late, (unsigned long long)(frames - (unsigned long)w), memory_order_relaxed);
	}
	// the playout not placed yet (-1) wrote nothing: the tap gives silence too
	line_put(l, f, usb, frames, usb_channels, from - l->delay_frames, w > 0 ? w : 0);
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
	l->idle_frames = INT64_MAX / 2;     // idle until the host sends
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
