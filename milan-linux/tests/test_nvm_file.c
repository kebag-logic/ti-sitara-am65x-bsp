// SPDX-License-Identifier: Apache-2.0
// The saved-state store's flash port on a file (src/nvm_file.h), on a medium
// whose sync takes 200 ms and whose every write takes 60 ms, both beyond the
// flash part's page program timeout (the board under load, where a pwrite
// into the journal waits for the file system's journal and for CPU 0):
//   - a page program ends (busy() 0) within MILAN_NVM_PROGRAM_TIMEOUT_MS: the
//     store must not fail, and after three attempts abandon, a save because
//     the card is slow to sync or to write
//   - an erase reaches the file only after a sync that began once every
//     earlier write was in the file: the slot sealed last is on the media
//     before the other slot is erased
//   - once closed, the file holds the RAM image, synced
#define _GNU_SOURCE
#include "nvm_file.h"
#include "nvm_shape.h"
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

// the event order the medium saw: a write's end, a sync's start and end
static atomic_uint clock_seq;
static atomic_uint last_write_end, last_sync_start_covering, erase_write_start, erase_saw_sync;
static atomic_bool slow;
static atomic_uint syncs;
static atomic_uint erase_off;      // main's, read by the writer's pwrite

ssize_t __real_pwrite(int, const void *, size_t, off_t);
ssize_t __wrap_pwrite(int fd, const void *buf, size_t len, off_t off)
{
	if (atomic_load(&slow) && (uint32_t)off == atomic_load(&erase_off) && len == NVM_ERASE_BLOCK) {
		// a sync that began after the last earlier write, and ended before now
		atomic_store(&erase_saw_sync, atomic_load(&last_sync_start_covering) != 0);
		atomic_store(&erase_write_start, atomic_fetch_add(&clock_seq, 1) + 1);
	}
	if (atomic_load(&slow)) usleep(60000);
	ssize_t rc = __real_pwrite(fd, buf, len, off);
	atomic_store(&last_write_end, atomic_fetch_add(&clock_seq, 1) + 1);
	atomic_store(&last_sync_start_covering, 0);
	return rc;
}

int __real_fdatasync(int);
int __wrap_fdatasync(int fd)
{
	unsigned start = atomic_fetch_add(&clock_seq, 1) + 1;
	bool covers = start > atomic_load(&last_write_end);
	if (atomic_load(&slow)) usleep(200000);
	int rc = __real_fdatasync(fd);
	atomic_fetch_add(&syncs, 1);
	// covering only if no write ended while it ran
	if (covers && atomic_load(&last_write_end) < start) atomic_store(&last_sync_start_covering, start);
	return rc;
}

static double ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

static double until_idle(const struct nvm_flash *f)
{
	double begin = ms();
	while (f->busy(f->ctx) == 1) usleep(200);
	return ms() - begin;
}

int main(void)
{
	char dir[] = "/tmp/test_nvm_file.XXXXXX", path[64];
	if (!mkdtemp(dir)) return 2;
	snprintf(path, sizeof path, "%s/journal.bin", dir);
	struct nvm_flash f;
	if (nvm_file_open(path, &f) != 0) return 2;
	uint8_t page[NVM_FLASH_PAGE];
	memset(page, 0x5a, sizeof page);
	atomic_store(&slow, true);

	// slot A: erase its first block, program a page
	f.erase(f.ctx, NVM_SLOT_A);
	double erase_a = until_idle(&f);
	double worst_program = 0;
	for (unsigned k = 0; k < 4; ++k) {
		f.program(f.ctx, NVM_SLOT_A + k * NVM_FLASH_PAGE, page, sizeof page);
		double t = until_idle(&f);
		worst_program = t > worst_program ? t : worst_program;
	}
	// slot B's erase: what slot A holds must be on the media first
	atomic_store(&erase_off, NVM_SLOT_B - NVM_JOURNAL_OFFSET);
	f.erase(f.ctx, NVM_SLOT_B);
	double erase_b = until_idle(&f);
	// the erase's write may follow busy() 0: read the order once the port is closed
	nvm_file_close();
	bool ordered = atomic_load(&erase_saw_sync) && atomic_load(&erase_write_start) != 0;
	atomic_store(&slow, false);

	// the file holds what the port wrote
	uint8_t back[NVM_FLASH_PAGE];
	int fd = open(path, O_RDONLY);
	bool kept = fd >= 0 && pread(fd, back, sizeof back, 3 * NVM_FLASH_PAGE) == (ssize_t)sizeof back &&
		    memcmp(back, page, sizeof page) == 0;
	if (fd >= 0) close(fd);
	unlink(path);
	rmdir(dir);
	printf("nvm file port, 200 ms syncs, 60 ms writes: page program worst %.1f ms (timeout %u ms), erase A %.1f ms, "
	       "erase B %.1f ms after a covering sync %d, syncs %u, file kept %d\n",
	       worst_program, (unsigned)MILAN_NVM_PROGRAM_TIMEOUT_MS, erase_a, erase_b, ordered,
	       atomic_load(&syncs), kept);
	return !(worst_program < MILAN_NVM_PROGRAM_TIMEOUT_MS && ordered && kept);
}
