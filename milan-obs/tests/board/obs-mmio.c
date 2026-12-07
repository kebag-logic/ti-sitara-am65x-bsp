/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 * obs-mmio <cpu> <phys-addr> <count> <label>: the latency of one 32-bit read
 * of a device register from an A53, the path the PRU's sampling shares (GIC
 * distributor, DWC3 core). Pins itself to <cpu>, maps the page through
 * /dev/mem O_SYNC, and times each read with the generic timer (CNTVCT, 5 ns
 * at 200 MHz), between ISBs. Prints p50/p99/p99.9/max in ns. Board-check
 * helper, not installed; run it with the observer off and on.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#if defined(__aarch64__)
static inline uint64_t ticks(void)
{
	uint64_t v;

	__asm__ volatile("isb; mrs %0, cntvct_el0; isb" : "=r"(v) : : "memory");
	return v;
}

static uint64_t tick_hz(void)
{
	uint64_t v;

	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v));
	return v;
}
#else /* host builds, for the compile check only */
static inline uint64_t ticks(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
	return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}

static uint64_t tick_hz(void)
{
	return 1000000000u;
}
#endif

static int cmp(const void *a, const void *b)
{
	uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b;

	return (x > y) - (x < y);
}

int main(int argc, char **argv)
{
	unsigned long addr, n, i;
	long pg = sysconf(_SC_PAGESIZE);
	volatile uint32_t *reg;
	uint32_t *dt, v = 0;
	double ns;
	cpu_set_t set;
	void *map;
	int fd;

	if (argc != 5)
		return fprintf(stderr, "usage: obs-mmio <cpu> <phys-addr> <count> <label>\n"), 2;
	addr = strtoul(argv[2], NULL, 0);
	n = strtoul(argv[3], NULL, 0);
	if ((addr & 3) || n == 0)
		return fprintf(stderr, "obs-mmio: aligned address and a count, please\n"), 2;
	CPU_ZERO(&set);
	CPU_SET(atoi(argv[1]), &set);
	if (sched_setaffinity(0, sizeof set, &set))
		return perror("obs-mmio: affinity"), 1;
	dt = malloc(n * sizeof *dt);
	fd = open("/dev/mem", O_RDONLY | O_SYNC);
	if (!dt || fd < 0)
		return perror("obs-mmio"), 1;
	map = mmap(NULL, (size_t)pg, PROT_READ, MAP_SHARED, fd,
		   (off_t)(addr & ~(unsigned long)(pg - 1)));
	if (map == MAP_FAILED)
		return perror("obs-mmio: mmap"), 1;
	reg = (volatile uint32_t *)((char *)map + (addr & (unsigned long)(pg - 1)));
	for (i = 0; i < n; ++i) {
		uint64_t t0 = ticks();

		v = *reg;
		dt[i] = (uint32_t)(ticks() - t0);
	}
	qsort(dt, n, sizeof *dt, cmp);
	ns = 1e9 / (double)tick_hz();
	printf("[%s] mmio 0x%08lx cpu%s n=%lu ns p50=%.0f p99=%.0f p999=%.0f max=%.0f (last 0x%08x)\n",
	       argv[4], addr, argv[1], n, dt[n / 2] * ns, dt[n * 99 / 100] * ns,
	       dt[n * 999 / 1000] * ns, dt[n - 1] * ns, v);
	munmap(map, (size_t)pg);
	close(fd);
	free(dt);
	return 0;
}
