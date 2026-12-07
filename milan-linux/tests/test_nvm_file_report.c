// SPDX-License-Identifier: Apache-2.0
// What the saved-state file port (src/nvm_file.h) tells, and on which thread:
//   - the writer's failures are told only on the thread that calls
//     nvm_file_report (milan-ctrld's main loop), never on the writer's own:
//     a log call takes locks without priority inheritance (syslog's, stdio's),
//     and the main thread, real-time on the board, must never wait on a
//     preempted best-effort writer holding one; and both the failure and its
//     "works again" are told once nvm_file_report runs
//   - with the writer stalled, the queue refuses operations past
//     NVM_FILE_QUEUE; once the writer goes on, every operation the queue took
//     is in the file and synced: the stats' operations, in the file and synced
//     are equal again, and the refused are counted apart
#define _GNU_SOURCE
#include "nvm_file.h"
#include "nvm_shape.h"
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

// nvm_file_report: absent from a port whose writer tells its failures itself
extern void nvm_file_report(void) __attribute__((weak));

static atomic_int failing_writes;       // pwrites still to fail with EIO
static atomic_bool hold;                // pwrites wait while set
static atomic_bool holding;             // a pwrite is waiting

ssize_t __real_pwrite(int, const void *, size_t, off_t);
ssize_t __wrap_pwrite(int fd, const void *buf, size_t len, off_t off)
{
	while (atomic_load(&hold)) {
		atomic_store(&holding, true);
		usleep(1000);
	}
	if (atomic_load(&failing_writes) > 0) {
		atomic_fetch_sub(&failing_writes, 1);
		errno = EIO;
		return -1;
	}
	return __real_pwrite(fd, buf, len, off);
}

int __real_fdatasync(int);
int __wrap_fdatasync(int fd)
{
	return __real_fdatasync(fd);
}

static pthread_t main_thread;
static atomic_int lines, foreign_lines, failed_lines, works_lines;

static void count_log(int level, const char *fmt, ...)
{
	(void)level;
	char line[512];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(line, sizeof line, fmt, ap);
	va_end(ap);
	atomic_fetch_add(&lines, 1);
	if (!pthread_equal(pthread_self(), main_thread)) {
		atomic_fetch_add(&foreign_lines, 1);
	}
	if (strstr(line, "pwrite failed") != NULL) {
		atomic_fetch_add(&failed_lines, 1);
	}
	if (strstr(line, "pwrite works again") != NULL) {
		atomic_fetch_add(&works_lines, 1);
	}
	printf("  told: %s\n", line);
}

static bool wait_for(bool (*cond)(void), unsigned ms)
{
	for (unsigned k = 0; k < ms && !cond(); ++k) {
		usleep(1000);
	}
	return cond();
}

static bool all_synced(void)
{
	struct nvm_file_stats s;
	nvm_file_stats(&s);
	return s.synced == s.issued;
}

static bool writer_held(void)
{
	return atomic_load(&holding);
}

int main(void)
{
	main_thread = pthread_self();
	char dir[] = "/tmp/test_nvm_file_report.XXXXXX", path[80];
	if (!mkdtemp(dir)) return 2;
	snprintf(path, sizeof path, "%s/journal.bin", dir);
	nvm_file_set_log(count_log);
	struct nvm_flash f;
	if (nvm_file_open(path, &f) != 0) return 2;
	uint8_t page[NVM_FLASH_PAGE];
	memset(page, 0x5a, sizeof page);

	// 1. three failed pwrites, then the writer's retry works
	atomic_store(&failing_writes, 3);
	f.program(f.ctx, NVM_SLOT_A, page, sizeof page);
	bool synced1 = wait_for(all_synced, 10000);
	int before_report = atomic_load(&lines);
	if (nvm_file_report != NULL) {
		nvm_file_report();
	}
	struct nvm_file_stats s1;
	nvm_file_stats(&s1);
	bool told_here = atomic_load(&foreign_lines) == 0 && atomic_load(&failed_lines) >= 1 &&
			 atomic_load(&works_lines) == 1;
	printf("1. three pwrites failing: write errors %lu; lines told %d (%d of them before the owner's report, "
	       "%d on another thread than the owner's), failed %d, works again %d: %s\n",
	       s1.write_errors, atomic_load(&lines), before_report, atomic_load(&foreign_lines),
	       atomic_load(&failed_lines), atomic_load(&works_lines), synced1 && told_here ? "PASS" : "FAIL");

	// 2. the writer held in a pwrite: the queue fills and refuses; then it goes on
	atomic_store(&hold, true);
	f.program(f.ctx, NVM_SLOT_A + NVM_FLASH_PAGE, page, sizeof page);
	bool held = wait_for(writer_held, 5000);
	unsigned sent = 0, refused = 0;
	for (unsigned k = 0; k < NVM_FILE_QUEUE + 100u; ++k) {
		uint32_t at = NVM_SLOT_A + (2u + k % 200u) * NVM_FLASH_PAGE;
		refused += f.program(f.ctx, at, page, sizeof page) != 0;
		sent++;
	}
	atomic_store(&hold, false);
	bool synced2 = wait_for(all_synced, 20000);
	if (nvm_file_report != NULL) {
		nvm_file_report();
	}
	int drained = nvm_file_drain(10000);
	struct nvm_file_stats s2;
	nvm_file_stats(&s2);
	bool counted = held && refused > 0 && s2.refused == refused && s2.issued == s2.written &&
		       s2.written == s2.synced && s2.issued == s1.issued + 1u + sent - refused;
	printf("2. the writer held: %u operations sent, %u refused; stats: %llu operations, %llu in the file, "
	       "%llu synced, refused %lu; drained %d: %s\n",
	       sent, refused, (unsigned long long)s2.issued, (unsigned long long)s2.written,
	       (unsigned long long)s2.synced, s2.refused, drained,
	       counted && synced2 && drained == 0 ? "PASS" : "FAIL");

	unlink(path);
	rmdir(dir);
	bool pass = synced1 && told_here && counted && synced2 && drained == 0;
	printf("nvm file report: %s\n", pass ? "PASS" : "FAIL");
	return pass ? 0 : 1;
}
