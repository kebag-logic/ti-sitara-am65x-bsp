// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// asrc.h - an audio sink whose pitch is applied in software: a sink with a
// sample clock of its own, which takes no pitch (a codec's PCM, clocked by the
// codec's crystal), behind an asynchronous sample-rate converter.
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

#ifndef MILAN_ASRC_H
#define MILAN_ASRC_H

#include "audio_src.h"

#define ASRC_TAPS 32u
#define ASRC_PHASES 256u
#define ASRC_MAX_CHANNELS 8u

// `raw`, a sink that takes no pitch (its pitch_min and pitch_max are 1000000),
// behind the converter: a sink of raw's channels that takes a pitch within
// range_ppm of 1000000, owning raw (close() closes it). NULL with raw closed if
// raw has no fixed pitch or more than ASRC_MAX_CHANNELS channels, or on ENOMEM.
struct audio_sink *audio_asrc_open(struct audio_sink *raw, long range_ppm);

#endif // MILAN_ASRC_H
