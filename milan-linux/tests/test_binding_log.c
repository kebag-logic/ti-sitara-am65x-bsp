// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_binding_log.c - the binding log (binding_log.h), in a directory: the
// first argument, else a new one under $TMPDIR (or /tmp).
//
//   - made zeroed at its size and opened without O_DSYNC; empty, it holds no binding;
//   - each write is the sink's newest, the two slots taken in turn, the other
//     sinks untouched;
//   - reopened, the newest stands and the sequence goes on;
//   - the newest slot torn (a CRC that fails): the one before it stands; both
//     torn: nothing;
//   - another model's log holds nothing for this one, and a file of another
//     size is made again;
//   - the writer (write-behind): a post before it starts is written at once;
//     after, a post is written by the writer within BINDING_LOG_BEHIND_MS; a
//     post never waits for the writer, held in its report; a sink's newer
//     record replaces the one waiting; a failed write is made again after
//     BINDING_LOG_RETRY_MS, and another sink's record is not held behind it;
//     close writes every record posted before it returns;
//   - then 1000 writes timed: one durable binding on that directory's
//     filesystem, its median, 99th percentile and worst.
//
// usage: test_binding_log [directory]

#define _GNU_SOURCE
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "binding_log.h"

#include "nvm_shape_gen.h"
#define MODEL (((uint64_t)MILAN_NVM_SHAPE_MODEL_ID_HI << 32) | MILAN_NVM_SHAPE_MODEL_ID_LO)
#define SINKS 5u
#define TIMED 1000

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

static void binding(uint8_t out[BINDING_LOG_PAYLOAD], uint8_t tag)
{
	memset(out, tag, BINDING_LOG_PAYLOAD);
	out[0] = 0x01;                  // bound
}

static int latest_is(const struct binding_log *l, unsigned sink, uint8_t tag)
{
	uint8_t got[BINDING_LOG_PAYLOAD], want[BINDING_LOG_PAYLOAD];
	binding(want, tag);
	return binding_log_latest(l, sink, got) && memcmp(got, want, sizeof got) == 0;
}

static void tear(const char *path, unsigned sink, unsigned slot)
{
	int fd = open(path, O_RDWR);
	uint8_t x = 0xA5;
	(void)!pwrite(fd, &x, 1, (off_t)((sink * 2u + slot) * BINDING_LOG_SLOT + 25u));
	close(fd);
}

static int64_t mono_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

// What the writer reported, and a gate that holds it in its report until opened
static struct {
	pthread_mutex_t mu;
	pthread_cond_t cv;
	bool hold;
	unsigned reports;
	unsigned errors;
	int last_rc;
	int64_t last_at;                // when the last report came (mono_ns)
	int64_t worst_behind_ns;        // of the writes that took a record at once
} w = {PTHREAD_MUTEX_INITIALIZER, PTHREAD_COND_INITIALIZER, false, 0, 0, 0, 0, 0};

static void report(void *ctx, unsigned sink, int rc, int64_t write_ns, int64_t posted_ns)
{
	(void)ctx;
	(void)sink;
	pthread_mutex_lock(&w.mu);
	w.reports++;
	w.errors += rc != 0;
	w.last_rc = rc;
	w.last_at = mono_ns();
	if (rc == 0 && posted_ns - write_ns > w.worst_behind_ns) {
		w.worst_behind_ns = posted_ns - write_ns;
	}
	pthread_cond_broadcast(&w.cv);
	while (w.hold) {
		pthread_cond_wait(&w.cv, &w.mu);
	}
	pthread_mutex_unlock(&w.mu);
}

static void gate(bool hold)
{
	pthread_mutex_lock(&w.mu);
	w.hold = hold;
	pthread_cond_broadcast(&w.cv);
	pthread_mutex_unlock(&w.mu);
}

// true once the writer made n reports, within ms
static bool reported(unsigned n, int ms)
{
	int64_t end = mono_ns() + (int64_t)ms * 1000000;
	pthread_mutex_lock(&w.mu);
	while (w.reports < n && mono_ns() < end) {
		pthread_mutex_unlock(&w.mu);
		usleep(1000);
		pthread_mutex_lock(&w.mu);
	}
	bool ok = w.reports >= n;
	pthread_mutex_unlock(&w.mu);
	return ok;
}

static bool idle_within(struct binding_log *l, int ms)
{
	int64_t end = mono_ns() + (int64_t)ms * 1000000;
	while (!binding_log_idle(l) && mono_ns() < end) {
		usleep(1000);
	}
	return binding_log_idle(l);
}

