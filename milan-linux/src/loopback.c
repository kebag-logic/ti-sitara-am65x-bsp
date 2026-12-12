// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loopback.c - see loopback.h.

#include "loopback.h"

#include <errno.h>
#include <string.h>

static void want(struct loopback *l, bool on)
{
	if (atomic_load_explicit(&l->active, memory_order_relaxed) != on) {
		atomic_store_explicit(&l->active, on, memory_order_relaxed);
		playout_want(l->out, on ? 1 : -1);
	}
}

static void loop_write(struct talker_loopback *hook, int64_t f, const int32_t *usb, unsigned frames,
		       unsigned usb_channels)
{
	struct loopback *l = (struct loopback *)hook;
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

int loopback_init(struct loopback *l, struct playout *out, unsigned channels, unsigned first, int64_t delay_frames)
{
	memset(l, 0, sizeof *l);
	if (channels == 0 || first + channels > out->cfg.channels ||
	    delay_frames <= (int64_t)playout_guard(&out->cfg) || delay_frames >= (int64_t)out->ring_frames / 2) {
		return EINVAL;
	}
	l->hook.write = loop_write;
	l->out = out;
	l->channels = channels;
	l->first = first;
	l->delay_frames = delay_frames;
	l->idle = LOOPBACK_IDLE_SLOTS;
	return 0;
}

void loopback_close(struct loopback *l)
{
	if (l->out != NULL) {
		want(l, false);
	}
}

void loopback_report(const struct loopback *l, struct loopback_counts *out)
{
	out->frames = atomic_load_explicit(&l->frames, memory_order_relaxed);
	out->late = atomic_load_explicit(&l->late, memory_order_relaxed);
	out->active = atomic_load_explicit(&l->active, memory_order_relaxed);
}
