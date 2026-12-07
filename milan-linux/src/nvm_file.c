// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// nvm_file.c - see nvm_file.h.

#define _GNU_SOURCE
#include "diagnostics.h"
#include "nvm_file.h"

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

#include "nvm_shape.h"
#include "thread_best_effort.h"

#define BLOCK_BYTES NVM_ERASE_BLOCK     // the flash's erase block
#define QUEUE NVM_FILE_QUEUE
// The journal the store writes: journal_klj3, two slots of whole erase blocks
// (nvm_shape.h NVM_JOURNAL_OFFSET/SIZE). The all-fabric placement's KLJ2
// journal (NVM_LEGACY_A, MILAN_FLASH_JOURNAL_SIZE) the store only reads, for
// its headers, and never writes (nvm_store.c, nvm_legacy_check).
#define JOURNAL_BYTES NVM_JOURNAL_SIZE
#define LEGACY_BYTES MILAN_FLASH_JOURNAL_SIZE

uint32_t milan_nvm_entity_id_lo, milan_nvm_entity_id_hi;
uint32_t milan_nvm_model_id_lo, milan_nvm_model_id_hi;

// One operation as the flash saw it: the range it changed, and for a program
// the bytes the range held after it (an erase leaves 0xFF). The writer puts
// these bytes in the file, not the RAM image's, which may have moved on.
struct op {
	uint32_t off;
	uint32_t len;
	bool erase;
	uint8_t bytes[NVM_FLASH_PAGE];
};

static struct {
	int fd;
	bool volatile_only;             // no file: the journal lasts as long as the process
	uint8_t *image;                 // the KLJ3 journal's RAM image (journal_image)
	uint8_t *legacy;                // the KLJ2 journal file found at the path, else erased
	pthread_t writer;
	bool writer_started;
	// shared by the store's caller (milan-ctrld's main thread, real-time on the
	// board) and the best-effort writer: priority inheritance (make_sync), so
	// the main thread never waits on a preempted writer's short critical section
	pthread_mutex_t mu;
	pthread_cond_t cv;              // the writer's: an operation queued, or stop
	pthread_cond_t done_cv;         // a drain's: the writer wrote, synced or ended
	uint64_t head, tail;            // tail - head operations not yet in the file (op_queue)
	uint64_t synced;                // operations on the media
	bool stop;
	bool writer_done;               // stopped with every operation in the file and synced
	const char *failing;            // the call failing since failing_us, NULL while they work
	uint64_t failing_us;
	bool diagnostics;
	struct nvm_file_stats st;
} nf = {.fd = -1, .cv = PTHREAD_COND_INITIALIZER};
// zero-initialised, so none is carried in the program file
static uint8_t journal_image[JOURNAL_BYTES];
static uint8_t legacy_image[LEGACY_BYTES];
static uint8_t file_image[JOURNAL_BYTES];        // the writer's: what it put in the file
static struct op op_queue[QUEUE];                // operation n at n % QUEUE, under nf.mu
// The writer's own: the range of the file it has written since its last good
// sync, which the media may not hold yet.
static uint32_t unsynced_lo = UINT32_MAX, unsynced_hi;

static void (*say_fn)(int level, const char *fmt, ...);

void nvm_file_set_log(void (*say)(int level, const char *fmt, ...))
{
	say_fn = say;
}

// What the writer has to tell, for the thread that calls nvm_file_report: the
// writer never logs itself, as a log call (syslog's lock, stdio's) has no
// priority inheritance and the caller's thread is real-time on the board.
// Under nf.mu, but notes_waiting, the caller's check without the lock.
#define NOTES 8u
struct note {
	const char *call;
	bool works;                     // the call works again (else: it failed)
	int err;
	unsigned long count;            // failures told by the note
	unsigned wait_ms;               // the failed call's next try
};
static struct note notes[NOTES];
static unsigned n_notes;
static unsigned long notes_lost;        // notes the full list could not take
static atomic_bool notes_waiting;

