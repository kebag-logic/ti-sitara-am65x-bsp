// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// playout.h - the listeners' way to the USB host: every AAF input writes its
// frames into one ring, at the media clock frame its presentation time names,
// and one thread writes the ring to the gadget's playback PCM on that clock.
//
// The media clock is the board's (media_clock.h), the talker's too: frame f is
// presented at gPTP time time_of(f), on INTERNAL f x 1e9 / 48 000 ns, and
// following a media clock input that input's sample f. An input's PDU stamped
// T carries frames from f = frame_at(T) on, into its own run of the USB
// channels. The writer and each listener map them on their own view of it. A
// stream on the same media clock lands exactly 6 frames after its previous
// PDU; one that lands within a frame of it is held there, so jitter of its
// timestamps cannot move a sample. Farther off, it is placed afresh (a jump).
//
// The writer takes frame f at f's presentation time (PTO401 R4, option B,
// 1722-2016 4.3.3: the media interface's own delay is outside Tbuf) and keeps
// queue_ns of frames queued in the gadget beyond its USB IN requests
// (in_flight_ns). The gadget sends at 48 000 x pitch / 1e6 frames/s of USB
// time; the servo moves the pitch until each frame reaches the host
// post_ns = in_flight_ns + queue_ns after its presentation time: a constant,
// the same at every placement, not aligned with other listeners' outputs. An error past 1 ms is not steered: the playout is placed
// again. A frame no input wrote is silence. A frame that arrives after the
// writer took it is not played (the input counts it late).
//
// A codec's delay also counts what its path holds past its PCM buffer (a rate
// converter's taps, the serial port's FIFO): a constant the frames written do
// not show, that would be a presentation error from the placement on. With
// measure_latency, the first measurement after a placement takes it: that
// many frames are skipped, and the 1 ms reset applies from there.
//
// A playout started with no sink is not placed: it keeps its inputs' demand
// (playout_want), but refuses their writes (-1) and its writer touches nothing
// until playout_attach hands it one, a codec that registered after the streams
// started. The writer takes it up at its next tick through one atomic pointer,
// no lock, and makes its first placement with it: the ring is cleared before
// running is published, so no input has written it before, and none writes it
// while it is cleared.

#ifndef MILAN_PLAYOUT_H
#define MILAN_PLAYOUT_H

#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "audio_src.h"
#include "gptp_time.h"
#include "media.h"
#include "media_clock.h"
#include "shmblk.h"

#define PLAYOUT_MIN_RING 1024u          // frames: 21 ms, more than 4 x a 2 ms PTO ahead
#define PLAYOUT_MAX_CHANNELS 64u
// frames ahead of the writer an input may not write. The writer claims a chunk
// before reading it and an input checks again after its copy (PTO401 R4), so
// one frame is enough: a frame that lands before its presentation time is
// played. -J sets more (playout_cfg.guard_frames)
#define PLAYOUT_GUARD 1u
#define PLAYOUT_GUARD_MIN 1u

struct playout_cfg {
	unsigned channels;              // the gadget's playback channels
	int64_t in_flight_ns;           // the USB IN requests already filled
	int64_t queue_ns;               // frames kept queued in the gadget beyond them
	unsigned guard_frames;          // PLAYOUT_GUARD when 0
	bool measure_latency;           // the sink's delay counts frames past those written (a
					// codec's path): measured after each placement and skipped
	int64_t post_ns;                // set by playout_start: in_flight_ns + queue_ns, the
					// constant latency from the presentation time to the host
	int64_t ahead_ns;               // how far ahead of its presentation a frame may arrive (milan-mediad -e)
	int rt_priority;
	int cpu;
	struct audio_sink *snk;         // NULL: not placed, writes refused, until playout_attach
	struct gptp_time *clk;
	const struct media_clock *mc;   // the board's media clock; NULL for INTERNAL's
};

static inline unsigned playout_guard(const struct playout_cfg *c)
{
	return c->guard_frames ? c->guard_frames : PLAYOUT_GUARD;
}

// The playout's lead: the writer takes frame f at its presentation time (PTO401
// R4, option B: the USB IN requests and the queue lie after it, post_ns), and
// no input may write within the guard's frames of it. A frame that reaches the
// listener with less margin than this is not played, whatever the stream's
// PTO: this listener's PTO floor, less the talker's head start and the network.
static inline int64_t playout_lead_ns(const struct playout_cfg *c)
{
	return (int64_t)playout_guard(c) * 1000000000 / 48000;
}

// A PDU's frames are lost only if it came too late for them. The listener
// drains its AF_XDP ring every 125 us, so a PDU may wait up to a tick there
// after it came; the playout takes the frames whose presentation time has
// passed every 125 us. Each loop once kept its own grid, from where its thread
// started: with the playout's wake a little before the listener's, a PDU that
// came just after a drain still waited in the ring when the playout took its
// frames. At a 125 us PTO that lost on-time PDUs whenever the two clocks' beat
// brought the arrivals there, every few minutes, and the inputs whose PDUs come
// last in each slot most. So (playout_drained) the playout takes no frame
// presented after the listener's last drain began, the PDUs that were in the
// ring then all written: only a PDU that comes less than the guard before its
// presentation time loses frames. And both wake on one CLOCK_MONOTONIC grid,
// the listener at phase 0 and the playout half a tick later, so that a frame
// waits a constant half tick, less the listener's wake and drain, beyond its
// presentation time for the take, never more than PLAYOUT_HOLD_MAX_NS.
#define MEDIA_TICK_NS 125000
#define PLAYOUT_TICK_PHASE_NS 62500
// two ticks: the listener's wake may be late by more than one under load
#define PLAYOUT_HOLD_MAX_NS (2 * MEDIA_TICK_NS)

