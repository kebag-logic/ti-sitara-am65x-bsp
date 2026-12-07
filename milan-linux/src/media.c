// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// media.c - the media plane's status block (see media.h) on shmblk.h.

#define _GNU_SOURCE
#include "thread_best_effort.h"
#include "media.h"

#include <stddef.h>
#include <time.h>

#include "shmblk.h"

_Static_assert(offsetof(struct milan_media, seq) == offsetof(struct shmblk_hdr, seq) &&
		       offsetof(struct milan_media, writer_pid) == offsetof(struct shmblk_hdr, writer_pid),
	       "the media block starts with the shmblk header");

struct milan_media *milan_media_create(const char *name)
{
	return shmblk_create(name, sizeof(struct milan_media), MILAN_MEDIA_MAGIC, MILAN_MEDIA_VERSION);
}

const struct milan_media *milan_media_open(const char *name)
{
	return shmblk_open(name, sizeof(struct milan_media), MILAN_MEDIA_MAGIC, MILAN_MEDIA_VERSION);
}

bool milan_media_read(const char *name, struct milan_media *out)
{
	return shmblk_read(name, out, sizeof *out, MILAN_MEDIA_MAGIC, MILAN_MEDIA_VERSION);
}

void milan_media_begin(struct milan_media *m)
{
	shmblk_begin(m);
}

void milan_media_end(struct milan_media *m)
{
	shmblk_end(m);
}

bool milan_media_snapshot(const struct milan_media *m, struct milan_media *out)
{
	return shmblk_snapshot(m, out, sizeof *out);
}

int64_t milan_mono_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

void milan_counters_zero(struct milan_counters *c, struct milan_obs *o, uint32_t keep, int64_t interval_ns)
{
	for (unsigned k = 0; k < MILAN_COUNTERS; ++k) {
		if (!(keep & (1u << k))) {
			c->value[k] = 0;
		}
	}
	o->hits = 0;
	o->open = INT64_MIN;
	o->interval_ns = interval_ns;
}

bool milan_obs_close(struct milan_obs *o, struct milan_counters *c, int64_t now_ns)
{
	if (o->interval_ns <= 0) {
		return false;                   // not counting yet: milan_counters_zero starts it
	}
	// the interval now_ns lies in, or none to close at once; a time that stepped
	// back lies in another interval too, and opens it
	int64_t at = now_ns < 0 ? INT64_MIN : now_ns / o->interval_ns;
	if (at == o->open) {
		return false;
	}
	o->open = at;
	if (o->hits == 0u) {
		return false;
	}
	for (uint32_t h = o->hits; h != 0u; h &= h - 1u) {
		c->value[__builtin_ctz(h)]++;   // 32 bits, wrapping (Milan v1.2 5.3.7.7, 5.3.8.10)
	}
	o->hits = 0;
	return true;
}

// Single producer per cell; atomic payload makes concurrent reads legal C11.
// A reader retries a changed sequence; audio writers never retry or lock.
#include <stdatomic.h>
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2, "diagnostic counters must be lock-free");
struct diag_cell {
	atomic_uint seq;
	atomic_ullong count, last_ns;
};
bool media_diagnostics;
static struct diag_cell diagnostics[MILAN_MEDIA_DIAG_PATHS][MEDIA_DIAG_KINDS];
const char *const media_diag_names[MEDIA_DIAG_KINDS] = {"rx_ring_under", "rx_ring_over",  "rx_seq_gap",
							"rx_late_drop",	 "tx_ring_under", "tx_ring_over",
							"capture_xrun",	 "playback_xrun"};
void media_diag_note(unsigned path, enum media_diag_kind kind, uint64_t count)
{
	if (!media_diagnostics || !count || path >= MILAN_MEDIA_DIAG_PATHS || kind >= MEDIA_DIAG_KINDS)
		return;
	struct diag_cell *d = &diagnostics[path][kind];
	uint64_t now = (uint64_t)milan_mono_ns();
	atomic_fetch_add(&d->seq, 1);
	atomic_store(&d->count, atomic_load(&d->count) + count);
	atomic_store(&d->last_ns, now);
	atomic_fetch_add(&d->seq, 1);
}
struct media_diag_value media_diag_read(unsigned path, enum media_diag_kind kind)
{
	struct media_diag_value v = {0};
	if (path >= MILAN_MEDIA_DIAG_PATHS || kind >= MEDIA_DIAG_KINDS)
		return v;
	struct diag_cell *d = &diagnostics[path][kind];
	for (;;) {
		unsigned seq = atomic_load(&d->seq);
		if (seq & 1u)
			continue;
		v.count = atomic_load(&d->count);
		v.last_ns = atomic_load(&d->last_ns);
		if (seq == atomic_load(&d->seq))
			return v;
	}
}

