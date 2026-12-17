// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// pace.h - the wait before a late slot's PDUs, so they leave no sooner than
// the pace after the last slot's (talker.h; talker.c).
//
// The wait sleeps to PACE_SPIN_NS before its time, then spins. A wait spun
// whole holds the CPU for all of a catch-up, slot after slot, and the NAPI
// thread that takes the AF_XDP queue's descriptors can share that CPU below the
// talker's priority: no PDU posted would go until the catch-up ends, then all
// of them at once.
//
// The pace keeps a schedule: a slot's mark is the last mark plus the spacing
// when it waited, or the time it found when it had nothing to wait for. A wait
// that ends up to PACE_SHORT_NS late, or one the window below held longer (a
// sleep that overshot its spin), leaves the schedule where it was, so the
// catch-up still gains the pace every slot and its lag closes. A clock read's
// overshoot does not add up either (a spin's on a VM was 1.2 us, all of a pace
// of 10 Gb/s). Marking every late end instead kept every overshoot: with waits
// ending later than the pace, a catch-up's lag no longer closed. A wait that
// ends later than PACE_SHORT_NS (a thread preempted for 100 us) moves the mark
// to its end less PACE_SHORT_NS: that lag is kept, so the next gap is not cut.
//
// The next slot after a late end may then go sooner than the spacing after it,
// by that lateness up to PACE_SHORT_NS: no two slots' PDUs go closer than the
// spacing less PACE_SHORT_NS. The window bounds what the shortened gaps can add
// up to: a slot goes no
// sooner than PACE_WINDOW spacings less PACE_LATE_NS after the PDUs
// PACE_WINDOW slots before it actually could, so any ten slots span at least
// nine spacings less PACE_LATE_NS (at 1 Gb/s 1.014 ms: at most nine PDUs of a
// stream in any 1 ms).
#ifndef MILAN_PACE_H
#define MILAN_PACE_H

#include <stdint.h>

#define PACE_SPIN_NS 20000              // the last stretch of a wait, spun: about a sleep's own overshoot
#define PACE_SHORT_NS 20000             // a wait's lateness the schedule forgives: the most a gap falls short
#define PACE_LATE_NS 1000               // the window's allowance for a clock read's overshoot
#define PACE_WINDOW 9u                  // slots the window spans: ten slots at least nine spacings apart

struct pace {
	int64_t mark;                   // the last slot's time on the schedule (0: none yet)
	int64_t sent[PACE_WINDOW];      // when the last PACE_WINDOW slots' PDUs could go, the oldest at next
	unsigned next, count;
};

// Waits until `until` on the monotonic clock (milan_mono_ns): sleeps to
// PACE_SPIN_NS before it and spins the rest. Returns the time it ended, never
// before `until`.
int64_t pace_wait(int64_t until);

// A slot's wait: its PDUs go no sooner than `spacing` after the last slot's
// mark, nor sooner than PACE_WINDOW spacings less PACE_LATE_NS after when the
// PDUs PACE_WINDOW slots before could go. Returns when they can go. A spacing
// of 0 or less, or no slot before: no wait, the slot's mark is now. A skip or
// a rebase of the talker keeps it: the monotonic clock moves with neither.
int64_t pace_slot(struct pace *p, int64_t spacing);

#endif // MILAN_PACE_H
