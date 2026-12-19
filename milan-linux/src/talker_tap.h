// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// talker_tap.h - a source of the talker's slots besides the USB channels
// (talker.h), on its own so that what feeds one (the loopback's line, which
// the listener writes) needs nothing else of the talker.

#ifndef MILAN_TALKER_TAP_H
#define MILAN_TALKER_TAP_H

#include <stdbool.h>
#include <stdint.h>

struct milan_dp;

// Clusters past a STREAM_PORT_OUTPUT's run: sources of the talker's slots
// besides the USB channels. Read once a slot while the talker runs, on the
// talker's thread, so read() never waits.
struct talker_tap {
	unsigned channels;
	// Where its clusters are. 0: right after the taps before it (the first
	// tap's right after the run). n: its first cluster is the port's n-th from
	// the last, the port's count as milan-ctrld publishes it (datapath.h
	// milan_dp_out_map clusters), so the model numbers it whatever taps come
	// before: a cluster between them that no tap feeds (Jack In with no
	// capture) is silent, and a model without room for it gives it none.
	unsigned from_end;
	// Its clusters are on every STREAM_PORT_OUTPUT, the same channels behind
	// each (the loopback's); otherwise on port tap_port alone.
	bool all_ports;
	// Frames of media clock frames f .. f + frames - 1, `channels` wide,
	// interleaved; silence where it has none.
	void (*read)(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames);
	// The talker starts its slots again (after none of its outputs streamed).
	void (*restart)(struct talker_tap *t);
	// The talker's snapshot of the datapath block it routes its next slots by
	// (after every read of the block); NULL for a tap that needs none.
	void (*follow)(struct talker_tap *t, const struct milan_dp *dp);
	// Set by the talker before each read(): how many frames late its slot is
	// at that read, and whether slots were skipped before this one. A tap with
	// a source on its own clock (the microphone) holds more frames by that
	// much: they are not an excess (talker.c, as for the USB channels).
	long late;
	bool skipped;
};
#endif // MILAN_TALKER_TAP_H