static void post(struct note n)
{
	if (n_notes < NOTES) {
		notes[n_notes++] = n;
	} else {
		notes_lost++;
	}
	atomic_store_explicit(&notes_waiting, true, memory_order_release);
}

static void say(int level, const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	char line[256];
	vsnprintf(line, sizeof line, fmt, ap);
	va_end(ap);
	if (say_fn != NULL) {
		say_fn(level, "%s", line);
	} else {
		fprintf(stderr, "%s\n", line);
	}
}

void nvm_file_report(void)
{
	if (!atomic_load_explicit(&notes_waiting, memory_order_acquire)) {
		return;
	}
	struct note told[NOTES];
	pthread_mutex_lock(&nf.mu);
	unsigned n = n_notes;
	unsigned long lost = notes_lost;
	memcpy(told, notes, n * sizeof told[0]);
	n_notes = 0;
	notes_lost = 0;
	atomic_store_explicit(&notes_waiting, false, memory_order_relaxed);
	pthread_mutex_unlock(&nf.mu);
	for (unsigned k = 0; k < n; ++k) {
		if (told[k].works) {
			say(LOG_INFO, "saved state media: %s works again after %lu failure(s)", told[k].call,
			    told[k].count);
		} else {
			say(LOG_ERR, "saved state media: %s failed (%s), %lu time(s) since the last told; written again in "
			    "%u ms, nothing after it is written meanwhile", told[k].call, strerror(told[k].err),
			    told[k].count, told[k].wait_ms);
		}
	}
	if (lost != 0u) {
		say(LOG_ERR, "saved state media: %lu more line(s) not told, the list full", lost);
	}
}

// The journal offset of a device address range, or -1 outside the journal.
static long journal_off(uint32_t addr, uint32_t len)
{
	if (addr < NVM_JOURNAL_OFFSET || len > JOURNAL_BYTES || addr - NVM_JOURNAL_OFFSET > JOURNAL_BYTES - len) {
		return -1;
	}
	return (long)(addr - NVM_JOURNAL_OFFSET);
}

// The legacy journal's offset of a device address range, or -1 outside it.
static long legacy_off(uint32_t addr, uint32_t len)
{
	if (addr < NVM_LEGACY_A || len > LEGACY_BYTES || addr - NVM_LEGACY_A > LEGACY_BYTES - len) {
		return -1;
	}
	return (long)(addr - NVM_LEGACY_A);
}

// Queue the range the RAM image just took, with its bytes; under nf.mu.
static int enqueue(uint32_t off, uint32_t len, bool erase)
{
	if (nf.volatile_only) {
		nf.st.issued++;
		return 0;
	}
	if (nf.tail - nf.head >= QUEUE) {
		nf.st.refused++;        // counted apart: issued is what the queue took
		return -1;
	}
	nf.st.issued++;
	struct op *o = &op_queue[nf.tail % QUEUE];
	*o = (struct op){.off = off, .len = len, .erase = erase};
	if (!erase) {
		memcpy(o->bytes, nf.image + off, len);
	}
	nf.tail++;
	pthread_cond_signal(&nf.cv);
	return 0;
}

static int port_read(void *ctx, uint32_t addr, uint8_t *dst, uint32_t len)
{
	(void)ctx;
	long off = journal_off(addr, len);
	long old = legacy_off(addr, len);
	if (off < 0 && old < 0) {
		return -1;
	}
	pthread_mutex_lock(&nf.mu);
	memcpy(dst, off >= 0 ? nf.image + off : nf.legacy + old, len);
	pthread_mutex_unlock(&nf.mu);
	return 0;
}