// All fields are atomic: a concurrent overwrite is a rejected snapshot, never
// a C data race. Sequential consistency keeps validation portable across the
// host and AArch64. Writers perform no allocation, locks, syscalls or retries.
#include <pthread.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2, "packet evidence requires lock-free 64-bit atomics");
struct trace_slot {
	atomic_ullong version;
	atomic_ullong word[MEDIA_TRACE_WORDS];
};
static struct {
	atomic_ullong head;
	struct trace_slot slot[MEDIA_TRACE_SLOTS];
} traces[MILAN_MEDIA_DIAG_PATHS];

// Preserve the first exceptional placements as well as the recent window:
// counter assertions can be evaluated long after the packet that failed.
static struct {
	atomic_ullong head;
	struct trace_slot slot[MEDIA_TRACE_FAULTS];
} faults[MILAN_MEDIA_DIAG_PATHS];

static void trace_write(struct trace_slot *s, uint64_t h, const struct media_trace_record *r)
{
	atomic_store(&s->version, h * 2 + 1);
	for (unsigned j = 0; j < MEDIA_TRACE_WORDS; ++j) atomic_store(&s->word[j], r->word[j]);
	atomic_store(&s->version, h * 2 + 2);
}

void media_trace_note(unsigned path, const struct media_trace_record *r)
{
	if (path >= MILAN_MEDIA_DIAG_PATHS) return;
	uint64_t h = atomic_load_explicit(&traces[path].head, memory_order_relaxed);
	struct trace_slot *s = &traces[path].slot[h % MEDIA_TRACE_SLOTS];
	trace_write(s, h, r);
	atomic_store_explicit(&traces[path].head, h + 1, memory_order_release);
	bool late = (r->word[7] & 1u) && (r->word[6] == MEDIA_TRACE_CRF ?
		(int64_t)(r->word[2] - r->word[3]) < 0 : (int32_t)(r->word[2] - r->word[3]) < 0);
	if (late || r->word[6] == MEDIA_TRACE_REJECT) {
		uint64_t f = atomic_load_explicit(&faults[path].head, memory_order_relaxed);
		if (f < MEDIA_TRACE_FAULTS) {
			trace_write(&faults[path].slot[f], f, r);
			atomic_store_explicit(&faults[path].head, f + 1, memory_order_release);
		}
	}
}

uint64_t media_trace_head(unsigned path)
{
	return path < MILAN_MEDIA_DIAG_PATHS ? atomic_load_explicit(&traces[path].head, memory_order_acquire) : 0;
}

static bool trace_read(struct trace_slot *s, uint64_t index, struct media_trace_record *r)
{
	uint64_t v = atomic_load(&s->version);
	if (v != index * 2 + 2) return false;
	for (unsigned j = 0; j < MEDIA_TRACE_WORDS; ++j) r->word[j] = atomic_load(&s->word[j]);
	return atomic_load(&s->version) == v;
}

bool media_trace_read(unsigned path, uint64_t index, struct media_trace_record *r)
{
	return path < MILAN_MEDIA_DIAG_PATHS && trace_read(&traces[path].slot[index % MEDIA_TRACE_SLOTS], index, r);
}

uint64_t media_trace_fault_head(unsigned path)
{
	return path < MILAN_MEDIA_DIAG_PATHS ? atomic_load_explicit(&faults[path].head, memory_order_acquire) : 0;
}

bool media_trace_fault_read(unsigned path, uint64_t index, struct media_trace_record *r)
{
	return path < MILAN_MEDIA_DIAG_PATHS && index < MEDIA_TRACE_FAULTS &&
		trace_read(&faults[path].slot[index], index, r);
}

