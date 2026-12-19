// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// audio_alsa.c - audio_src and audio_sink (audio_src.h) on an ALSA PCM, through
// alsa_port.h: the UAC2 gadget's capture and playback PCMs with their pitch
// controls, and a codec's (the SK-AM62B-P1's headphone jack), which take none.
//
// f_uac2 moves the PCM's hardware pointer at every completed USB request, so
// avail seen every 125 us shows each packet as it lands, whatever the ALSA
// period. A capture PCM is started at once: while the host sends nothing, it
// simply has nothing available.
//
// Each pitch control is written by a thread of its own (alsa_pitch). The
// talker and the playout set their pitch from their real-time loops, and
// writing an ALSA control takes the card's controls_rwsem for writing
// (sound/core/control.c, snd_ctl_elem_write). On PREEMPT_RT a writer waits for
// every reader to leave a rw_semaphore, and readers are not boosted
// (kernel/locking/rwbase_rt.c), so any ordinary process reading one of the
// card's controls, an amixer or alsactl run, would hold a SCHED_FIFO thread
// off its slots for as long as that process is off its CPU. set_pitch only
// posts the value; the writer, an ordinary thread on the housekeeping CPUs,
// writes the latest value posted.

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>

#include "alsa_port.h"
#include "audio_src.h"

#define PERIOD_FRAMES 48u
#define SRC_BUFFER_FRAMES 1024u
#define SINK_BUFFER_FRAMES 2048u
#define NOMINAL 1000000

// The pitch control `name` of card `ctl`, or none (NULL ctl): its range into
// *min and *max, which stay nominal without one.
static int open_pitch(struct alsa_pitch **pitch, const char *ctl, const char *name, long *min, long *max)
{
	*pitch = NULL;
	if (ctl == NULL) {
		return 0;
	}
	int rc = alsa_pitch_open(pitch, ctl, name);
	if (rc >= 0) {
		alsa_pitch_range(*pitch, min, max);
	}
	return rc;
}

static void report(const char *pcm, const char *what, int rc)
{
	fprintf(stderr, "audio: %s: %s: %s\n", pcm, what, alsa_port_strerror(rc));
}

// ---- the source: a capture PCM -------------------------------------------------

struct alsa_src {
	struct audio_src src;
	struct alsa_port *port;
	struct alsa_pitch *pitch;
};

// An error past the xruns the port recovers from (-EPIPE) and a call to make
// again (-EAGAIN, -EINTR): the PCM lost its device (-ENODEV once its card is
// disconnected) or its state (-EBADFD), and stays so until it is opened again.
static void note_gone(struct audio_src *src, long n)
{
	if (n < 0 && n != -EPIPE && n != -EAGAIN && n != -EINTR) {
		src->gone = true;
	}
}

static long src_avail(struct audio_src *src)
{
	struct alsa_src *a = (struct alsa_src *)src;
	long n = alsa_port_avail(a->port);
	src->overruns = alsa_port_xruns(a->port);
	if (n == -EPIPE) {
		return -1;
	}
	note_gone(src, n);
	return n < 0 ? 0 : n;
}

static long src_read(struct audio_src *src, int32_t *buf, unsigned frames)
{
	struct alsa_src *a = (struct alsa_src *)src;
	long n = alsa_port_read(a->port, buf, frames);
	src->overruns = alsa_port_xruns(a->port);
	note_gone(src, n);
	return n;
}

static int src_set_pitch(struct audio_src *src, long pitch)
{
	return alsa_pitch_post(((struct alsa_src *)src)->pitch, pitch);
}

static void src_close(struct audio_src *src)
{
	struct alsa_src *a = (struct alsa_src *)src;
	alsa_port_close(a->port);
	alsa_pitch_close(a->pitch);
	free(a);
}

struct audio_src *audio_alsa_open(const char *pcm, const char *ctl, unsigned channels, unsigned rate)
{
	struct alsa_src *a = calloc(1, sizeof *a);
	if (a == NULL) {
		return NULL;
	}
	a->src = (struct audio_src){
		.avail = src_avail,
		.read = src_read,
		.set_pitch = src_set_pitch,
		.close = src_close,
		.channels = channels,
		.pitch_min = NOMINAL,
		.pitch_max = NOMINAL,
	};
	struct alsa_port_cfg cfg = {pcm, ALSA_CAPTURE, channels, rate, PERIOD_FRAMES, SRC_BUFFER_FRAMES};
	const char *what;
	int rc = alsa_port_open(&a->port, &cfg, &what);
	if (rc >= 0) {
		a->src.buffer_frames = alsa_port_buffer(a->port);
		what = "Capture Pitch 1000000";
		rc = open_pitch(&a->pitch, ctl, what, &a->src.pitch_min, &a->src.pitch_max);
	}
	if (rc < 0) {
		report(pcm, what, rc);
		src_close(&a->src);
		return NULL;
	}
	return &a->src;
}

// ---- the sink: a playback PCM --------------------------------------------------

struct alsa_sink {
	struct audio_sink snk;
	struct alsa_port *port;
	struct alsa_pitch *pitch;
};

static long sink_delay(struct audio_sink *snk)
{
	return alsa_port_delay(((struct alsa_sink *)snk)->port);
}

static long sink_write(struct audio_sink *snk, const int32_t *buf, unsigned frames)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	long n = alsa_port_write(a->port, buf, frames);
	snk->underruns = alsa_port_xruns(a->port);
	return n;
}

static int sink_start(struct audio_sink *snk)
{
	return alsa_port_start(((struct alsa_sink *)snk)->port);
}

static void sink_stop(struct audio_sink *snk)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	alsa_port_stop(a->port);
	snk->underruns = alsa_port_xruns(a->port);
}

static int sink_set_pitch(struct audio_sink *snk, long pitch)
{
	return alsa_pitch_post(((struct alsa_sink *)snk)->pitch, pitch);
}

static void sink_close(struct audio_sink *snk)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	alsa_port_close(a->port);
	alsa_pitch_close(a->pitch);
	free(a);
}

struct audio_sink *audio_alsa_sink_open(const char *pcm, const char *ctl, unsigned channels, unsigned rate)
{
	struct alsa_sink *a = calloc(1, sizeof *a);
	if (a == NULL) {
		return NULL;
	}
	a->snk = (struct audio_sink){
		.delay = sink_delay,
		.write = sink_write,
		.start = sink_start,
		.stop = sink_stop,
		.set_pitch = sink_set_pitch,
		.close = sink_close,
		.channels = channels,
		.pitch_min = NOMINAL,
		.pitch_max = NOMINAL,
	};
	// started by the listener, after it has queued the first PDU at its time
	struct alsa_port_cfg cfg = {pcm, ALSA_PLAYBACK, channels, rate, PERIOD_FRAMES, SINK_BUFFER_FRAMES};
	const char *what;
	int rc = alsa_port_open(&a->port, &cfg, &what);
	if (rc >= 0) {
		what = "Playback Pitch 1000000";
		rc = open_pitch(&a->pitch, ctl, what, &a->snk.pitch_min, &a->snk.pitch_max);
	}
	if (rc < 0) {
		report(pcm, what, rc);
		sink_close(&a->snk);
		return NULL;
	}
	return &a->snk;
}