static int port_program(void *ctx, uint32_t addr, const uint8_t *src, uint32_t len)
{
	(void)ctx;
	long off = journal_off(addr, len);
	if (off < 0 || len == 0u || len > NVM_FLASH_PAGE ||
	    (addr / NVM_FLASH_PAGE) != ((addr + len - 1u) / NVM_FLASH_PAGE)) {
		return -1;
	}
	pthread_mutex_lock(&nf.mu);
	// a refused operation (the queue full) leaves the image as it was
	if (nf.volatile_only || nf.tail - nf.head < QUEUE) {
		for (uint32_t i = 0; i < len; ++i) {
			nf.image[off + i] &= src[i];    // a program only clears bits
		}
	}
	int rc = enqueue((uint32_t)off, len, false);
	pthread_mutex_unlock(&nf.mu);
	return rc;
}

static int port_erase(void *ctx, uint32_t addr)
{
	(void)ctx;
	long off = journal_off(addr & ~(BLOCK_BYTES - 1u), BLOCK_BYTES);
	if (off < 0) {
		return -1;
	}
	pthread_mutex_lock(&nf.mu);
	if (nf.volatile_only || nf.tail - nf.head < QUEUE) {
		memset(nf.image + off, NVM_ERASED, BLOCK_BYTES);
	}
	int rc = enqueue((uint32_t)off, BLOCK_BYTES, true);
	pthread_mutex_unlock(&nf.mu);
	return rc;
}

// Every operation ends in the RAM image: none is ever in progress.
static int port_busy(void *ctx)
{
	(void)ctx;
	return 0;
}