static pthread_t trace_thread;
static atomic_bool trace_exit, trace_dump;
// The farm's harness is in a sibling PID namespace. A private request word
// beside the media block reaches the same dump worker without a process ID.
#define TRACE_REQUEST_MAGIC 0x52585431u
struct trace_request { atomic_uint requested; unsigned magic; };
static struct trace_request *trace_request;
static char trace_request_name[256];
_Static_assert(ATOMIC_INT_LOCK_FREE == 2, "cross-process request must be lock-free");
static void *trace_main(void *arg)
{
	(void)arg;
	thread_make_best_effort("milan-rx-trace");
	for (;;) {
		bool done = atomic_load(&trace_exit);
		bool requested = trace_request && atomic_exchange(&trace_request->requested, 0);
		if (atomic_exchange(&trace_dump, false) || requested || done) {
			for (unsigned which = 0; which < 2; ++which)
			for (unsigned p = 0; p < MILAN_MEDIA_DIAG_PATHS; ++p) {
				uint64_t end = which ? media_trace_fault_head(p) : media_trace_head(p);
				uint64_t begin = !which && end > MEDIA_TRACE_SLOTS ? end - MEDIA_TRACE_SLOTS : 0;
				fprintf(stderr, "%s_BEGIN pid=%ld path=%u begin=%llu end=%llu\n",
					which ? "RX_FAULT" : "RX_TRACE", (long)getpid(), p, (unsigned long long)begin, (unsigned long long)end);
				for (uint64_t i = begin; i < end; ++i) {
					struct media_trace_record r;
					if (!(which ? media_trace_fault_read(p, i, &r) : media_trace_read(p, i, &r))) continue;
					fprintf(stderr, "%s %ld %u %llu %016llx %llu %llu %llu %lld %lld %llu %llu %llu %llu %llu %llu\n",
						which ? "RX_FAULT" : "RX_TRACE", (long)getpid(), p, (unsigned long long)i,
						(unsigned long long)r.word[0], (unsigned long long)r.word[1],
						(unsigned long long)r.word[2], (unsigned long long)r.word[3],
						(long long)r.word[4], (long long)r.word[5],
						(unsigned long long)r.word[6], (unsigned long long)r.word[7],
						(unsigned long long)r.word[8], (unsigned long long)r.word[9],
						(unsigned long long)r.word[10], (unsigned long long)r.word[11]);
				}
			}
		}
		if (done) return NULL;
		usleep(100000);
	}
}

int media_trace_start(const char *media_name)
{
	if (media_name) {
		if (snprintf(trace_request_name, sizeof trace_request_name, "%s.rxtrace", media_name) >=
		    (int)sizeof trace_request_name) return ENAMETOOLONG;
		int fd = shm_open(trace_request_name, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
		if (fd < 0) return errno;
		if (ftruncate(fd, sizeof(struct trace_request)) != 0) {
			int rc = errno; close(fd); shm_unlink(trace_request_name); return rc;
		}
		void *ptr = mmap(NULL, sizeof(struct trace_request), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
		int rc = errno;
		close(fd);
		if (ptr == MAP_FAILED) { shm_unlink(trace_request_name); return rc; }
		trace_request = ptr;
		atomic_store(&trace_request->requested, 0);
		trace_request->magic = TRACE_REQUEST_MAGIC;
	}
	// Fault in the ring from housekeeping before any receive thread starts.
	for (unsigned p = 0; p < MILAN_MEDIA_DIAG_PATHS; ++p)
		for (unsigned i = 0; i < MEDIA_TRACE_SLOTS; ++i)
			for (unsigned j = 0; j < MEDIA_TRACE_WORDS; ++j)
				atomic_store(&traces[p].slot[i].word[j], 0);
	for (unsigned p = 0; p < MILAN_MEDIA_DIAG_PATHS; ++p)
		for (unsigned i = 0; i < MEDIA_TRACE_FAULTS; ++i)
			for (unsigned j = 0; j < MEDIA_TRACE_WORDS; ++j)
				atomic_store(&faults[p].slot[i].word[j], 0);
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
	pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
	struct sched_param sp = {.sched_priority = 0};
	pthread_attr_setschedparam(&attr, &sp);
	int rc = pthread_create(&trace_thread, &attr, trace_main, NULL);
	pthread_attr_destroy(&attr);
	if (rc && trace_request) {
		munmap(trace_request, sizeof *trace_request);
		shm_unlink(trace_request_name);
		trace_request = NULL;
	}
	return rc;
}
void media_trace_request(void) { atomic_store(&trace_dump, true); }
void media_trace_stop(void)
{
	atomic_store(&trace_exit, true);
	pthread_join(trace_thread, NULL);
	if (trace_request) {
		munmap(trace_request, sizeof *trace_request);
		shm_unlink(trace_request_name);
		trace_request = NULL;
	}
}
