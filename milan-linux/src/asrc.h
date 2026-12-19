// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// asrc.h - an audio sink, and an audio source, whose pitch is applied in
// software: a codec's PCM, clocked by the codec's crystal, which takes no
// pitch, behind an asynchronous sample-rate converter.
//
// The UAC2 gadget takes its pitch from the playout's servo and moves its USB IN
// rate (audio_src.h). A codec cannot: its frames leave at its crystal's rate,
// whatever the media clock does. This sink gives the playout the same handle
// anyway. Written frames are on the media clock; the converter turns each into
// 1e6 / pitch of the codec's frames, so the codec takes the media clock's
// frames at 48 000 x pitch / 1e6 per second of its own time, as the gadget
// sends them, and the playout's servo (playout.h) holds the codec's queue at
// its target exactly as it holds the gadget's: the pitch it settles on is the
// codec's crystal against the media clock.
//
// The converter is a polyphase windowed-sinc interpolator: ASRC_TAPS input
// frames around each output instant, a Kaiser window, ASRC_PHASES phases with
// linear interpolation between neighbouring ones, unity gain at DC in every
// phase. At a pitch near 1 that is flat within 0.01 dB to 18 kHz and -0.24 dB
// at 20 kHz, and what is not the sine (images, aliases, interpolation error)
// stays below -100 dB (tests/test_asrc.c measures it). It holds ASRC_TAPS / 2
// input frames, 333 us, which delay() counts with the sink's own.
// No sample is skipped or repeated: a pitch off nominal stretches the stream.
//
// The source is the same converter the other way round, for a codec's capture
// (the SK-AM62B-P1's microphone): the codec's frames go in, and each becomes
// pitch / 1e6 frames for the talker, as the gadget's capture PCM delivers
// 48 000 x pitch / 1e6 frames per second of the host's time. A level servo
// steering the pitch (jack_in.h) settles it on the media clock against the
// codec's crystal. The converted frames wait in a FIFO of
// ASRC_SRC_FIFO_FRAMES; avail() pulls whatever the codec holds through it.

#ifndef MILAN_ASRC_H
#define MILAN_ASRC_H

#include "audio_src.h"

#define ASRC_TAPS 32u
#define ASRC_PHASES 256u
#define ASRC_MAX_CHANNELS 8u
#define ASRC_SRC_FIFO_FRAMES 2048u

// `raw`, a sink that takes no pitch (its pitch_min and pitch_max are 1000000),
// behind the converter: a sink of raw's channels that takes a pitch within
// range_ppm of 1000000, owning raw (close() closes it). NULL with raw closed if
// raw has no fixed pitch or more than ASRC_MAX_CHANNELS channels, or on ENOMEM.
struct audio_sink *audio_asrc_open(struct audio_sink *raw, long range_ppm);

// `raw`, a source that takes no pitch, behind the converter: a source of raw's
// channels that takes a pitch within range_ppm of 1000000, owning raw. Its
// avail() is -1 once after raw lost frames (the converter starts over from
// silence; overruns counts it). It is gone (audio_src.h) once raw is. NULL
// with raw closed, as above.
struct audio_src *audio_asrc_src_open(struct audio_src *raw, long range_ppm);

// A source of audio_asrc_src_open's: what it has converted goes, the converter
// starts over from silence, and at most `most` of raw's frames waiting are read
// and dropped unconverted. Returns raw's frames still waiting after that, 0
// when raw lost frames meanwhile (it started over at its current position),
// -1 once raw is gone.
// Bounded by `most`: the talker's thread skips a backlog with it, slot by slot.
long audio_asrc_src_skip(struct audio_src *src, unsigned most);

#endif // MILAN_ASRC_H