// *t = the wake of the grid at `phase` at or before now: adding MEDIA_TICK_NS
// gives the next one, and after a thread was held off its core, it takes up
// the grid again from there
static inline void media_tick_align(struct timespec *t, int64_t phase)
{
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	int64_t n = ts_ns(&now) - phase;
	int64_t g = n - n % MEDIA_TICK_NS + phase;
	t->tv_sec = (time_t)(g / 1000000000);
	t->tv_nsec = (long)(g % 1000000000);
}

struct playout_live {
	struct shmblk_hdr hdr;
	struct milan_media_playout p;
};

struct playout {
	struct playout_cfg cfg;
	pthread_t thread;
	atomic_bool stop;
	atomic_int want;                // inputs that listen: the writer runs while any does
	atomic_bool running;            // the writer is placed on the media clock
	atomic_llong next;              // the next frame the writer takes
	_Atomic(struct audio_sink *) attach; // playout_attach's sink, set once
	atomic_llong drained;           // gPTP time the listener's last drain began, 0 for none (playout_drained)
	atomic_int err_ns;              // its presentation error at the last servo update
	atomic_llong latency_ns;        // measure_latency: the sink's latency at the last measurement,
	atomic_uint latency_skipped;    // the frames skipped for it,
	atomic_ullong latency_n;        // and the measurements so far (one a placement)
	int32_t *ring;                  // ring frames x channels
	unsigned ring_frames;           // a power of two: ahead_ns and the queue, and room
					// Diagnostic frame tags only: never consulted to decide audio output.
	atomic_llong *diag_tags;
	atomic_llong diag_first[MILAN_MEDIA_MAX_AAF];
	struct playout_live live;
};

int playout_start(struct playout *p, const struct playout_cfg *cfg);
void playout_stop(struct playout *p);
void playout_report(const struct playout *p, struct milan_media_playout *out);

// Hand `snk` to a playout started with none, from any one thread but its
// writer's: 0, or EBUSY if it has a sink (its own or an attached one). The
// playout owns it from then on as its own; whoever made it closes it after
// playout_stop.
int playout_attach(struct playout *p, struct audio_sink *snk);
// Whether the playout writes into a sink (its own, or an attached one).
bool playout_has_sink(struct playout *p);

// An input listens (+1) or no longer does (-1).
void playout_want(struct playout *p, int delta);

// The listener has written every PDU that was in its ring at gPTP time t (its
// drain began then): the writer takes no frame presented after t, for at most
// PLAYOUT_HOLD_MAX_NS (a listener held off its core). 0: no drain to wait for,
// as for a receive that is not held a tick (a packet socket's).
void playout_drained(struct playout *p, int64_t t);

// Write `frames` frames from frame f on: of each frame of `stride` samples,
// the first n into channels off..off+n-1. Returns the frames written: those the writer has taken, or
// will take within PLAYOUT_GUARD frames, are not, nor any past the ring
// (ahead_ns and more); -1
// while the writer is not placed.
long playout_write(struct playout *p, int64_t f, unsigned off, unsigned n, unsigned stride, const int32_t *samples,
		   unsigned frames);
// The same, and *from the first frame written: the frames written are
// *from .. *from + the count - 1, one run (none: *from is past the last).
long playout_write_span(struct playout *p, int64_t f, unsigned off, unsigned n, unsigned stride,
			const int32_t *samples, unsigned frames, int64_t *from);
// One stream channel played into one of the ring's channels: a row of an
// input's dynamic map. A stream channel may have several (Milan v1.2 5.3.10.1).
struct playout_route {
	uint8_t channel;                // of the stream
	uint8_t out;                    // of the ring, the USB host's capture channel
};
// The same, routed: of each frame of n samples, sample routes[r].channel into
// channel routes[r].out, for each of n_routes routes; channels no route names
// stay silent.
long playout_write_routed(struct playout *p, int64_t f, const struct playout_route *routes, unsigned n_routes,
			  unsigned n, const int32_t *samples, unsigned frames);

void playout_diag_bind(struct playout *p, unsigned path);
long playout_write_path(struct playout *p, unsigned path, int64_t f, const struct playout_route *routes,
			unsigned n_routes, unsigned n, const int32_t *samples, unsigned frames);
long playout_write_record(struct playout *p, unsigned path, int64_t f, const struct playout_route *routes,
			unsigned n_routes, unsigned n, const int32_t *samples, unsigned frames, struct media_trace_record *trace);
#endif // MILAN_PLAYOUT_H
