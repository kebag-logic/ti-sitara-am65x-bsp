// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loopback.h - the USB loopback: what the host plays on its first channels
// comes back on its capture channels past the network's ("Loopback 01" and
// "Loopback 02" after "AVB In 32"), bit for bit, a constant latency later.
//
// The talker hands the loopback each slot's frames as it takes them
// (talker.h talker_loopback): frames f .. f + 5 of the media clock. The
// loopback copies host channels 0 .. channels - 1 into the playout's channels
// first .. first + channels - 1 at frame f + delay_frames (playout.h), which
// the playout presents at that frame's time and hands the host post_ns later.
// Both ends run on the media clock and their servos hold the gadget's levels,
// so a frame the host plays is recorded a constant time later: the talker's
// level, delay_frames and the playout's post_ns. No sample is converted.
//
// The playout runs while the host sends (playout_want), whether or not an
// input listens; LOOPBACK_IDLE_SLOTS without a frame and the loopback lets it
// go. A slot with no frames, or one the playout has already taken, is silence.

#ifndef MILAN_LOOPBACK_H
#define MILAN_LOOPBACK_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "playout.h"
#include "talker.h"

#define LOOPBACK_IDLE_SLOTS 80u         // 10 ms of slots

struct loopback_counts {
	uint64_t frames;                // written into the playout
	uint64_t late;                  // the playout had taken them already
	bool active;                    // the host sends: the playout is wanted
};

struct loopback {
	struct talker_loopback hook;
	struct playout *out;
	unsigned channels;
	unsigned first;
	int64_t delay_frames;
	unsigned idle;
	atomic_bool active;
	atomic_ullong frames;
	atomic_ullong late;
};

// 0, or EINVAL when channels or delay_frames do not fit the playout.
int loopback_init(struct loopback *l, struct playout *out, unsigned channels, unsigned first, int64_t delay_frames);
// After the talker has stopped: lets the playout go.
void loopback_close(struct loopback *l);
void loopback_report(const struct loopback *l, struct loopback_counts *out);

#endif // MILAN_LOOPBACK_H
