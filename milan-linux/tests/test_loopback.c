// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loopback.c - the USB loopback (loopback.h) on a playout ring placed by
// hand, no writer thread: the talker's slots go in as talker.c hands them.
//
//   - the host's channels 1 and 2 land in the ring's loopback channels at
//     frame f + delay, bit for bit; no other channel is touched;
//   - nothing is written, and the playout is not wanted, before the host sends;
//   - frames the writer has taken are counted late, not written;
//   - the playout is let go after LOOPBACK_IDLE_SLOTS slots with no frame, and
//     wanted again on the next one; close lets it go;
//   - a loopback that does not fit the playout is refused;
//   - the tap ("Loopback 01", "Loopback 02" for the streams) gives, at slot f,
//     the samples the playout hands the host for frames f .. f + 5: host
//     channels 1 and 2 delay frames earlier, bit for bit; silence before them;
//   - when the host stops, the tap carries the frames still in the line, then
//     silence; a slot that does not follow the last one (a rebase) clears it,
//     so no stale frame comes out; a restart clears it too;
//   - the tap is as wide as the loopback, up to the model's two clusters.
//
// Built and run by make check. Exit 0 = pass, 1 = fail.

#include "loopback.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NET 32u                         // the network's channels, before the loopback's
#define LOOP 2u
#define CH (NET + LOOP)
#define RING 1024u
#define FPP 6u
#define DELAY 96                        // 2 ms

static int failures;

static void check(const char *what, int ok)
{
	printf("[%s] %s\n", ok ? "PASS" : "FAIL", what);
	failures += !ok;
}

static struct playout po;
static int32_t ring[RING * CH];

static void place(int64_t next)
{
	memset(&po, 0, sizeof po);
	memset(ring, 0, sizeof ring);
	po.cfg.channels = CH;
	po.cfg.guard_frames = 1;
	po.ring = ring;
	po.ring_frames = RING;
	atomic_store(&po.next, next);
	atomic_store(&po.running, true);
}

static int32_t *cell(int64_t g)
{
	return &ring[(size_t)((uint64_t)g & (RING - 1u)) * CH];
}

// a slot of the host's counting ramp: sample c of frame k is k * NET + c
static void slot(int32_t *usb, int64_t k)
{
	for (unsigned j = 0; j < FPP; ++j) {
		for (unsigned c = 0; c < NET; ++c) {
			usb[j * NET + c] = (int32_t)((uint32_t)(k + j) * NET + c);
		}
	}
}

static int ring_silent(void)
{
	for (size_t i = 0; i < sizeof ring / sizeof ring[0]; ++i) {
		if (ring[i] != 0) {
			return 0;
		}
	}
	return 1;
}

// the tap of slot f, as the talker reads it: right after the slot's frames went
// to the loopback, the playout's writer at frame f
static void tap_slot(struct loopback *l, int64_t f, const int32_t *usb, int32_t *tap)
{
	atomic_store(&po.next, f);
	l->hook.write(&l->hook, f, usb, FPP, NET);
	l->tap.read(&l->tap, f, tap, FPP);
}

// the slot's tap frames are the host's channels 1 and 2 of frames from host_f on,
// or silence (host_f < 0); and the ring's channels 33, 34 the host records for them
static int tap_is(const int32_t *tap, int64_t host_f, int64_t f, bool ring_too)
{
	int ok = 1;
	for (unsigned j = 0; j < FPP; ++j) {
		for (unsigned c = 0; c < LOOP; ++c) {
			int32_t want = host_f < 0 ? 0 : (int32_t)((uint32_t)(host_f + j) * NET + c);
			ok = ok && tap[j * LOOP + c] == want;
			if (ring_too) {
				ok = ok && cell(f + j)[NET + c] == tap[j * LOOP + c];
			}
		}
	}
	return ok;
}

