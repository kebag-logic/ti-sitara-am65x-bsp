// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// talker_fifo.h - when the talker takes a PDU's frames from the UAC2 gadget,
// and when it sends silence instead (talker.c).
//
// The host's frames wait in the gadget's buffer. A stream starts once `target`
// frames wait, then takes `fpp` frames each slot; the level servo holds the
// buffer at its target.
//
//   - IDLE: the host is not sending. Silence.
//   - PRIMING: frames arrive, fewer than `target` wait. Silence.
//   - RUNNING: each slot takes fpp frames.
//
// A running stream whose buffer runs dry primes again. One gap in the host's
// frames then costs one run of silent PDUs, and the stream resumes on its full
// cushion.
//
// Those silent PDUs are underruns: frames missing from a running stream. A
// host that stops looks the same until `idle_slots` pass without a frame.
//
// So the count waits. Frames arriving again add the dry spell to the
// underruns; the host's stop drops it. A start and a stop count none.

#ifndef MILAN_TALKER_FIFO_H
#define MILAN_TALKER_FIFO_H

#include <stdbool.h>
#include <stdint.h>

enum tfifo_state { TFIFO_IDLE, TFIFO_PRIMING, TFIFO_RUNNING };

// What the slot does.
enum tfifo_action {
	TFIFO_SILENCE,                  // send silence
	TFIFO_TAKE,                     // take fpp frames and send them
	TFIFO_STOPPED,                  // the host stopped: drop what it left, send silence
};

struct tfifo {
	enum tfifo_state state;
	unsigned target;                // frames that wait before a stream starts or resumes
	unsigned fpp;                   // frames per PDU
	unsigned idle_slots;            // slots with no new frame: the host stopped
	unsigned empty;                 // slots in a row with no new frame
	uint64_t seen_total;            // frames the host had delivered at the last slot
	bool resuming;                  // PRIMING after a dry spell of a running stream
	uint64_t dry;                   // that spell's silent PDUs, not yet counted
	uint64_t underruns;             // silent PDUs of a running stream
};

// `running`: the buffer already holds `target` frames, so the first slot takes.
void tfifo_init(struct tfifo *f, unsigned target, unsigned fpp, unsigned idle_slots, bool running);

// One slot. `total`: every frame the host has delivered, those taken and
// those waiting; `level`: those waiting.
enum tfifo_action tfifo_slot(struct tfifo *f, uint64_t total, long level);

// A take that returned fewer than fpp frames: the slot went out silent.
void tfifo_short(struct tfifo *f);

#endif // MILAN_TALKER_FIFO_H
