// SPDX-License-Identifier: Apache-2.0
// The file port's order on the media (src/nvm_file.h), with every operation
// ending in the RAM image and the writer behind it. The medium is modelled:
// a pwrite changes the file (the page cache), an fdatasync makes the media
// the file; a power cut keeps the media. Every write and every sync is slow
// (WRITE_US, SYNC_US), so the queue holds several saves at once.
//
// The kernel may write a dirty page back at any time, in any order, so at a
// power cut a page written since the last sync began may hold anything: a
// slot with such a page counts as torn, whatever the file holds.
//
// A store-like driver makes SAVES saves back to back as the store does: an
// erase of the slot that is not authoritative, its pages programmed with the
// save's number, the last page last (the seal), each operation issued once
// busy() is 0. Checked at every write and every sync, the instants a power
// cut can take:
//   - the media holds a whole save in one slot at least, once the first save
//     is synced (a power cut never leaves both slots torn), and never one
//     older than the last save whose final sync has returned
//   - the file is always the flash as it was after some operation, never a
//     later one (the writer writes each operation's own bytes, not the RAM
//     image's, which may have moved on), and that operation only moves forward
// and, at the end:
//   - every program and erase ended (busy() 0) at once: under 1 ms each
//   - nvm_file_drain() with a budget shorter than a sync returns -ETIMEDOUT
//     within that budget plus 50 ms, and a later nvm_file_close() finishes
//   - the file then holds the RAM image, and every save is accounted for
//     (nvm_file_stats: issued = written = synced)
//   - a medium that writes nothing fills the queue after NVM_FILE_QUEUE
//     operations: the next is refused and leaves the image as it was
// Then the same saves on a medium that fails: an fdatasync fails once with EIO
// (as Linux does, the failed writeback's pages are left clean and the media
// holds garbage there), and pwrites fail with ENOSPC FAILED_WRITES times in a
// row. Every power-cut instant still holds a whole save and none older than the
// last synced, every failure is told when it happens (nvm_file_report), and
// the file ends as the RAM image, every operation synced.
#define _GNU_SOURCE
#include "nvm_file.h"
#include "nvm_shape.h"
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define WRITE_US 20000u
#define SYNC_US 30000u
#define SAVES 12u
#define PAGES 29u                       // a container's pages (NVM_IMG_LEN 7384)
#define FAILED_WRITES 5
#define FOLLOW_S 20.0                   // the longest wait for the writer to sync a save
#define MAX_OPS 1024u

static pthread_mutex_t mm = PTHREAD_MUTEX_INITIALIZER;
static uint8_t file_copy[NVM_JOURNAL_SIZE];     // what the page cache holds
static uint8_t media[NVM_JOURNAL_SIZE];         // what the last sync put on the media
static bool dirty[NVM_JOURNAL_SIZE / NVM_FLASH_PAGE];   // written since that sync began
static atomic_bool modelling, stall;
static atomic_uint sync_us = SYNC_US;
static atomic_int fail_syncs, fail_writes;      // the next n fdatasyncs / pwrites fail
static unsigned writes, syncs, cut_checks, cut_bad, stale_bad, failed_syncs, failed_writes;
static uint32_t newest_synced_save;             // the driver's: the last save known on the media
static bool follow_timed_out;

// The flash's history as the driver issued it, recorded before each call: the
// file must always equal the flash after some prefix of it (history_at).
static struct {
	uint32_t off, len;
	bool erase;
	uint8_t bytes[NVM_FLASH_PAGE];
} history[MAX_OPS];
static unsigned history_len, history_at, prefix_bad;
static bool prefix_on;
static uint8_t prefix_image[NVM_JOURNAL_SIZE];

static void prefix_reset(void)
{
	history_len = history_at = 0;
	memset(prefix_image, 0xff, sizeof prefix_image);
}

