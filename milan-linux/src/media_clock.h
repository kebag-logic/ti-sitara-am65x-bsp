// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// media_clock.h - the board's media clock: CLOCK_DOMAIN 0 and the CLOCK_SOURCE
// it follows (Milan v1.2 5.3.11.1, 7.2.2; IEEE 1722.1-2021 7.2.9, 7.4.23).
//
// The media clock is a timeline of 48 kHz frames: frame f is at gPTP time
// time_of(f). Every stream runs on it. The talker takes six frames of the USB
// host each slot, frame f's slot at time_of(f), and stamps it time_of(f) +
// PTO; its CRF output marks every 96th frame. The playout presents frame f to
// the USB host at time_of(f), and an input's PDU stamped T lands at frame
// frame_at(T). Through the talker's level servo and the playout's pitch servo,
// the USB host's two directions run at it too.
//
// CLOCK_SOURCE 0, INTERNAL, is gPTP time's own 48 kHz: time_of(f) =
// (f - origin) x 1e9 / 48 000 ns, exactly, so the talker's slots are on the
// absolute 125 us grid. Source 1 is the CRF input's media clock, 2 + k the AAF
// input k's: the clock their talker's timestamps carry. Following one, frame f
// is the input's sample at the timeline's anchor plus f - anchor_f, at the
// period the input's current run shows.
//
// An input's receive path publishes its clock as a reference (media_ref): the
// latest point of its current run, a gPTP time and the samples since the
// run's first point, and whether it is locked to the run. A run ends at
// anything that breaks the clock's continuity: a media clock restart (mr), a
// stamp off the grid or the frame, an interruption, a new binding.
//
// One writer, milan-mediad's main loop, moves the timeline every 100 ms
// (media_clock_follow). Following the same run, it re-anchors on the run's
// latest point at the run's mean period, a move of nanoseconds. While the
// reference is not locked, the timeline holds over at the last period and
// reports itself unlocked. A new run, or another CLOCK_SOURCE, is a new epoch:
// a media clock restart, which the talker's streams mark by toggling mr (IEEE
// 1722-2016 4.4.4.3). So is a reference lost for MEDIA_CLOCK_LOSS_NS, longer
// than an input's new run takes to be followed (an mr toggled on it: its lock,
// MIN_RUN_SAMPLES and a follow period, about 300 ms): the holdover is
// then a media clock of the board's own, once, and the reference's return is
// another restart (Milan v1.2 Table 5.6, IEEE 1722-2016 4.4.4.3: a stopped or
// unbound clock source and its return are marked alike). The new anchor keeps
// the frame numbering and puts the frame LEAD ahead within half a frame of
// where it was, so the streams run on and the playout stays placed.

#ifndef MILAN_MEDIA_CLOCK_H
#define MILAN_MEDIA_CLOCK_H

#include <stdbool.h>
#include <stdint.h>

#include "shmblk.h"

#define MEDIA_CLOCK_RATE 48000          // the media clock's nominal rate, Hz
#define MEDIA_CLOCK_INTERNAL 0u         // CLOCK_SOURCE 0
#define MEDIA_CLOCK_CRF 1u              // CLOCK_SOURCE 1: the CRF input
#define MEDIA_CLOCK_AAF0 2u             // CLOCK_SOURCE 2 + k: AAF input k
#define MEDIA_CLOCK_LEAD_NS 250000      // a new anchor's frame is this far ahead
#define MEDIA_CLOCK_SLOT_FRAMES 6       // the talker's slot, class A at 48 kHz
#define MEDIA_CLOCK_LOSS_NS 500000000   // a reference lost this long: the holdover is a restart

// One input's media clock as its receive path tracks it: written by that path
// alone, read by the timeline's writer, under shmblk.h's sequence counter.
struct media_ref {
	struct shmblk_hdr hdr;
	uint32_t run;                   // counts runs; 0 before the first
	bool locked;                    // the path holds the run (its MEDIA_LOCKED)
	int64_t first_ts;               // the run's first point, gPTP ns
	int64_t last_ts;                // its latest point, gPTP ns
	uint64_t samples;               // samples from the first point to the latest
};

