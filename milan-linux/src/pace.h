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
// The next slot's pace counts from the mark the wait returns: its time when the
// wait ends on it, or within PACE_LATE_NS of it, so a clock read's overshoot
// does not add up and eat the pace (a spin's on a VM was 1.2 us, all of a pace
// of 10 Gb/s); the time it ended, less PACE_LATE_NS, when it ended later (a
// sleep that overshot its spin, a thread preempted, a wait already past), so a
// slot sent late does not take its lateness off the next one's spacing. Two
// slots are then at least the pace's spacing less PACE_LATE_NS apart, and ten
// at least nine times the spacing less PACE_LATE_NS.
#ifndef MILAN_PACE_H
#define MILAN_PACE_H

#include <stdint.h>

#define PACE_SPIN_NS 20000              // the last stretch of a wait, spun: about a sleep's own overshoot
#define PACE_LATE_NS 1000               // a wait ending this long past its time still marks its time

// Waits until earliest on the monotonic clock (milan_mono_ns), and returns the
// mark the next slot's pace counts from (above).
int64_t pace_wait(int64_t earliest);
// pace_wait() spun all the way, never slept: the talker's loop mode (talker.h cfg.loop), whose thread owns its core.
int64_t pace_spin(int64_t earliest);

#endif // MILAN_PACE_H