static uint64_t port_now_us(void *ctx)
{
	(void)ctx;
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

static uint32_t since_us(uint64_t t0)
{
	uint64_t d = port_now_us(NULL) - t0;
	return d > UINT32_MAX ? UINT32_MAX : (uint32_t)d;
}

// A failed pwrite or fdatasync is never taken as done: the writer does it again
// (put_range, sync_file) after RETRY_FIRST_MS, doubling to RETRY_MAX_MS, for as
// long as it fails. Meanwhile nothing behind it is written or synced: the queue
// fills, and the store's next attempts fail as on a faulty flash. Each kind of
// failure is told when it happens, at most once every ERROR_SAY_US after the
// first, and told again when the call works.
#define RETRY_FIRST_MS 10u
#define RETRY_MAX_MS 1000u
#define ERROR_SAY_US 10000000u

struct failing {
	const char *call;
	unsigned long run;              // failures since the call last worked
	unsigned long unsaid;           // of them, not told yet
	uint64_t said_us;
};
static struct failing pwrite_failing = {.call = "pwrite"}, sync_failing = {.call = "fdatasync"};

static void failed(struct failing *f, int err, unsigned *wait_ms)
{
	f->run++;
	f->unsaid++;
	uint64_t now = port_now_us(NULL);
	pthread_mutex_lock(&nf.mu);
	nf.st.write_errors++;
	if (nf.failing == NULL) {
		nf.failing = f->call;
		nf.failing_us = now;
	}
	if (f->run == 1u || now - f->said_us >= ERROR_SAY_US) {
		post((struct note){.call = f->call, .err = err, .count = f->unsaid, .wait_ms = *wait_ms});
		f->unsaid = 0;
		f->said_us = now;
	}
	pthread_mutex_unlock(&nf.mu);
	struct timespec ts = {*wait_ms / 1000u, (long)(*wait_ms % 1000u) * 1000000L};
	while (nanosleep(&ts, &ts) != 0 && errno == EINTR) {
	}
	*wait_ms = *wait_ms * 2u > RETRY_MAX_MS ? RETRY_MAX_MS : *wait_ms * 2u;
}

static void worked(struct failing *f)
{
	if (f->run != 0u) {
		pthread_mutex_lock(&nf.mu);
		post((struct note){.call = f->call, .works = true, .count = f->run});
		f->run = 0;
		f->unsaid = 0;
		// the card is failing until both calls work: a re-put that works while
		// syncs still fail keeps the first failure's time
		if (pwrite_failing.run == 0u && sync_failing.run == 0u) {
			nf.failing = NULL;
		}
		pthread_mutex_unlock(&nf.mu);
	}
}

// Put file_image's [lo, hi) in the file, again until a pwrite takes all of it
// (a short write counts as failed). Without nf.mu.
static void put_range(uint32_t lo, uint32_t hi)
{
	unsigned wait_ms = RETRY_FIRST_MS;
	for (;;) {
		uint64_t t0 = nf.diagnostics ? port_now_us(NULL) : 0;
		ssize_t n = pwrite(nf.fd, file_image + lo, hi - lo, lo);
		int err = n < 0 ? errno : EIO;
		if (nf.diagnostics) {
			uint32_t took = since_us(t0);
			pthread_mutex_lock(&nf.mu);
			nf.st.write_max_us = took > nf.st.write_max_us ? took : nf.st.write_max_us;
			pthread_mutex_unlock(&nf.mu);
		}
		if (n == (ssize_t)(hi - lo)) {
			break;
		}
		failed(&pwrite_failing, err, &wait_ms);
	}
	worked(&pwrite_failing);
	unsynced_lo = lo < unsynced_lo ? lo : unsynced_lo;
	unsynced_hi = hi > unsynced_hi ? hi : unsynced_hi;
}

// fdatasync what is in the file, again until it works; under nf.mu, which it
// drops meanwhile. After a failed fdatasync the kernel may have dropped the
// failed writeback's pages as clean, the media holding anything there: the
// writer puts every byte it wrote since its last good sync in the file again
// before the next fdatasync. Only a good one moves nf.synced, so no erase runs
// on a sync that failed.
static void sync_file(void)
{
	uint64_t upto = nf.head;
	pthread_mutex_unlock(&nf.mu);
	unsigned wait_ms = RETRY_FIRST_MS;
	for (;;) {
		uint64_t t0 = nf.diagnostics ? port_now_us(NULL) : 0;
		int rc = fdatasync(nf.fd);
		int err = errno;
		if (nf.diagnostics) {
			uint32_t took = since_us(t0);
			pthread_mutex_lock(&nf.mu);
			nf.st.sync_max_us = took > nf.st.sync_max_us ? took : nf.st.sync_max_us;
			pthread_mutex_unlock(&nf.mu);
		}
		if (rc == 0) {
			break;
		}
		failed(&sync_failing, err, &wait_ms);
		if (unsynced_lo < unsynced_hi) {
			put_range(unsynced_lo, unsynced_hi);
		}
	}
	worked(&sync_failing);
	unsynced_lo = UINT32_MAX;
	unsynced_hi = 0;
	pthread_mutex_lock(&nf.mu);
	nf.synced = upto;
	pthread_cond_broadcast(&nf.done_cv);
}

// The writer keeps the file's own copy (file_image): the flash's state after
// the operations it has written. It takes them in the order they were issued,
// as many as it can up to the next erase, applies each to that copy with the
// bytes it left, and puts the range they changed in the file in one pwrite.
// Before an erase it syncs everything earlier: the store erases only the slot
// that is not authoritative, so the slot it sealed last is on the media before
// any byte of the other changes. Between two syncs the media keeps no order
// anyway, so a run of programs costs one write, not one each. Once it has
// caught up it syncs too: a save is on the media one sync after its last
// program, two syncs and a write behind the store. A write or sync that fails
// is done again until it works (put_range, sync_file).
static void *writer(void *arg)
{
	(void)arg;
	thread_make_best_effort("milan-nvm-file");
	pthread_mutex_lock(&nf.mu);
	for (;;) {
		if (nf.head == nf.tail) {
			if (nf.synced < nf.head) {
				sync_file();
			} else if (nf.stop) {
				break;
			} else {
				pthread_cond_wait(&nf.cv, &nf.mu);
			}
			continue;
		}
		if (op_queue[nf.head % QUEUE].erase && nf.synced < nf.head) {
			sync_file();
			continue;
		}
		// the run: from head up to the next erase; the store adds only at the tail
		uint64_t end = nf.head + 1u;
		while (end < nf.tail && !op_queue[end % QUEUE].erase) {
			end++;
		}
		uint64_t first = nf.head;
		pthread_mutex_unlock(&nf.mu);
		uint32_t lo = UINT32_MAX, hi = 0;
		for (uint64_t k = first; k < end; ++k) {
			const struct op *o = &op_queue[k % QUEUE];
			if (o->erase) {
				memset(file_image + o->off, NVM_ERASED, o->len);
			} else {
				memcpy(file_image + o->off, o->bytes, o->len);
			}
			lo = o->off < lo ? o->off : lo;
			hi = o->off + o->len > hi ? o->off + o->len : hi;
		}
		put_range(lo, hi);
		pthread_mutex_lock(&nf.mu);
		nf.head = end;
		pthread_cond_broadcast(&nf.done_cv);
	}
	nf.writer_done = true;
	pthread_cond_broadcast(&nf.done_cv);
	pthread_mutex_unlock(&nf.mu);
	return NULL;
}

// A file of the KLJ2 journal's size at the path is the earlier image's journal:
// it is moved aside to <path>.klj2, read back as the legacy range and never
// written, and the KLJ3 journal starts erased at the path.
static int take_legacy(const char *path)
{
	char aside[4096];
	if ((size_t)snprintf(aside, sizeof aside, "%s.klj2", path) >= sizeof aside) {
		return -ENAMETOOLONG;
	}
	if (pread(nf.fd, nf.legacy, (size_t)LEGACY_BYTES, 0) != (ssize_t)LEGACY_BYTES) {
		return -EIO;
	}
	close(nf.fd);
	nf.fd = -1;
	if (rename(path, aside) != 0) {
		return -errno;
	}
	nf.fd = open(path, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
	return nf.fd < 0 ? -errno : 0;
}

// nvm_file_open's error return: the journal file closed again
static int open_failed(int rc)
{
	if (nf.fd >= 0) {
		close(nf.fd);
		nf.fd = -1;
	}
	return rc;
}

// nf.mu and nf.done_cv, made once a process: a port opened again after
// nvm_file_close (the tests) keeps them, as POSIX makes initialising an
// initialised mutex or condition undefined
static pthread_once_t sync_made = PTHREAD_ONCE_INIT;
static int sync_rc;

static void make_sync(void)
{
	pthread_mutexattr_t ma;
	pthread_mutexattr_init(&ma);
	pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
	sync_rc = pthread_mutex_init(&nf.mu, &ma);
	pthread_mutexattr_destroy(&ma);
	if (sync_rc != 0) {
		return;
	}
	// a drain's deadline is on the monotonic clock, as the store's are
	pthread_condattr_t ca;
	pthread_condattr_init(&ca);
	pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
	sync_rc = pthread_cond_init(&nf.done_cv, &ca);
	pthread_condattr_destroy(&ca);
}

int nvm_file_open(const char *path, struct nvm_flash *port)
{
	pthread_once(&sync_made, make_sync);
	if (sync_rc != 0) {
		return -sync_rc;
	}
	// a port opened again after nvm_file_close (the tests) starts afresh
	nf.diagnostics = diagnostics_requested();
	nf.stop = false;
	nf.writer_done = false;
	nf.head = nf.tail = nf.synced = 0;
	nf.failing = NULL;
	nf.st = (struct nvm_file_stats){0};
	n_notes = 0;
	notes_lost = 0;
	atomic_store(&notes_waiting, false);
	nf.image = journal_image;
	nf.legacy = legacy_image;
	memset(nf.legacy, NVM_ERASED, (size_t)LEGACY_BYTES);
	*port = (struct nvm_flash){port_read, port_program, port_erase, port_busy, port_now_us, NULL};
	if (path == NULL) {
		// no media: erased flash that lives as long as the process
		nf.volatile_only = true;
		memset(nf.image, NVM_ERASED, (size_t)JOURNAL_BYTES);
		return 0;
	}
	nf.fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
	if (nf.fd < 0) {
		return -errno;
	}
	struct stat st;
	if (fstat(nf.fd, &st) != 0) {
		return open_failed(-errno);
	}
	if (st.st_size == (off_t)LEGACY_BYTES) {
		int rc = take_legacy(path);
		if (rc != 0) {
			return open_failed(rc);
		}
		st.st_size = 0;
	}
	if (st.st_size == 0) {
		// a new journal is erased flash
		memset(nf.image, NVM_ERASED, (size_t)JOURNAL_BYTES);
		if (pwrite(nf.fd, nf.image, (size_t)JOURNAL_BYTES, 0) != (ssize_t)JOURNAL_BYTES || fsync(nf.fd) != 0) {
			return open_failed(errno != 0 ? -errno : -EIO);
		}
	} else if (st.st_size != (off_t)JOURNAL_BYTES ||
		   pread(nf.fd, nf.image, (size_t)JOURNAL_BYTES, 0) != (ssize_t)JOURNAL_BYTES) {
		return open_failed(-EINVAL);
	}
	memcpy(file_image, nf.image, (size_t)JOURNAL_BYTES);
	unsynced_lo = UINT32_MAX;
	unsynced_hi = 0;
	int rc = pthread_create(&nf.writer, NULL, writer, NULL);
	if (rc != 0) {
		return open_failed(-rc);
	}
	nf.writer_started = true;
	return 0;
}

int nvm_file_drain(unsigned budget_ms)
{
	if (nf.volatile_only || nf.fd < 0 || !nf.writer_started) {
		return 0;
	}
	struct timespec until;
	clock_gettime(CLOCK_MONOTONIC, &until);
	until.tv_sec += budget_ms / 1000u;
	until.tv_nsec += (long)(budget_ms % 1000u) * 1000000L;
	if (until.tv_nsec >= 1000000000L) {
		until.tv_sec++;
		until.tv_nsec -= 1000000000L;
	}
	pthread_mutex_lock(&nf.mu);
	nf.stop = true;
	pthread_cond_signal(&nf.cv);
	while (!nf.writer_done && pthread_cond_timedwait(&nf.done_cv, &nf.mu, &until) == 0) {
	}
	bool done = nf.writer_done;
	pthread_mutex_unlock(&nf.mu);
	if (!done) {
		return -ETIMEDOUT;
	}
	// past writer_done the writer only unlocks nf.mu and exits, which CPU 0 may
	// not run soon: no unbounded pthread_join here (thread_end.h). nf is static.
	pthread_detach(nf.writer);
	nf.writer_started = false;
	close(nf.fd);
	nf.fd = -1;
	return 0;
}

void nvm_file_close(void)
{
	if (nf.volatile_only || nf.fd < 0 || !nf.writer_started) {
		return;
	}
	pthread_mutex_lock(&nf.mu);
	nf.stop = true;
	pthread_cond_signal(&nf.cv);
	while (!nf.writer_done) {
		pthread_cond_wait(&nf.done_cv, &nf.mu);
	}
	pthread_mutex_unlock(&nf.mu);
	pthread_join(nf.writer, NULL);
	nf.writer_started = false;
	close(nf.fd);
	nf.fd = -1;
}

void nvm_file_stats(struct nvm_file_stats *out)
{
	pthread_mutex_lock(&nf.mu);
	*out = nf.st;
	out->written = nf.volatile_only ? nf.st.issued : nf.head;
	out->synced = nf.volatile_only ? nf.st.issued : nf.synced;
	out->failing = nf.failing;
	out->failing_ms = nf.failing == NULL ? 0u : since_us(nf.failing_us) / 1000u;
	pthread_mutex_unlock(&nf.mu);
}
