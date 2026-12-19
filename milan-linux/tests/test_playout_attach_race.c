// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_playout_attach_race.c - test_playout_attach's handover on real threads,
// built with ThreadSanitizer (make check-playout-attach-race): the playout's
// writer thread, a listener thread routing six stereo frames at next + 84 in a
// loop, and this thread attaching a simulated sink to the playout started
// without one, ITERATIONS times. Required: no data race reported (TSan exits
// 66 on one), and each attach taken up (the playout running with its sink).
//
// The listener's routing and the writer's take are ordered by seq_cst fences
// on `next`: the writer claims a chunk (stores `next` past it), fences, then
// reads its cells; an input writes its cells, fences, then loads `next` again,
// and the cells the writer claimed meanwhile count late and are cleared
// (playout.c's take and the inputs' write). ThreadSanitizer does not model
// those fences: after each
// write the listener adds 0 to `want`, a release the writer acquires at its
// next tick, so that the order they keep shows to it. What it still reports
// is a write overlapping the writer's clear of the ring, as at a placement
// while an input's write it had admitted still copies.

#define _GNU_SOURCE
#include "playout.h"

#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#define ITERATIONS 40

static atomic_bool done;
static atomic_ulong refused, admitted;

static void *listener(void *arg)
{
	struct playout *p = arg;
	static const struct playout_route routes[2] = {{.channel = 0, .out = 0}, {.channel = 1, .out = 1}};
	int32_t samples[6 * 2];
	for (unsigned k = 0; k < 12; ++k) {
		samples[k] = 0x5a000000 + (int32_t)k;
	}
	while (!atomic_load(&done)) {
		int64_t next = atomic_load(&p->next);
		long w = playout_write_routed(p, next + 84, routes, 2, 2, samples, 6);
		atomic_fetch_add(w < 0 ? &refused : &admitted, 1);
		atomic_fetch_add(&p->want, 0);
	}
	return NULL;
}

static void pause_ms(long ms)
{
	struct timespec t = {.tv_sec = 0, .tv_nsec = ms * 1000000L};
	nanosleep(&t, NULL);
}

int main(void)
{
	static struct media_clock mclock;
	media_clock_init(&mclock);
	static struct gptp_time clk = {.phc_fd = -1};
	unsigned taken = 0;
	for (unsigned i = 0; i < ITERATIONS; ++i) {
		static struct playout p;
		struct playout_cfg cfg = {.channels = 2, .queue_ns = 4000000, .clk = &clk, .mc = &mclock, .cpu = -1};
		if (playout_start(&p, &cfg) != 0) {
			printf("[FAIL] playout_start\n");
			return 1;
		}
		playout_want(&p, 1);
		atomic_store(&done, false);
		pthread_t t;
		pthread_create(&t, NULL, listener, &p);
		pause_ms(10);
		struct audio_sink *snk = audio_sim_sink_open(2, 48000, 0.0, NULL);
		(void)playout_attach(&p, snk);
		for (unsigned k = 0; k < 200 && !atomic_load(&p.running); ++k) {
			pause_ms(1);
		}
		taken += atomic_load(&p.running);
		pause_ms(5);
		atomic_store(&done, true);
		pthread_join(t, NULL);
		playout_stop(&p);
		snk->close(snk);
	}
	printf("[%s] each attach taken up: %u of %u; writes refused %lu, admitted %lu\n",
	       taken == ITERATIONS ? "PASS" : "FAIL", taken, ITERATIONS, atomic_load(&refused), atomic_load(&admitted));
	printf("test_playout_attach_race: %s (a data race, if any, is ThreadSanitizer's report above, exit 66)\n",
	       taken == ITERATIONS ? "no failed check" : "FAIL");
	return taken == ITERATIONS ? 0 : 1;
}
