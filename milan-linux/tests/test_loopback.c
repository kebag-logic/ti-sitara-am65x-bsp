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
//   - a loopback that does not fit the playout is refused.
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

	printf("test_loopback: %s\n", failures ? "FAIL" : "all passed");
	return failures ? 1 : 0;
}