static void tap_checks(void)
{
	struct loopback l;
	place(0);
	check("tap of a 1-channel loopback: 1 channel", loopback_init(&l, &po, 1, NET, DELAY) == 0 && l.tap.channels == 1);
	loopback_close(&l);
	check("tap of a 4-channel loopback: the model's 2", loopback_init(&l, &po, 4, NET - 2, DELAY) == 0 && l.tap.channels == 2);
	check("its delay line: the playout ring's frames", l.line != NULL && l.line_frames == RING);
	loopback_close(&l);

	place(0);
	loopback_init(&l, &po, LOOP, NET, DELAY);
	l.tap.restart(&l.tap);
	int32_t usb[FPP * NET], tap[FPP * LOOP];
	int64_t f = 6000, host = 50000;     // the slot, and the host's ramp frame it carries
	int before = 1, steady = 1;
	for (unsigned s = 0; s < 400; ++s, f += FPP, host += FPP) {
		slot(usb, host);
		tap_slot(&l, f, usb, tap);
		if (s < DELAY / FPP) {
			before = before && tap_is(tap, -1, f, false);
		} else {
			steady = steady && tap_is(tap, host - DELAY, f, true);
		}
	}
	check("tap: silence for the first delay frames", before);
	check("tap: host channels 1, 2 delay frames late, bit for bit, = what the host records on 33, 34", steady);

	int tail = 1, silent = 1;
	for (unsigned s = 0; s < 100; ++s, f += FPP, host += FPP) {
		tap_slot(&l, f, NULL, tap);
		if (s < DELAY / FPP) {
			tail = tail && tap_is(tap, host - DELAY, f, true);
		} else {
			silent = silent && tap_is(tap, -1, f, false);
		}
	}
	check("host stops: the frames in the line, then silence", tail && silent);
	check("host stops: idle, playout let go", atomic_load(&po.want) == 0);

	for (unsigned s = 0; s < 40; ++s, f += FPP, host += FPP) {
		slot(usb, host);
		tap_slot(&l, f, usb, tap);
	}
	// a late wake: the talker skips 3 slots (talker.c k_skip), the host's frames
	// carry on. The line keeps the 78 frames it holds past the skip, as the
	// playout's ring keeps them for channels 33 and 34; only the skipped 18
	// frames' places are silent
	const int64_t skip = 3 * FPP;
	f += skip;
	host += skip;
	int kept = 1, gap = 1, after = 1;
	for (unsigned s = 0; s < 40; ++s, f += FPP, host += FPP) {
		slot(usb, host);
		tap_slot(&l, f, usb, tap);
		if (s < (DELAY - skip) / FPP) {
			kept = kept && tap_is(tap, host - DELAY, f, true);
		} else if (s < DELAY / FPP) {
			gap = gap && tap_is(tap, -1, f, false);
		} else {
			after = after && tap_is(tap, host - DELAY, f, true);
		}
	}
	check("a late wake skipping 3 slots: the 78 frames in the line still come out, = channels 33, 34", kept);
	check("a late wake skipping 3 slots: silence for the 18 skipped frames alone", gap);
	check("a late wake skipping 3 slots: then the new frames, bit for bit", after);

	// the talker rebases: the slots jump ahead, the host's frames carry on
	f += 10000;
	int no_stale = 1, fresh = 1;
	for (unsigned s = 0; s < 40; ++s, f += FPP, host += FPP) {
		slot(usb, host);
		tap_slot(&l, f, usb, tap);
		if (s < DELAY / FPP) {
			no_stale = no_stale && tap_is(tap, -1, f, false);
		} else {
			fresh = fresh && tap_is(tap, host - DELAY, f, true);
		}
	}
	check("a rebase: silence for delay frames, no stale frame", no_stale);
	check("a rebase: then the new frames, bit for bit", fresh);

	l.tap.restart(&l.tap);
	slot(usb, host);
	tap_slot(&l, f, usb, tap);
	check("a restart clears the line", tap_is(tap, -1, f, false));
	loopback_close(&l);
}

// The playout is held while anything the host sent is still in the line, and
// the tap gives only what the playout wrote: frames it refused (late, or before
// it is placed) are silence on the tap as on channels 33 and 34
static void drain_checks(void)
{
	struct loopback l;
	int32_t usb[FPP * NET], tap[FPP * LOOP];

	// a delay past the idle time (510 frames, 10.6 ms): one slot, then silence
	enum { LONG = 510 };
	place(0);
	check("a 510-frame loopback fits a 1024-frame ring", loopback_init(&l, &po, LOOP, NET, LONG) == 0);
	l.tap.restart(&l.tap);
	int64_t f = 3000;
	slot(usb, 70000);
	tap_slot(&l, f, usb, tap);
	int held = 1, heard = 0, let_go = 0;
	for (unsigned s = 1; s < 200; ++s) {
		f += FPP;
		tap_slot(&l, f, NULL, tap);
		bool sound = !tap_is(tap, -1, f, false);
		heard += sound;
		if (sound) {
			held = held && atomic_load(&po.want) == 1;
		}
		let_go = let_go || atomic_load(&po.want) == 0;
	}
	check("510-frame delay: the host's slot comes out of the tap", heard > 0);
	check("510-frame delay: the playout held until it has", held);
	check("510-frame delay: then let go", let_go && atomic_load(&po.want) == 0);
	loopback_close(&l);

	// the playout refuses a slot's first 4 frames (its writer past them)
	place(0);
	loopback_init(&l, &po, LOOP, NET, DELAY);
	l.tap.restart(&l.tap);
	f = 6000;
	int64_t host = 90000, late = -1;
	for (unsigned s = 0; s < 40; ++s, f += FPP, host += FPP) {
		slot(usb, host);
		if (s == 10) {
			atomic_store(&po.next, f + DELAY + 3);
			l.hook.write(&l.hook, f, usb, FPP, NET);
			l.tap.read(&l.tap, f, tap, FPP);
			late = f;
		} else {
			tap_slot(&l, f, usb, tap);
		}
		if (late >= 0 && f == late + DELAY) {
			int ok = 1;
			for (unsigned j = 0; j < FPP; ++j) {
				for (unsigned c = 0; c < LOOP; ++c) {
					int32_t want = j < 4 ? 0 : (int32_t)((uint32_t)(host - DELAY + j) * NET + c);
					ok = ok && tap[j * LOOP + c] == want;
					if (j >= 4) {
						ok = ok && cell(f + j)[NET + c] == want;
					}
				}
			}
			check("4 frames the playout refused: silence on the tap, the 2 it wrote = channels 33, 34", ok);
		}
	}
	loopback_close(&l);

	// the playout not placed yet: it writes nothing, the tap gives silence
	place(0);
	atomic_store(&po.running, false);
	loopback_init(&l, &po, LOOP, NET, DELAY);
	l.tap.restart(&l.tap);
	f = 6000;
	int quiet = 1;
	for (unsigned s = 0; s < 40; ++s, f += FPP) {
		slot(usb, 5000 + s * FPP);
		tap_slot(&l, f, usb, tap);
		quiet = quiet && tap_is(tap, -1, f, false);
	}
	check("playout not placed: the tap silent, as channels 33, 34", quiet);
	loopback_close(&l);
}

