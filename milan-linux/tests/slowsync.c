// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// slowsync.c - a medium slower to sync than the host's, for milan-ctrld under
// run-netns-nvm.sh step 5, run-netns-acmp-stall.sh and run-netns-maap-stall.sh:
// preloaded (LD_PRELOAD), it adds SLOWSYNC_US microseconds to every fsync and
// fdatasync, and to every write or pwrite on a file opened O_SYNC or O_DSYNC.
// The saved state then pays a slow card's price for each synced write it
// makes: the store's save thirty times, the binding log's once
// (src/binding_log.h).
//
// The pause follows the call, unless SLOWSYNC_BEFORE=1: then it comes first,
// and a synced write's bytes reach the file only once the pause is over. A
// process killed inside the pause then leaves the file as a power cut would
// leave a card that had not yet taken the write.
//
// build: cc -shared -fPIC -o slowsync.so slowsync.c -ldl

#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

static void pause_for_sync(void)
{
	const char *us = getenv("SLOWSYNC_US");
	long n = us != NULL ? strtol(us, NULL, 10) : 0;
	if (n > 0) {
		struct timespec ts = {n / 1000000, (n % 1000000) * 1000};
		nanosleep(&ts, NULL);
	}
}

static int before(void)
{
	const char *b = getenv("SLOWSYNC_BEFORE");
	return b != NULL && strcmp(b, "1") == 0;
}

static int synced(int fd)
{
	int flags = fcntl(fd, F_GETFL);
	return flags >= 0 && (flags & (O_SYNC | O_DSYNC)) != 0;
}

int fsync(int fd)
{
	int (*real)(int) = (int (*)(int))dlsym(RTLD_NEXT, "fsync");
	if (before()) {
		pause_for_sync();
		return real(fd);
	}
	int rc = real(fd);
	pause_for_sync();
	return rc;
}

int fdatasync(int fd)
{
	int (*real)(int) = (int (*)(int))dlsym(RTLD_NEXT, "fdatasync");
	if (before()) {
		pause_for_sync();
		return real(fd);
	}
	int rc = real(fd);
	pause_for_sync();
	return rc;
}

ssize_t pwrite(int fd, const void *buf, size_t n, off_t at)
{
	ssize_t (*real)(int, const void *, size_t, off_t) =
		(ssize_t (*)(int, const void *, size_t, off_t))dlsym(RTLD_NEXT, "pwrite");
	int slow = synced(fd);
	if (slow && before()) {
		pause_for_sync();
		return real(fd, buf, n, at);
	}
	ssize_t rc = real(fd, buf, n, at);
	if (slow) {
		pause_for_sync();
	}
	return rc;
}

ssize_t write(int fd, const void *buf, size_t n)
{
	ssize_t (*real)(int, const void *, size_t) = (ssize_t (*)(int, const void *, size_t))dlsym(RTLD_NEXT, "write");
	int slow = synced(fd);
	if (slow && before()) {
		pause_for_sync();
		return real(fd, buf, n);
	}
	ssize_t rc = real(fd, buf, n);
	if (slow) {
		pause_for_sync();
	}
	return rc;
}

ssize_t pwrite64(int fd, const void *buf, size_t n, off_t at)
{
	return pwrite(fd, buf, n, at);
}