// The receive path's side: a point of its clock `samples` after the run's
// first point. new_run starts a run at this point (samples 0).
void media_ref_point(struct media_ref *r, bool new_run, bool locked, int64_t ts, uint64_t samples);
// The path lost the clock (an interruption, an unbinding): the run ends.
void media_ref_unlock(struct media_ref *r);
bool media_ref_read(const struct media_ref *r, struct media_ref *copy);

// An AAF input's clock from its PDUs' stamps, each the presentation time of
// its first sample, as crf_rx.c tracks a CRF input's: the run goes on while
// each stamp lies within MEDIA_TRACK_TOL_NS, plus 1 000 ppm of the interval,
// of the last one plus its PDUs' samples at the nominal period, the PDUs
// counted by sequence_num, or across a sequence_num gap by the stamps. It is
// locked after MEDIA_TRACK_LOCK_STEPS such steps.
#define MEDIA_TRACK_TOL_NS 1000
#define MEDIA_TRACK_LOCK_STEPS 25u
struct media_track {
	bool have;                      // a last stamp to step from
	uint8_t seq;                    // its PDU's sequence_num
	int64_t ts;                     // that stamp
	uint64_t samples;               // samples from the run's first stamp to it
	unsigned steps;
};
// One timed PDU of the input: sequence_num seq, its first sample presented at
// ts, `frames` samples a PDU; restart for a toggled mr (a media clock restart).
void media_track_pdu(struct media_track *t, struct media_ref *r, bool restart, uint8_t seq, int64_t ts,
		     unsigned frames);
// The input stopped (interrupted, unbound, a stamp not to steer by): the run ends.
void media_track_end(struct media_track *t, struct media_ref *r);

// The timeline, as its readers take it.
struct media_clock {
	struct shmblk_hdr hdr;
	uint32_t epoch;                 // counts anchors; a new one is a media clock restart
	uint16_t source;                // the CLOCK_SOURCE set
	uint8_t following;              // 1: anchored to an input, 0: INTERNAL's grid
	uint8_t locked;                 // INTERNAL, or the input's reference locked
	int64_t origin;                 // INTERNAL: frame origin at gPTP 0, a multiple of six
	int64_t anchor_f;               // following: frame anchor_f is the input's sample anchor_p
	int64_t anchor_ts;              // at this gPTP time
	int64_t anchor_p;
	double period_ns;               // following: ns a frame
	uint32_t run;                   // following: the reference's run
	uint16_t ref_source;            // following: the CLOCK_SOURCE of that reference
	uint8_t lost;                   // following: the reference was lost at lost_at, and that is not a restart yet
	uint8_t pad;
	uint64_t restarts;              // epochs after the first
	int64_t lost_at;                // gPTP ns
};

// The writer's side: INTERNAL, origin 0, epoch 0.
void media_clock_init(struct media_clock *mc);
// Follow `source`, whose reference is `ref` (NULL for INTERNAL, or for an
// input that has no receive path), at gPTP time `now`.
void media_clock_follow(struct media_clock *mc, unsigned source, const struct media_ref *ref, int64_t now);

// The readers' side. Each reader keeps its own view, media_clock_init's
// (INTERNAL) at first: media_clock_read refreshes it from the timeline, and
// leaves it as it was while the writer is mid-update.
void media_clock_read(const struct media_clock *mc, struct media_clock *view);
int64_t media_clock_time_of(const struct media_clock *v, int64_t f);
int64_t media_clock_frame_at(const struct media_clock *v, int64_t t);
// Whether frame f starts one of the media clock's 96-frame CRF events.
bool media_clock_crf_event(const struct media_clock *v, int64_t f);
// The media clock against gPTP, in ppb (a faster clock is positive): 0 on INTERNAL.
int64_t media_clock_rate_ppb(const struct media_clock *v);

#endif // MILAN_MEDIA_CLOCK_H
