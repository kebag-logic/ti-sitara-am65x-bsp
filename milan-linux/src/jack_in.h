// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// jack_in.h - the SK-AM62B-P1's microphone, "Jack In": a talker tap
// (talker.h), one channel a STREAM_PORT_OUTPUT's dynamic map may send in any
// stream channel.
//
// The mirror of the jack's output (asrc.h): the codec captures on its own
// crystal, the converter (audio_asrc_src_open) turns its frames into the
// media clock's, and a level servo (servo.h) steers the converter's pitch
// until the frames waiting for the talker hold at `target`. The talker takes
// 6 a slot on the media clock, so the pitch the servo settles on is the
// crystal against the media clock, and no sample is dropped or repeated once
// it has locked. The microphone reaches the stream about target frames, the
// codec's period and the converter's ASRC_TAPS / 2 after it was captured.
//
//   PRIMING  after a start, an underrun or a lost stretch of the codec's
//            frames (an xrun the ALSA port recovered from): silence, until
//            target frames wait
//   RUNNING  6 frames a slot; past `max` waiting, the excess is dropped
//
// What waits is judged at the level the slot was due to see: the frames the
// codec captured while the talker was late on its slot, up to this read
// (talker_tap late), are
// no excess and do not steer the pitch, and after skipped slots (talker_tap
// skipped) their frames go at once, as the talker does for the USB channels.
// A talker later than max frames leaves the level unjudged: its slots are
// served, nothing dropped or steered.
//
// The codec's channel 0 is the microphone (the codec's left ADC; the board's
// mixer set routes the jack's microphone there).
//
// The codec may register after the talker has started (its driver probes from
// udev, after the AVB stack): jack_in_detached makes the tap with no capture
// yet, silent, so the talker starts at once and its clusters are numbered as
// with the codec; jack_in_attach hands the capture over later, having skipped
// what the codec captured until then. The talker thread takes it up at its
// next slot through one atomic pointer, no lock, and skips what came since at
// most JACK_IN_SKIP_FRAMES a slot, unconverted, silent, before it primes: the
// other outputs' slots keep their time.
//
// A capture that loses its device (audio_src gone: the codec unbound) is never
// read again by the tap. Lost before the handover, while jack_in_attach skips
// its backlog: refused (-ENODEV), closed there. Lost once the talker took it
// up: the talker thread lets it go, the tap is silent and detached again, and
// the housekeeping thread closes it (jack_in_reclaim) before it hands over the
// next. No thread closes a capture another may still read.

#ifndef MILAN_JACK_IN_H
#define MILAN_JACK_IN_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "audio_src.h"
#include "servo.h"
#include "shmblk.h"
#include "talker.h"

#define JACK_IN_RANGE_PPM 1000          // how far off the media clock the codec's crystal may run
#define JACK_IN_SKIP_FRAMES 256u        // the codec's frames a slot drops at most, skipping a backlog

struct jack_in_counts {
	bool running, locked;
	long pitch;                     // the converter's, parts per 1e6
	long level;                     // frames waiting at the last servo update
	uint64_t frames;                // frames given to the talker
	uint64_t primes;                // times it started over
	uint64_t underruns;             // slots it had too few frames for, running
	uint64_t overruns;              // frames dropped past max
	uint64_t lost;                  // stretches of the codec's frames lost (its xruns)
};

struct jack_in {
	struct talker_tap tap;          // first: what the talker holds
	struct audio_src *src;          // the codec's capture behind the converter; the talker thread's,
					// NULL until it takes up `attach`
	_Atomic(struct audio_src *) attach; // jack_in_attach's capture; cleared by the talker thread when lost
	_Atomic(struct audio_src *) released; // a lost capture the talker thread let go, for jack_in_reclaim
	bool skipping;                  // the talker thread's: a capture taken up, its backlog not yet skipped
	unsigned target, max;           // frames
	struct servo servo;
	double level_sum;
	unsigned level_n;
	struct jack_in_counts n;        // the talker thread's
	struct jack_in_live {
		struct shmblk_hdr hdr;
		struct jack_in_counts n;
	} live;                         // a copy for jack_in_report, at each servo update
};

// The tap on `raw`, a capture of fixed pitch (the codec's PCM, or a simulated
// codec), holding target frames for the talker, at most max. Owns raw. NULL
// with raw closed on a bad argument or without memory.
struct jack_in *jack_in_open(struct audio_src *raw, unsigned target, unsigned max);
void jack_in_close(struct jack_in *j);

// The tap with no capture yet: silence until jack_in_attach. NULL on a bad
// argument or without memory.
struct jack_in *jack_in_detached(unsigned target, unsigned max);

// Hand `raw` (as jack_in_open's) to a tap from jack_in_detached, from any one
// thread but the talker's: what raw holds is skipped first, here. 0; -ENODEV
// with raw closed if raw lost its device meanwhile; -1 with raw closed if the
// tap has a capture, or one lost not yet reclaimed (jack_in_reclaim), or `max`
// frames do not fit raw's converter (or without memory).
int jack_in_attach(struct jack_in *j, struct audio_src *raw);

// Whether the tap has a capture (jack_in_attach, or jack_in_open's): false
// again once it lost its device.
bool jack_in_attached(struct jack_in *j);

// From the thread that attaches: close the capture the talker thread let go
// after it lost its device. True if there was one: the codec is to be opened
// and handed over again.
bool jack_in_reclaim(struct jack_in *j);

// A consistent copy of the counts, from any thread.
void jack_in_report(struct jack_in *j, struct jack_in_counts *out);

#endif // MILAN_JACK_IN_H
