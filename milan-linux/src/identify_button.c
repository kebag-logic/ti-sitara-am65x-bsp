// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// identify_button.c - the USER key's debounce: a press counts once it has
// held 50 ms; a release, a repeat and the records before a resync do not.

#include "identify.h"

void identify_button_event(struct identify_button *b, const struct input_event *e, uint64_t now)
{
	if (e->type == EV_SYN && e->code == SYN_DROPPED) {
		b->dropping = true;
		return;
	}
	// a record from before the last open or resync: key_state() has its outcome
	if (now < b->since) {
		return;
	}
	// value 2 is a repeat
	if (!b->dropping && e->type == EV_KEY && e->code == KEY_PROG1 && (e->value == 0 || e->value == 1) &&
	    b->raw != (e->value != 0)) {
		b->raw = e->value != 0;
		b->since = now;
	}
}

bool identify_button_tick(struct identify_button *b, uint64_t now)
{
	if (b->dropping || b->stable == b->raw || now < b->since || now - b->since < IDENTIFY_DEBOUNCE_MS) {
		return false;
	}
	b->stable = b->raw;
	return b->stable;
}
