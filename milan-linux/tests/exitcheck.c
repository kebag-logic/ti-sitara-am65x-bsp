// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// exitcheck.c - a worker left running when milan-ctrld exits must not hold a
// pointer into the main thread's stack: once main returns, exit() runs its
// own frames there, and a worker that wakes then reads and writes them.
// Preloaded (LD_PRELOAD), it notes each thread's start argument; inside
// exit(), it reports on stderr every thread still running whose argument lies
// in the main thread's stack ([stack] in /proc/self/maps), one line each:
//
//   exitcheck: thread milan-usb-link still running at exit, its argument
//   0x7ffd... in the main thread's stack
//
// and nothing when there is none (run-netns-nvm-board.sh).
//
// build: cc -shared -fPIC -o exitcheck.so exitcheck.c -ldl -lpthread

#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>

#define THREADS 64

struct started {
	void *(*start)(void *);
	void *arg;
	atomic_int tid;                 // 0 until it runs
	atomic_bool running;
};
static struct started threads[THREADS];
static atomic_uint n_threads;
static uintptr_t stack_lo, stack_hi;

__attribute__((constructor)) static void find_stack(void)
{
	FILE *maps = fopen("/proc/self/maps", "r");
	if (maps == NULL) {
		return;
	}
	char line[512];
	while (fgets(line, sizeof line, maps) != NULL) {
		unsigned long lo, hi;
		if (strstr(line, "[stack]") != NULL && sscanf(line, "%lx-%lx", &lo, &hi) == 2) {
			stack_lo = lo;
			stack_hi = hi;
		}
	}
	fclose(maps);
}

static void *trampoline(void *p)
{
	struct started *s = p;
	atomic_store(&s->tid, gettid());
	atomic_store(&s->running, true);
	void *rc = s->start(s->arg);
	atomic_store(&s->running, false);
	return rc;
}

int pthread_create(pthread_t *t, const pthread_attr_t *attr, void *(*start)(void *), void *arg)
{
	static int (*real)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
	if (real == NULL) {
		real = (int (*)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *))
			dlsym(RTLD_NEXT, "pthread_create");
	}
	unsigned k = atomic_fetch_add(&n_threads, 1);
	if (k >= THREADS) {
		return real(t, attr, start, arg);
	}
	threads[k].start = start;
	threads[k].arg = arg;
	return real(t, attr, trampoline, &threads[k]);
}

__attribute__((destructor)) static void check_at_exit(void)
{
	unsigned n = atomic_load(&n_threads);
	for (unsigned k = 0; k < n && k < THREADS; ++k) {
		uintptr_t at = (uintptr_t)threads[k].arg;
		if (!atomic_load(&threads[k].running) || at < stack_lo || at >= stack_hi) {
			continue;
		}
		char path[64], name[32] = "?";
		snprintf(path, sizeof path, "/proc/self/task/%d/comm", atomic_load(&threads[k].tid));
		FILE *comm = fopen(path, "r");
		if (comm != NULL) {
			if (fgets(name, sizeof name, comm) != NULL) {
				name[strcspn(name, "\n")] = '\0';
			}
			fclose(comm);
		}
		fprintf(stderr, "exitcheck: thread %s still running at exit, its argument %p in the main thread's "
			"stack\n", name, threads[k].arg);
	}
}