static void test_writer(const char *path)
{
	char d[200];
	struct binding_log l;
	uint8_t b[BINDING_LOG_PAYLOAD];
	unlink(path);
	binding_log_open(&l, path, MODEL, SINKS);
	binding(b, 0x10);
	binding_log_post(&l, 0, b);
	check("writer: a post before the writer starts is on the medium when it returns", latest_is(&l, 0, 0x10), "");

	check("writer: started", binding_log_start(&l, report, NULL) == 0, "");
	binding(b, 0x21);
	binding_log_post(&l, 1, b);
	bool one = reported(1, 2000) && idle_within(&l, 2000);
	snprintf(d, sizeof d, "taken %lld us after its post", (long long)(w.worst_behind_ns / 1000));
	check("writer: a post is written behind it, the record taken within BINDING_LOG_BEHIND_MS",
	      one && w.last_rc == 0 && latest_is(&l, 1, 0x21) &&
	      w.worst_behind_ns < (int64_t)BINDING_LOG_BEHIND_MS * 1000000, d);

	// the writer held in its report of 0x31: the posts after it must not wait
	gate(true);
	binding(b, 0x31);
	binding_log_post(&l, 2, b);
	reported(2, 2000);
	int64_t worst = 0;
	uint64_t replaced = l.replaced;
	for (uint8_t tag = 0x32; tag <= 0x34; ++tag) {
		binding(b, tag);
		int64_t t0 = mono_ns();
		binding_log_post(&l, 2, b);
		worst = mono_ns() - t0 > worst ? mono_ns() - t0 : worst;
	}
	binding(b, 0x41);
	int64_t t0 = mono_ns();
	binding_log_post(&l, 3, b);
	worst = mono_ns() - t0 > worst ? mono_ns() - t0 : worst;
	snprintf(d, sizeof d, "longest post %lld us", (long long)(worst / 1000));
	check("writer: a post never waits for the writer, held in its report", worst < 10000000, d);
	check("writer: nothing more written while it is held", !binding_log_idle(&l) && latest_is(&l, 2, 0x31), "");
	gate(false);
	bool drained = idle_within(&l, 2000);
	snprintf(d, sizeof d, "%llu replaced, %u reports", (unsigned long long)(l.replaced - replaced), w.reports);
	check("writer: a sink's newer record replaced the one waiting; each sink's newest written",
	      drained && l.replaced - replaced == 2u && w.reports == 4u && latest_is(&l, 2, 0x34) && latest_is(&l, 3, 0x41),
	      d);

	// a write that fails (the log's descriptor, read-only for a while) is made again later
	int saved = dup(l.fd);
	int ro = open(path, O_RDONLY | O_CLOEXEC);
	dup2(ro, l.fd);
	unsigned errors = w.errors;
	binding(b, 0x51);
	int64_t failed_at = mono_ns();
	binding_log_post(&l, 3, b);
	bool failed = reported(5, 2000) && w.errors == errors + 1u && w.last_rc < 0;
	dup2(saved, l.fd);
	close(saved);
	close(ro);
	// another sink's record meanwhile is not held behind the retry
	binding(b, 0x61);
	int64_t other_at = mono_ns();
	binding_log_post(&l, 4, b);
	bool other = reported(6, 2000) && w.last_rc == 0;
	int64_t other_ns = w.last_at - other_at;
	bool again = reported(7, (int)BINDING_LOG_RETRY_MS + 2000) && w.last_rc == 0 && idle_within(&l, 2000);
	int64_t again_ns = w.last_at - failed_at;
	snprintf(d, sizeof d, "another sink's written %lld ms after its post; the retry %lld ms after the failure",
		 (long long)(other_ns / 1000000), (long long)(again_ns / 1000000));
	check("writer: a failed write is made again after BINDING_LOG_RETRY_MS, holding no other sink back",
	      failed && other && other_ns < (int64_t)BINDING_LOG_BEHIND_MS * 1000000 && again &&
	      again_ns >= (int64_t)BINDING_LOG_RETRY_MS * 1000000 && latest_is(&l, 3, 0x51) && latest_is(&l, 4, 0x61), d);

	// posted, then closed at once: close writes them first
	for (unsigned k = 0; k < SINKS; ++k) {
		binding(b, (uint8_t)(0x70 + k));
		binding_log_post(&l, k, b);
	}
	binding_log_close(&l);
	binding_log_open(&l, path, MODEL, SINKS);
	bool all = true;
	for (unsigned k = 0; k < SINKS; ++k) {
		all = all && latest_is(&l, k, (uint8_t)(0x70 + k));
	}
	check("writer: close writes every record posted before it returns", all, "");
	binding_log_close(&l);
}

static int cmp(const void *a, const void *b)
{
	long long x = *(const long long *)a, y = *(const long long *)b;
	return (x > y) - (x < y);
}

