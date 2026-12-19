// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// audio_src.h - where the talker's frames come from and where the listener's
// go: the UAC2 gadget's capture PCM (the host's USB OUT data) and playback PCM
// (USB IN) on the board, or a simulated USB host in the host tests.
// Interleaved int32 frames, the gadget's S32_LE.
//
// The source's pitch is the gadget's asynchronous feedback, "Capture Pitch
// 1000000": the host sends 48 000 * pitch / 1e6 frames per second of USB bus
// time. The sink's is "Playback Pitch 1000000": the gadget puts 48 000 * pitch
// / 1e6 frames per second into its IN packets. The talker and the playout set
// it from their real-time loops, so set_pitch never waits on another thread.

#ifndef MILAN_AUDIO_SRC_H
#define MILAN_AUDIO_SRC_H

#include <stdbool.h>
#include <stdint.h>

struct audio_src {
	// Frames ready now; negative after an overrun the source recovered from
	// (the count is lost, the stream goes on).
	long (*avail)(struct audio_src *s);
	// Take `frames` frames; returns the frames taken, or a negative errno.
	long (*read)(struct audio_src *s, int32_t *buf, unsigned frames);
	// Ask the host for 48 000 * pitch / 1e6 frames/s (clamped by the source).
	int (*set_pitch)(struct audio_src *s, long pitch);
	void (*close)(struct audio_src *s);
	unsigned channels;
	long pitch_min, pitch_max;
	unsigned long overruns;
	// frames the capture buffer holds, 0 when it has no bound (the simulated host)
	unsigned long buffer_frames;
	// Set by avail or read, in the calling thread, once the source has lost its
	// device for good (unbound, unplugged): it gives no frame after, and only a
	// close and a new open can bring the device back. An overrun is not this.
	bool gone;
};

// The gadget's capture PCM `pcm` (e.g. hw:CARD=UAC2Gadget,DEV=0) and its
// control device `ctl` (hw:CARD=UAC2Gadget). NULL with a message on stderr.
struct audio_src *audio_alsa_open(const char *pcm, const char *ctl, unsigned channels, unsigned rate);

// A USB host whose bus clock is host_ppm off gPTP, honouring the pitch like
// the gadget's feedback, sending the validation kit's counting ramp
// (validation/pb2-tsn/ramplib.py, shift 0) in 125 us microframes.
struct audio_src *audio_sim_open(unsigned channels, unsigned rate, double host_ppm);

// A codec's capture whose crystal runs ppm off gPTP: the same ramp, each sample
// shifted left by `shift`, at a pitch fixed at 1000000 (a crystal takes none).
struct audio_src *audio_sim_codec_open(unsigned channels, unsigned rate, double ppm, unsigned shift);

// A simulated source of either open that loses its device (audio_src gone) at
// its avail call number `calls` from now (0: the next), as a codec unbound
// while it was handed over or once it ran.
void audio_sim_src_gone_after(struct audio_src *src, unsigned long calls);

struct audio_sink {
	// Frames written and not yet in a USB packet (the PCM's delay).
	long (*delay)(struct audio_sink *s);
	// Queue `frames` frames; returns the frames taken, or a negative errno.
	long (*write)(struct audio_sink *s, const int32_t *buf, unsigned frames);
	// Start sending what is queued; stop and drop it (the host then hears silence).
	int (*start)(struct audio_sink *s);
	void (*stop)(struct audio_sink *s);
	// Send 48 000 * pitch / 1e6 frames/s to the host (clamped by the sink).
	int (*set_pitch)(struct audio_sink *s, long pitch);
	void (*close)(struct audio_sink *s);
	unsigned channels;
	long pitch_min, pitch_max;
	unsigned long underruns;
};

// The gadget's playback PCM `pcm` and its control device `ctl`.
struct audio_sink *audio_alsa_sink_open(const char *pcm, const char *ctl, unsigned channels, unsigned rate);

// A USB host whose bus clock is host_ppm off gPTP, taking the gadget's IN
// packets at the sink's pitch. With `wav`, every frame written is kept there, in
// the order it reaches the host, for ramp-check.py.
struct audio_sink *audio_sim_sink_open(unsigned channels, unsigned rate, double host_ppm, const char *wav);

// A simulated sink of audio_sim_sink_open whose delay counts `frames` more
// than it holds while it runs: the fixed latency of a real codec's path past
// its PCM buffer, which the sink reports and the playout's servo takes out.
void audio_sim_sink_latency(struct audio_sink *snk, unsigned frames);

// The simulated host plays back what it records: every frame written to a
// simulated sink of `channels` channels is what its simulated source gives
// later, in order. For a peer that loops the streams it receives back to the
// network.
//
// `delay_frames` is the host's own record-to-playback delay, as a real host's
// loopback has: the source plays silence until that many frames wait, then
// plays them back. If the loop runs dry, it waits for that many again, so a
// stall of the recording side costs one gap, and the delay stays the delay.
// The delay is the loop's only slack: the playout keeps only -Q queued, and on
// a class A stream -Q stays under the 2 ms presentation time offset. 0 (the
// default) plays each frame as soon as it is recorded. 0, or -1 without memory.
int audio_sim_loop(unsigned channels, unsigned delay_frames);

// What the loop did, for a test or a log.
struct audio_sim_loop_counts {
	unsigned delay;                 // frames between recording and playback, as asked
	uint64_t level;                 // frames recorded, not yet played back
	uint64_t level_min;             // the least level since the last call, while playing back
	uint64_t silence;               // frames played as silence once playback had begun: dry
	uint64_t dropped;               // frames recorded into a full loop, lost
};
// The counts, and the minimum level started over; false when no loop runs.
bool audio_sim_loop_counts(struct audio_sim_loop_counts *out);

#endif // MILAN_AUDIO_SRC_H
