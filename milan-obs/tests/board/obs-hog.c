/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 * obs-hog <cpu> <fifo-prio> <ms>: the synthetic stall. Pins itself to <cpu>,
 * takes SCHED_FIFO <fifo-prio> and spins for <ms>; prints its tid and the
 * CLOCK_MONOTONIC span it held the core. Board-check helper, not installed. */
#define _GNU_SOURCE
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static double now(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec + ts.tv_nsec * 1e-9;
}

int main(int argc, char **argv)
{
	cpu_set_t set;
	struct sched_param sp;
	double t0, t1, ms;

	if (argc != 4)
		return fprintf(stderr, "usage: obs-hog <cpu> <fifo-prio> <ms>\n"), 2;
	CPU_ZERO(&set);
	CPU_SET(atoi(argv[1]), &set);
	sp.sched_priority = atoi(argv[2]);
	ms = atof(argv[3]);
	if (sched_setaffinity(0, sizeof set, &set) || sched_setscheduler(0, SCHED_FIFO, &sp))
		return perror("obs-hog"), 1;
	t0 = now();
	while ((t1 = now()) - t0 < ms / 1e3)
		;
	printf("obs-hog tid %d cpu %s FIFO %s held %.6f..%.6f (%.1f ms)\n", gettid(), argv[1], argv[2],
	       t0, t1, (t1 - t0) * 1e3);
	return 0;
}