static void test_log(const char *path)
{
	char d[160];
	struct binding_log l;
	uint8_t b[BINDING_LOG_PAYLOAD];
	unlink(path);
	check("opened", binding_log_open(&l, path, MODEL, SINKS) == 0, path);
	struct stat st;
	stat(path, &st);
	snprintf(d, sizeof d, "%lld octets", (long long)st.st_size);
	check("made at its size: two slots a sink", st.st_size == (off_t)(SINKS * 2u * BINDING_LOG_SLOT), d);
	check("opened without O_DSYNC: durability at the burst sync", (fcntl(l.fd, F_GETFL) & O_DSYNC) == 0, "");
	check("empty: no binding for any sink", !binding_log_latest(&l, 0, b) && !binding_log_latest(&l, 4, b), "");

	binding(b, 0x11);
	binding_log_write(&l, 0, b);
	check("a write is its sink's newest", latest_is(&l, 0, 0x11), "");
	binding(b, 0x22);
	binding_log_write(&l, 0, b);
	binding(b, 0x33);
	binding_log_write(&l, 1, b);
	check("a second write is the newest; another sink's stands apart", latest_is(&l, 0, 0x22) && latest_is(&l, 1, 0x33),
	      "");
	binding_log_close(&l);

	binding_log_open(&l, path, MODEL, SINKS);
	binding(b, 0x44);
	binding_log_write(&l, 0, b);
	check("reopened: the newest stood, and a new write is newer still", latest_is(&l, 0, 0x44), "");
	// sink 0: 0x22 in one slot, 0x44 in the other, the newest
	binding_log_close(&l);
	tear(path, 0, 0);
	tear(path, 0, 1);
	binding_log_open(&l, path, MODEL, SINKS);
	check("both slots torn: no binding", !binding_log_latest(&l, 0, b), "");
	binding(b, 0x55);
	binding_log_write(&l, 0, b);
	binding(b, 0x66);
	binding_log_write(&l, 0, b);
	binding_log_close(&l);
	// 0x66 is in the slot 0x55 did not take: tear it
	binding_log_open(&l, path, MODEL, SINKS);
	unsigned newest_slot = 0;
	for (unsigned k = 0; k < 2u; ++k) {
		uint8_t slot[BINDING_LOG_SLOT];
		(void)!pread(l.fd, slot, sizeof slot, (off_t)(k * BINDING_LOG_SLOT));
		newest_slot = slot[20 + 1] == 0x66 ? k : newest_slot;
	}
	binding_log_close(&l);
	tear(path, 0, newest_slot);
	binding_log_open(&l, path, MODEL, SINKS);
	check("the newest torn by a power cut: the binding before it stands", latest_is(&l, 0, 0x55), "");
	binding_log_close(&l);

	binding_log_open(&l, path, MODEL + 1u, SINKS);
	check("another model's log: nothing for this one", !binding_log_latest(&l, 1, b), "");
	binding_log_close(&l);
	binding_log_open(&l, path, MODEL, SINKS + 1u);
	stat(path, &st);
	check("a file of another size is made again, empty",
	      st.st_size == (off_t)((SINKS + 1u) * 2u * BINDING_LOG_SLOT) && !binding_log_latest(&l, 1, b), "");
	binding_log_close(&l);
}

static void time_writes(const char *path)
{
	struct binding_log l;
	unlink(path);
	binding_log_open(&l, path, MODEL, SINKS);
	static long long us[TIMED];
	uint8_t b[BINDING_LOG_PAYLOAD];
	int errors = 0;
	for (int i = 0; i < TIMED; ++i) {
		binding(b, (uint8_t)i);
		struct timespec t0, t1;
		clock_gettime(CLOCK_MONOTONIC, &t0);
		errors += binding_log_write(&l, (unsigned)i % SINKS, b) != 0;
		clock_gettime(CLOCK_MONOTONIC, &t1);
		us[i] = ((long long)(t1.tv_sec - t0.tv_sec) * 1000000000 + (t1.tv_nsec - t0.tv_nsec)) / 1000;
	}
	binding_log_close(&l);
	qsort(us, TIMED, sizeof us[0], cmp);
	char d[160];
	snprintf(d, sizeof d, "median %lld us, 99th %lld us, worst %lld us", us[TIMED / 2], us[TIMED * 99 / 100],
		 us[TIMED - 1]);
	check("1000 durable binding writes, none failed", errors == 0, d);
}

int main(int argc, char **argv)
{
	char dir[4096];
	if (argc > 1) {
		snprintf(dir, sizeof dir, "%s", argv[1]);
	} else {
		const char *tmp = getenv("TMPDIR");
		snprintf(dir, sizeof dir, "%s/test_binding_log.XXXXXX", tmp != NULL ? tmp : "/tmp");
		if (mkdtemp(dir) == NULL) {
			perror("mkdtemp");
			return 1;
		}
	}
	char path[4200];
	snprintf(path, sizeof path, "%s/journal.bin.bindings", dir);
	test_log(path);
	test_writer(path);
	time_writes(path);
	unlink(path);
	if (argc <= 1) {
		rmdir(dir);
	}
	printf("test_binding_log: %s (%d failures)\n", failures == 0 ? "PASS" : "FAIL", failures);
	return failures == 0 ? 0 : 1;
}
