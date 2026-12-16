// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// identify.h - the USER button's Identify (identify.c, IDENTIFY.md). The
// worker thread alone reads the evdev device and writes the LED; the control
// loop alone touches AECP, through identify_service().

#ifndef MILAN_IDENTIFY_H
#define MILAN_IDENTIFY_H

#include <linux/input.h>
#include <stdbool.h>
#include <stdint.h>

struct aecp;

// The identify key's evdev device, by its name, and the key it reports
// (IDENTIFY.md): the board's device tree decides which one exists
struct identify_source {
	const char *name;               // EVIOCGNAME
	uint16_t code;                  // the EV_KEY code a press reports
};

// The source named `name`: "pb2-identify" (the PocketBeagle 2 USER button,
// gpio-keys, KEY_PROG1) or "tps65219-pwrbutton" (a TPS65219 PMIC's push
// button, KEY_POWER). NULL for any other name.
const struct identify_source *identify_source_find(const char *name);

// The identify key through its debounce (identify_button.c)
struct identify_button {
	uint16_t code;                  // the key read, the source's code; others are ignored
	bool raw;                       // the key's last reported state
	bool stable;                    // its state once held IDENTIFY_DEBOUNCE_MS
	bool dropping;                  // the device dropped records: ignore them until a resync
	uint64_t since;                 // when raw last changed, or the resync, in CLOCK_MONOTONIC ms
};

#define IDENTIFY_DEBOUNCE_MS 50u

// Take one evdev record stamped `now` (ms). A repeat changes nothing.
void identify_button_event(struct identify_button *b, const struct input_event *e, uint64_t now);
// True once, when a press has held IDENTIFY_DEBOUNCE_MS by `now` (ms). A
// release, however long the press, is no action.
bool identify_button_tick(struct identify_button *b, uint64_t now);

// Start the worker on CPU 0 at SCHED_OTHER: `input` is "auto" or an evdev
// path, or "none" (no key: the LED alone), `source` the device and key read there (identify_source_find), `led`
// "auto" (the device-tree's leds/led-3) or an LED's sysfs directory. 0, or -1
// with errno.
int identify_start(const char *input, const struct identify_source *source, const char *led);
// From the control loop, each turn: toggle IDENTIFY for a press (the AECP
// core notifies every registered controller), and pass IDENTIFY to the LED
void identify_service(struct aecp *a, uint16_t index);
// Stop the worker; the LED gets its own trigger back
void identify_stop(void);
// Tell the worker to stop, without waiting: it ends within its POLL_MS round,
// or as soon as CPU 0 runs it
void identify_request_stop(void);
// identify_stop, waiting at most budget_ms (the worker detached either way):
// 0 when the worker ended;
// -ETIMEDOUT when it did not, and it goes on until the process exits (the LED
// may keep the identify trigger)
int identify_stop_within(unsigned budget_ms);

#endif // MILAN_IDENTIFY_H