int main(void)
{
	struct loopback l;
	place(0);
	check("refused: no channel", loopback_init(&l, &po, 0, NET, DELAY) == EINVAL);
	check("refused: past the playout's channels", loopback_init(&l, &po, 3, NET, DELAY) == EINVAL);
	check("refused: within the writer's guard", loopback_init(&l, &po, LOOP, NET, 1) == EINVAL);
	check("refused: half the ring ahead", loopback_init(&l, &po, LOOP, NET, RING / 2) == EINVAL);
	check("accepted: 2 channels after 32, 2 ms ahead", loopback_init(&l, &po, LOOP, NET, DELAY) == 0);

	int32_t usb[FPP * NET];
	int64_t f = 600;
	for (unsigned s = 0; s < 10; ++s, f += FPP) {
		l.hook.write(&l.hook, f, NULL, FPP, NET);
	}
	check("before the host sends: silence, playout not wanted", ring_silent() && atomic_load(&po.want) == 0);

	slot(usb, 1000);
	l.hook.write(&l.hook, f, usb, FPP, NET);
	int ok = atomic_load(&po.want) == 1;
	for (unsigned j = 0; j < FPP; ++j) {
		int32_t *c = cell(f + DELAY + j);
		ok = ok && c[NET] == (int32_t)((1000u + j) * NET) && c[NET + 1] == (int32_t)((1000u + j) * NET + 1);
		for (unsigned k = 0; k < NET; ++k) {
			ok = ok && c[k] == 0;
		}
	}
	check("host channels 1, 2 at f + delay in channels 33, 34, bit for bit; wanted", ok);
	int others = 1;
	for (int64_t g = 0; g < RING; ++g) {
		if (g >= f + DELAY && g < f + DELAY + FPP) {
			continue;
		}
		others = others && cell(g)[NET] == 0 && cell(g)[NET + 1] == 0;
	}
	check("no other frame written", others);

	struct loopback_counts n;
	loopback_report(&l, &n);
	check("counted: 6 frames, none late, active", n.frames == FPP && n.late == 0 && n.active);

	// the writer is past the slot's first 4 frames
	atomic_store(&po.next, f + FPP + DELAY + 3);
	slot(usb, 1006);
	l.hook.write(&l.hook, f + FPP, usb, FPP, NET);
	loopback_report(&l, &n);
	check("frames the writer took: 4 late, 2 written", n.frames == FPP + 2 && n.late == 4);
	check("the 2 written in place", cell(f + FPP + DELAY + 5)[NET] == (int32_t)(1011u * NET));

	for (unsigned s = 1; s < LOOPBACK_IDLE_SLOTS; ++s) {
		l.hook.write(&l.hook, f, NULL, FPP, NET);
	}
	check("79 slots without a frame: still wanted", atomic_load(&po.want) == 1);
	l.hook.write(&l.hook, f, NULL, FPP, NET);
	loopback_report(&l, &n);
	check("the 80th: playout let go, idle", atomic_load(&po.want) == 0 && !n.active);
	for (unsigned s = 0; s < 200; ++s) {
		l.hook.write(&l.hook, f, NULL, FPP, NET);
	}
	check("idle stays let go", atomic_load(&po.want) == 0);

	slot(usb, 2000);
	l.hook.write(&l.hook, f + 60, usb, FPP, NET);
	check("the host sends again: wanted", atomic_load(&po.want) == 1);
	loopback_close(&l);
	check("close lets it go", atomic_load(&po.want) == 0);

	place(0);
	atomic_store(&po.running, false);
	loopback_init(&l, &po, LOOP, NET, DELAY);
	l.hook.write(&l.hook, 6, usb, FPP, NET);
	loopback_report(&l, &n);
	check("playout not placed yet: nothing written, nothing late", ring_silent() && n.frames == 0 && n.late == 0);
	loopback_close(&l);

	tap_checks();
	drain_checks();

	printf("test_loopback: %s\n", failures ? "FAIL" : "all passed");
	return failures ? 1 : 0;
}
