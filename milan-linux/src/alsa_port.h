// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// alsa_port.h - the one place milan-mediad talks to ALSA.
//
// A port is one PCM, playback or capture, opened by name, non-blocking,
// interleaved S32_LE at a fixed rate and channel count. The caller never sees
// an ALSA error code it has to act on: an xrun or a suspend is recovered here
// and counted, and the call that met it reports -EPIPE once.
//
// Policy, the same for every endpoint:
//   - period and buffer are asked "near" the caller's sizes; the buffer the
//     driver grants is what alsa_port_buffer() reports
//   - a capture port starts at open and keeps running: no frames is not an
//     error, it is an empty avail
//   - a playback port starts when the caller says so (alsa_port_start), never
//     by itself: its start threshold is past its buffer
//   - recovery: a suspended PCM is resumed if the driver can, else prepared;
//     an xrun is prepared; a capture port is started again at once
//
// A pitch control is a PCM control of the card (the UAC2 gadget's "Capture
// Pitch 1000000" and "Playback Pitch 1000000"), written by a thread of its own
// so a real-time loop that posts a value never waits for the card's control
// lock (audio_alsa.c says why). A post wakes the writer, or, with poll_ms, only
// stores the value for the writer's own timer to find: a wake takes the run
// queue's lock of the writer's CPU, and the one a loop of milan-mediad -Z made
// every 50 ms held it up to 112 us when that CPU was loaded (image 6 fix5).

#ifndef MILAN_ALSA_PORT_H
#define MILAN_ALSA_PORT_H

#include <stdbool.h>
#include <stdint.h>

enum alsa_dir { ALSA_PLAYBACK, ALSA_CAPTURE };

struct alsa_port_cfg {
	const char *name;               // the PCM, e.g. hw:CARD=AM62xSKEVM,DEV=0
	enum alsa_dir dir;
	unsigned channels;
	unsigned rate;
	unsigned period_frames;         // asked near
	unsigned buffer_frames;         // asked near
};

struct alsa_port;

// Open, configure and (capture) start. 0, or a negative errno with *what naming
// the step that failed and *out NULL.
int alsa_port_open(struct alsa_port **out, const struct alsa_port_cfg *cfg, const char **what);
void alsa_port_close(struct alsa_port *p);

// Frames ready to read (capture) or room to write (playback); -EPIPE after an
// xrun or suspend it recovered from.
long alsa_port_avail(struct alsa_port *p);
// Up to `frames` frames; the frames moved, 0 or -EAGAIN when none could be,
// -EPIPE after a recovery, or another negative errno.
long alsa_port_read(struct alsa_port *p, int32_t *buf, unsigned frames);
long alsa_port_write(struct alsa_port *p, const int32_t *buf, unsigned frames);
// Frames between the application and the converter: written and not yet
// played, or captured and not yet read. A playback port not running (prepared
// after an xrun) reports the buffer asked less its room: on a driver that
// granted less (the UAC2 gadget), that reads as a queue far behind, and the
// playout places the stream again. A capture port not running reports 0.
long alsa_port_delay(struct alsa_port *p);
bool alsa_port_running(struct alsa_port *p);

// Playback: start what is queued (0 if it runs already); stop and drop it.
int alsa_port_start(struct alsa_port *p);
void alsa_port_stop(struct alsa_port *p);

// The buffer the driver granted, in frames.
unsigned long alsa_port_buffer(const struct alsa_port *p);
// Xruns and suspends recovered from, and those alsa_port_stop() found pending.
unsigned long alsa_port_xruns(const struct alsa_port *p);

struct alsa_pitch;

// The PCM control `name` of card `ctl`, its range, its writer started, woken by
// each post (poll_ms 0) or looking every poll_ms for one. 0, or a negative errno
// with *out NULL.
int alsa_pitch_open(struct alsa_pitch **out, const char *ctl, const char *name, unsigned poll_ms);
// Post a value for the writer: never waits for the write, and with poll_ms makes
// no system call. 0, or a negative errno.
int alsa_pitch_post(struct alsa_pitch *p, long pitch);
void alsa_pitch_range(const struct alsa_pitch *p, long *min, long *max);
// The last value posted is written before the writer ends.
void alsa_pitch_close(struct alsa_pitch *p);

const char *alsa_port_strerror(int err);

#endif // MILAN_ALSA_PORT_H
