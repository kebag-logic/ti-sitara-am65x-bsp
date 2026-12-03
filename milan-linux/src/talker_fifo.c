// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// talker_fifo.c - see talker_fifo.h.

#include "talker_fifo.h"

void tfifo_init(struct tfifo *f, unsigned target, unsigned fpp, unsigned idle_slots, bool running)
{
	*f = (struct tfifo){
		.state = running ? TFIFO_RUNNING : TFIFO_IDLE,
		.target = target,
		.fpp = fpp,
		.idle_slots = idle_slots,
	};
}

enum tfifo_action tfifo_slot(struct tfifo *f, uint64_t total, long level)
{
	f->empty = total == f->seen_total ? f->empty + 1 : 0;
	f->seen_total = total;
	if (level < 0) {
		level = 0;
	}

	if (f->state == TFIFO_IDLE) {
		if (f->empty > 0 || level == 0) {
			return TFIFO_SILENCE;
		}
		f->state = TFIFO_PRIMING;
		f->resuming = false;
	}
	if (f->state == TFIFO_PRIMING) {
		if (level >= (long)f->target) {
			// the slot that completes the cushion takes from it
			f->state = TFIFO_RUNNING;
			f->underruns += f->dry;
			f->dry = 0;
		} else if (f->empty >= f->idle_slots) {
			// the host stopped: the dry spell was its stop, not a gap
			f->state = TFIFO_IDLE;
			f->dry = 0;
			return TFIFO_STOPPED;
		} else {
			if (f->resuming) {
				f->dry++;
			}
			return TFIFO_SILENCE;
		}
	}
	if (level >= (long)f->fpp) {
		return TFIFO_TAKE;
	}
	if (f->empty >= f->idle_slots) {
		f->state = TFIFO_IDLE;
		return TFIFO_STOPPED;
	}
	// dry: prime again, and count the silence once frames arrive again
	f->state = TFIFO_PRIMING;
	f->resuming = true;
	f->dry = 1;
	return TFIFO_SILENCE;
}

void tfifo_short(struct tfifo *f)
{
	f->underruns++;
}