static void record(uint32_t addr, const uint8_t *bytes, uint32_t len, bool erase)
{
	pthread_mutex_lock(&mm);
	if (history_len < MAX_OPS) {
		history[history_len].off = addr - NVM_JOURNAL_OFFSET;
		history[history_len].len = len;
		history[history_len].erase = erase;
		if (!erase) memcpy(history[history_len].bytes, bytes, len);
		history_len++;
	}
	pthread_mutex_unlock(&mm);
}

// under mm, after a write: move history_at forward until the file is the flash
// after that many operations; none such is a file no flash ever held
static void prefix_check(void)
{
	while (memcmp(prefix_image, file_copy, sizeof file_copy) != 0) {
		if (history_at == history_len) {
			prefix_bad++;
			prefix_on = false;      // one is enough
			return;
		}
		uint32_t o = history[history_at].off, n = history[history_at].len;
		if (history[history_at].erase) {
			memset(prefix_image + o, 0xff, n);
		} else {
			for (uint32_t k = 0; k < n; ++k) prefix_image[o + k] &= history[history_at].bytes[k];
		}
		history_at++;
	}
}

static unsigned logged;
static void count_log(int level, const char *fmt, ...)
{
	(void)level;
	(void)fmt;
	__atomic_add_fetch(&logged, 1u, __ATOMIC_RELAXED);
}

static double ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

// a slot holds a whole save at a power cut when none of its pages was written
// since the last sync began and its PAGES pages carry one save number, the
// seal's included: the number of that save, else 0
static uint32_t whole(const uint8_t *m, unsigned slot)
{
	const uint8_t *p = m + slot * NVM_SLOT_BYTES;
	for (unsigned k = 0; k < NVM_SLOT_BYTES / NVM_FLASH_PAGE; ++k)
		if (dirty[slot * (NVM_SLOT_BYTES / NVM_FLASH_PAGE) + k]) return 0;
	uint32_t n;
	memcpy(&n, p, sizeof n);
	if (n == 0 || n == 0xffffffffu) return 0;
	for (unsigned k = 0; k < PAGES; ++k) {
		uint32_t v;
		memcpy(&v, p + k * NVM_FLASH_PAGE, sizeof v);
		if (v != n) return 0;
	}
	return n;
}

// a power cut now: the media must hold a whole save, and none older than the
// last one synced
static void cut_check(void)
{
	uint32_t a = whole(media, 0), b = whole(media, 1), best = a > b ? a : b;
	cut_checks++;
	if (newest_synced_save != 0 && best == 0) cut_bad++;
	if (best < newest_synced_save) stale_bad++;
}

ssize_t __real_pwrite(int, const void *, size_t, off_t);
ssize_t __wrap_pwrite(int fd, const void *buf, size_t len, off_t off)
{
	if (!atomic_load(&modelling)) return __real_pwrite(fd, buf, len, off);
	while (atomic_load(&stall)) usleep(1000);
	usleep(WRITE_US);
	if (atomic_load(&fail_writes) > 0) {
		atomic_fetch_sub(&fail_writes, 1);
		pthread_mutex_lock(&mm);
		failed_writes++;
		pthread_mutex_unlock(&mm);
		errno = ENOSPC;
		return -1;
	}
	pthread_mutex_lock(&mm);
	memcpy(file_copy + off, buf, len);
	for (size_t k = off / NVM_FLASH_PAGE; k < (off + len + NVM_FLASH_PAGE - 1) / NVM_FLASH_PAGE; ++k) dirty[k] = true;
	writes++;
	cut_check();
	if (prefix_on) prefix_check();
	pthread_mutex_unlock(&mm);
	return __real_pwrite(fd, buf, len, off);
}

