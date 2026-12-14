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
// input listens; once the host's last frame has come out (delay_frames after
// it), and LOOPBACK_IDLE_SLOTS at least without a frame, the loopback lets it
// go. A slot with no frames, or one the playout has already taken, is silence,
// on channels 33 and 34 and on the tap alike.
//
// The same frames are a source for the talker's streams: the AEM's clusters
// "Loopback 01" and "Loopback 02", past the last STREAM_PORT_OUTPUT's run,
// which a controller maps into any stream channel (talker.h talker_tap). The
// tap of slot f gives what the loopback wrote for frames f .. f + 5: host
// channels 1 and 2 delayed by delay_frames, the samples the host records on
// its channels 33 and 34 for those media clock frames, bit for bit. A stream
// presents them its PTO after their frame, as any channel it carries.
//
// They reach the tap through a delay line of the talker thread's own, not the
// playout's ring: the playout thread takes each frame of its ring at that
// frame's presentation time, so a slot the talker runs late would find its
// frames there already taken. Written and read on the talker's thread alone,
// the line never makes the tap wait. A slot without frames writes silence
// into it, so when the host stops sending, or unplugs, the tap falls silent
// delay_frames later, as channels 33 and 34 do. A slot that does not follow the
// previous one: a forward jump shorter than the line (a late wake's skip)
// silences only the skipped frames' places, so the frames already in the line
// come out as the playout's ring plays them on 33 and 34. A backward jump, a
// longer one or a restart clears the line first: what it held belongs to the
// old timeline, and the tap gives silence until the new frames come out of
// it, never a stale frame.
//
// At a start, the playout needs a few slots to place itself on the media
// clock, and the frames the host sends meanwhile are not played to it
// (playout_write gives -1): the tap gives silence for them too.

#ifndef MILAN_LOOPBACK_H
#define MILAN_LOOPBACK_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "playout.h"
#include "talker.h"

#define LOOPBACK_IDLE_SLOTS 80u         // 10 ms of slots
#define LOOPBACK_IDLE_FRAMES (LOOPBACK_IDLE_SLOTS * 6) // the slots' 6 frames (MEDIA_CLOCK_SLOT_FRAMES)
// The AEM's "Loopback 01" and "Loopback 02" (config/*.yaml), the last two
// clusters of the last STREAM_PORT_OUTPUT on every model: the tap carries the
// loopback's first channels, up to this many; a cluster past -u stays silent
#define LOOPBACK_CLUSTERS 2u

struct loopback_counts {
	uint64_t frames;                // written into the playout
	uint64_t late;                  // the playout had taken them already
	bool active;                    // the host sends: the playout is wanted
};

struct loopback {
	struct talker_loopback hook;    // first: what the talker holds
	struct talker_tap tap;          // "Loopback 01" and "Loopback 02" for the streams
	struct playout *out;
	unsigned channels;
	unsigned first;
	int64_t delay_frames;
	int64_t idle_frames;            // since the host's last frame
	atomic_bool active;
	atomic_ullong frames;
	atomic_ullong late;
	// the talker thread's: the frame the next slot should start at (INT64_MIN
	// for none yet), and frame g's tap channels at line[g % line_frames]: as
	// many frames as the playout's ring, which holds delay_frames and a slot
	int64_t line_next;
	unsigned line_frames;
	int32_t (*line)[LOOPBACK_CLUSTERS];
};

// 0, EINVAL when channels or delay_frames do not fit the playout, or ENOMEM.
int loopback_init(struct loopback *l, struct playout *out, unsigned channels, unsigned first, int64_t delay_frames);
// After the talker has stopped: lets the playout go, and frees the delay line.
void loopback_close(struct loopback *l);
void loopback_report(const struct loopback *l, struct loopback_counts *out);

#endif // MILAN_LOOPBACK_H
