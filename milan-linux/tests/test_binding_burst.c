// SPDX-License-Identifier: Apache-2.0
// Burst durability: real writes and sync, with a counted, stalled sync port.
#define _GNU_SOURCE
#include "binding_log.h"
#include <assert.h>
#include <errno.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static atomic_uint syncs, delay_us;
static atomic_bool fail_sync;
int __real_fdatasync(int fd);
int __wrap_fdatasync(int fd)
{
	atomic_fetch_add(&syncs, 1);
	usleep(atomic_load(&delay_us));
	if (atomic_load(&fail_sync)) {
		errno = EIO;
		return -1;
	}
	return __real_fdatasync(fd);
}
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv = PTHREAD_COND_INITIALIZER;
static bool hold = true, entered;
static unsigned reports;
static void report(void *ctx, unsigned sink, int rc, int64_t ns, int64_t behind)
{
	(void)ctx; (void)sink; (void)ns; (void)behind;
	assert(rc == 0);
	pthread_mutex_lock(&mu);
	++reports;
	entered = true;
	pthread_cond_broadcast(&cv);
	while (hold) pthread_cond_wait(&cv, &mu);
	pthread_mutex_unlock(&mu);
}
static int64_t now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}
int main(int argc, char **argv)
{
	assert(argc == 2);
	// static: the last case leaves its writer running (binding_log_close_within)
	static struct binding_log l;
	uint8_t rec[BINDING_LOG_PAYLOAD] = {1}, got[BINDING_LOG_PAYLOAD];
	assert(binding_log_open(&l, argv[1], 123, 5) == 0);
	assert(binding_log_write(&l, 0, rec) == 0);
	int old = l.durable_slot[0];
	atomic_store(&fail_sync, true);
	rec[1] = 2;
	assert(binding_log_write(&l, 0, rec) == -EIO);
	rec[1] = 3;
	assert(binding_log_write(&l, 0, rec) == -EIO);
	assert(l.durable_slot[0] == old);
	uint8_t slot[BINDING_LOG_SLOT];
	assert(pread(l.fd, slot, sizeof slot, old * BINDING_LOG_SLOT) == sizeof slot);
	assert(slot[21] == 0);
	atomic_store(&fail_sync, false);
	assert(binding_log_write(&l, 0, rec) == 0);
	assert(l.durable_slot[0] != old);
	// Tear the retried newest slot: the original durable binding must survive.
	uint8_t bad = 0xff;
	assert(pwrite(l.fd, &bad, 1, l.durable_slot[0] * BINDING_LOG_SLOT + 25) == 1);
	assert(binding_log_latest(&l, 0, got) && got[1] == 0);
	binding_log_close(&l);
	puts("PASS failed sync retries preserve the previous durable slot");

	assert(binding_log_open(&l, argv[1], 123, 5) == 0);
	assert(binding_log_start(&l, report, NULL) == 0);
	binding_log_post(&l, 0, rec);
	pthread_mutex_lock(&mu);
	while (!entered) pthread_cond_wait(&cv, &mu);
	pthread_mutex_unlock(&mu);
	for (unsigned sink = 0; sink < 5; ++sink) {
		rec[1] = (uint8_t)(10 + sink);
		binding_log_post(&l, sink, rec);
	}
	unsigned before = atomic_load(&syncs);
	atomic_store(&delay_us, 400000);
	int64_t start = now();
	pthread_mutex_lock(&mu);
	hold = false;
	pthread_cond_broadcast(&cv);
	pthread_mutex_unlock(&mu);
	binding_log_close(&l); // drains the five queued sinks
	int64_t elapsed = now() - start;
	assert(atomic_load(&syncs) - before == 1);
	assert(reports == 6);
	assert(elapsed >= 400000000 && elapsed < 1200000000);
	assert(binding_log_open(&l, argv[1], 123, 5) == 0);
	for (unsigned sink = 0; sink < 5; ++sink) {
		assert(binding_log_latest(&l, sink, got) && got[1] == 10 + sink);
	}
	binding_log_close(&l);
	printf("PASS five sinks durable with one stalled fdatasync, %.1f ms (five stalls would take 2000 ms)\n", elapsed / 1e6);

	// A medium holding the writer's sync for 3 s: a close within 200 ms returns at
	// 200 ms, the writer left running (milan-ctrld's exit and its deadline)
	assert(binding_log_open(&l, argv[1], 123, 5) == 0);
	assert(binding_log_start(&l, NULL, NULL) == 0);
	atomic_store(&delay_us, 3000000);
	before = atomic_load(&syncs);
	rec[1] = 30;
	binding_log_post(&l, 0, rec);
	while (atomic_load(&syncs) == before) usleep(1000);
	start = now();
	int rc = binding_log_close_within(&l, 200);
	elapsed = now() - start;
	assert(rc == -ETIMEDOUT && elapsed >= 190000000 && elapsed < 600000000);
	printf("PASS a close within 200 ms on a sync held 3 s returns after %.1f ms, the writer left running\n",
	       elapsed / 1e6);
	return 0;
}