int __real_fdatasync(int);
int __wrap_fdatasync(int fd)
{
	if (!atomic_load(&modelling)) return __real_fdatasync(fd);
	while (atomic_load(&stall)) usleep(1000);
	pthread_mutex_lock(&mm);
	uint8_t *snap = malloc(sizeof file_copy);
	memcpy(snap, file_copy, sizeof file_copy);
	bool *was = malloc(sizeof dirty);
	memcpy(was, dirty, sizeof dirty);
	pthread_mutex_unlock(&mm);
	usleep(atomic_load(&sync_us));
	bool fail = atomic_load(&fail_syncs) > 0;
	if (fail) atomic_fetch_sub(&fail_syncs, 1);
	pthread_mutex_lock(&mm);
	// the pages dirty when the sync began go to the media, as the file held
	// them then (a page written since stays dirty); a failed sync leaves them
	// clean with garbage on the media, as Linux does after an EIO writeback
	for (size_t k = 0; k < sizeof dirty; ++k) {
		if (!was[k]) continue;
		if (fail) {
			memset(media + k * NVM_FLASH_PAGE, (int)(0x5a + k), NVM_FLASH_PAGE);    // no two pages alike
			dirty[k] = false;
			continue;
		}
		memcpy(media + k * NVM_FLASH_PAGE, snap + k * NVM_FLASH_PAGE, NVM_FLASH_PAGE);
		if (memcmp(file_copy + k * NVM_FLASH_PAGE, snap + k * NVM_FLASH_PAGE, NVM_FLASH_PAGE) == 0)
			dirty[k] = false;
	}
	free(was);
	if (fail) failed_syncs++; else syncs++;
	cut_check();
	pthread_mutex_unlock(&mm);
	free(snap);
	if (fail) {
		errno = EIO;
		return -1;
	}
	return __real_fdatasync(fd);
}

static double worst_op;

static void issued(const struct nvm_flash *f, double t0)
{
	double t = ms() - t0;
	worst_op = t > worst_op ? t : worst_op;
	while (f->busy(f->ctx) != 0) usleep(100);
}

// one save of number n into slot: erase, the pages, the seal (page 0) last
static void save(const struct nvm_flash *f, unsigned slot, uint32_t n)
{
	uint32_t base = (slot ? NVM_SLOT_B : NVM_SLOT_A);
	record(base & ~(NVM_ERASE_BLOCK - 1u), NULL, NVM_ERASE_BLOCK, true);
	double t0 = ms();
	f->erase(f->ctx, base);
	issued(f, t0);
	uint8_t page[NVM_FLASH_PAGE];
	memset(page, 0, sizeof page);
	memcpy(page, &n, sizeof n);
	for (unsigned k = 1; k <= PAGES; ++k) {
		unsigned at = k % PAGES;        // pages 1..28, then 0, the seal
		record(base + at * NVM_FLASH_PAGE, page, sizeof page, false);
		t0 = ms();
		f->program(f->ctx, base + at * NVM_FLASH_PAGE, page, sizeof page);
		issued(f, t0);
	}
}

static uint64_t ops_after[SAVES + 1];
static uint64_t backlog;

static uint64_t ops_issued(void)
{
	struct nvm_file_stats st;
	nvm_file_stats(&st);
	return st.issued;
}

// mark the saves the writer has synced; with wait, until it has synced save n,
// FOLLOW_S at most (a writer that never syncs fails the test, not hangs it)
static void follow(uint32_t n, bool wait)
{
	double until = ms() + FOLLOW_S * 1e3;
	for (;;) {
		nvm_file_report();      // the writer's failures, told here as milan-ctrld's loop tells them
		struct nvm_file_stats st;
		nvm_file_stats(&st);
		pthread_mutex_lock(&mm);
		while (newest_synced_save < n && ops_after[newest_synced_save + 1u] <= st.synced) newest_synced_save++;
		uint32_t got = newest_synced_save;
		pthread_mutex_unlock(&mm);
		if (!wait || got >= n) return;
		if (ms() > until) {
			follow_timed_out = true;
			return;
		}
		usleep(1000);
	}
}

// a new journal with nothing on the media or in the model yet
static void model_reset(void)
{
	pthread_mutex_lock(&mm);
	newest_synced_save = 0;
	memset(dirty, 0, sizeof dirty);
	memset(file_copy, 0xff, sizeof file_copy);
	memset(media, 0xff, sizeof media);
	prefix_reset();
	pthread_mutex_unlock(&mm);
}

