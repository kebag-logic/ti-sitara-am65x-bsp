// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// identify_button.c - the identify key's debounce: a press counts once it has
// held 50 ms; a release, a repeat and the records before a resync do not.

#include "identify.h"

#include <string.h>

// The boards' identify keys, by evdev device name (IDENTIFY.md)
static const struct identify_source sources[] = {
	// PocketBeagle 2 USER button, gpio-keys in the Ethernet Cap tree
	{"pb2-identify", KEY_PROG1},
	// TPS65219 PMIC push button (drivers/input/misc/tps65219-pwrbutton.c).
	// Not the SK-AM62B-P1's SW5: that board has no identify key (-B none)
	{"tps65219-pwrbutton", KEY_POWER},
};

const struct identify_source *identify_source_find(const char *name)
{
	for (size_t k = 0; k < sizeof sources / sizeof sources[0]; ++k) {
		if (strcmp(sources[k].name, name) == 0) {
			return &sources[k];
		}
	}
	return NULL;
}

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
	if (!b->dropping && e->type == EV_KEY && e->code == b->code && (e->value == 0 || e->value == 1) &&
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