// SAVES saves back to back, alternating slots as the store does; the driver
// learns a save is on the media when the writer has synced every operation of
// it. With faults, once save 2 is on the media the next fdatasync fails (so a
// whole save is there to lose), and once save 4 is, the next FAILED_WRITES
// pwrites.
static void run_saves(const struct nvm_flash *f, bool faults)
{
	for (uint32_t n = 1; n <= SAVES; ++n) {
		if (faults && n == 3u) {
			follow(2, true);
			atomic_store(&fail_syncs, 1);
		}
		if (faults && n == 5u) {
			follow(4, true);
			atomic_store(&fail_writes, FAILED_WRITES);
		}
		save(f, n % 2u, n);
		ops_after[n] = ops_issued();
		follow(n, n == SAVES / 2u);
		if (!faults && n == SAVES - 1u) {
			struct nvm_file_stats b;
			nvm_file_stats(&b);
			backlog = b.issued - b.written;
		}
	}
	follow(SAVES, true);
}

int main(void)
{
	char dir[] = "/tmp/test_nvm_file_order.XXXXXX", path[80];
	if (!mkdtemp(dir)) return 2;
	snprintf(path, sizeof path, "%s/journal.bin", dir);
	nvm_file_set_log(count_log);
	struct nvm_flash f;
	if (nvm_file_open(path, &f) != 0) return 2;
	model_reset();
	prefix_on = true;
	atomic_store(&modelling, true);
	run_saves(&f, false);
	prefix_on = false;
	struct nvm_file_stats st;
	// a drain shorter than a sync on a medium now 2 s to sync
	atomic_store(&sync_us, 2000000u);
	uint8_t page[NVM_FLASH_PAGE];
	memset(page, 0, sizeof page);
	uint32_t n = SAVES + 1u;
	memcpy(page, &n, sizeof n);
	f.program(f.ctx, NVM_SLOT_B + 40u * NVM_FLASH_PAGE, page, sizeof page);   // outside the containers
	double t0 = ms();
	int drained = nvm_file_drain(100);
	double drain_ms = ms() - t0;
	nvm_file_close();
	nvm_file_stats(&st);
	bool accounted = st.issued == st.written && st.written == st.synced;

	// the file holds the RAM image
	uint8_t *ram = malloc(NVM_JOURNAL_SIZE), *back = malloc(NVM_JOURNAL_SIZE);
	f.read(f.ctx, NVM_JOURNAL_OFFSET, ram, NVM_JOURNAL_SIZE);
	int fd = open(path, O_RDONLY);
	bool kept = fd >= 0 && pread(fd, back, NVM_JOURNAL_SIZE, 0) == (ssize_t)NVM_JOURNAL_SIZE &&
		    memcmp(ram, back, NVM_JOURNAL_SIZE) == 0;
	if (fd >= 0) close(fd);
	atomic_store(&modelling, false);

	// a medium that writes nothing: the queue fills, the next operation is refused
	// (a new journal: no save in it to keep)
	unlink(path);
	pthread_mutex_lock(&mm);
	uint32_t reached = newest_synced_save;
	pthread_mutex_unlock(&mm);
	model_reset();
	struct nvm_flash g;
	if (nvm_file_open(path, &g) != 0) return 2;
	atomic_store(&stall, true);
	atomic_store(&modelling, true);
	int refused_at = -1;
	uint8_t zero[NVM_FLASH_PAGE];
	memset(zero, 0, sizeof zero);
	for (unsigned k = 0; k < NVM_FILE_QUEUE + 8u && refused_at < 0; ++k) {
		uint32_t at = NVM_SLOT_A + (k % (NVM_SLOT_BYTES / NVM_FLASH_PAGE)) * NVM_FLASH_PAGE;
		if (k == NVM_FILE_QUEUE) at = NVM_SLOT_B;       // a page still erased in the image
		if (g.program(g.ctx, at, zero, sizeof zero) != 0) {
			refused_at = (int)k;
			uint8_t b[4];
			g.read(g.ctx, at, b, sizeof b);
			if (b[0] != 0xff) refused_at = -2;      // the refused program changed the image
		}
	}
	atomic_store(&stall, false);
	nvm_file_close();
	atomic_store(&modelling, false);
	unlink(path);

	// the same saves on a medium that fails now and then
	unsigned cut_bad_before = cut_bad, stale_bad_before = stale_bad;
	model_reset();
	struct nvm_flash h;
	if (nvm_file_open(path, &h) != 0) return 2;
	prefix_on = true;
	atomic_store(&modelling, true);
	run_saves(&h, true);
	prefix_on = false;
	pthread_mutex_lock(&mm);
	uint32_t faults_reached = newest_synced_save;
	pthread_mutex_unlock(&mm);
	nvm_file_close();
	struct nvm_file_stats fs;
	nvm_file_stats(&fs);
	atomic_store(&modelling, false);
	h.read(h.ctx, NVM_JOURNAL_OFFSET, ram, NVM_JOURNAL_SIZE);
	fd = open(path, O_RDONLY);
	bool faults_kept = fd >= 0 && pread(fd, back, NVM_JOURNAL_SIZE, 0) == (ssize_t)NVM_JOURNAL_SIZE &&
			   memcmp(ram, back, NVM_JOURNAL_SIZE) == 0;
	if (fd >= 0) close(fd);
	unsigned faults_cut_bad = cut_bad - cut_bad_before, faults_stale = stale_bad - stale_bad_before;
	bool faults_ok = faults_cut_bad == 0 && faults_stale == 0 && faults_reached == SAVES && faults_kept &&
			 failed_syncs == 1u && failed_writes == (unsigned)FAILED_WRITES &&
			 fs.write_errors == 1u + FAILED_WRITES && fs.issued == fs.synced && logged >= 2u;
	unlink(path);
	rmdir(dir);
	free(ram);
	free(back);

	bool ok = worst_op < 1.0 && cut_bad == 0 && stale_bad == 0 && reached == SAVES && prefix_bad == 0 &&
		  !follow_timed_out && drained == -ETIMEDOUT && drain_ms < 150.0 && accounted && kept &&
		  refused_at == (int)NVM_FILE_QUEUE && faults_ok;
	printf("nvm file order: %u saves on a medium of %u ms writes and %u ms syncs: worst operation %.3f ms, "
	       "a backlog of %llu operations at save %u; %u writes, %u syncs, %u power-cut instants: %u with no whole "
	       "save, %u older than the last synced (save %u); the file a flash state at every write: %s%s; "
	       "drain(100 ms) on a 2 s sync "
	       "%s after %.1f ms; closed: issued %llu written %llu synced %llu, file = image %d; queue refuses at %d "
	       "(NVM_FILE_QUEUE %u); faults (%u fdatasync EIO, %u pwrite ENOSPC): %u instants with no whole save, %u older, "
	       "synced to save %u, write errors %lu, %u logged, file = image %d, issued %llu synced %llu: %s\n",
	       SAVES, WRITE_US / 1000u, SYNC_US / 1000u, worst_op, (unsigned long long)backlog, SAVES - 1u, writes, syncs,
	       cut_checks, cut_bad - faults_cut_bad, stale_bad - faults_stale, reached,
	       prefix_bad == 0 ? "yes" : "NO", follow_timed_out ? ", a save still unsynced after FOLLOW_S (20 s)" : "",
	       drained == -ETIMEDOUT ? "timed out" : "returned", drain_ms, (unsigned long long)st.issued,
	       (unsigned long long)st.written, (unsigned long long)st.synced, kept, refused_at, NVM_FILE_QUEUE,
	       failed_syncs, failed_writes, faults_cut_bad, faults_stale, faults_reached, fs.write_errors, logged,
	       faults_kept, (unsigned long long)fs.issued, (unsigned long long)fs.synced, ok ? "PASS" : "FAIL");
	return ok ? 0 : 1;
}
