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
// SLOWWRITE_US adds that many microseconds before every pwrite, synced or not:
// the board's medium under load (/data, ext4 on the microSD), where a
// pwrite into the page cache waits for the journal of a file system other
// writers keep syncing, and the thread that makes it waits for CPU 0 behind
// the real-time threads and the logins there. The write reaches the file only
// once the pause is over.
//
// STALL_THREAD, STALL_US, STALL_FILE: once the file STALL_FILE exists, every
// usleep of the thread named STALL_THREAD takes STALL_US instead: a
// best-effort worker that CPU 0 under load does not run for that long (the
// exit's joins, run-netns-nvm-board.sh).
//
// UNLOCK_STALL_FILE, UNLOCK_STALL_US: once that file exists, the thread named
// STALL_THREAD is not run for UNLOCK_STALL_US right after its next
// pthread_mutex_unlock, once: in milan-ctrld's USB link worker that unlock is
// thread_end_mark's, so the worker has marked its end and is not run before
// its thread exits.
//
// FAILSYNC_FILE: once that file exists, every fsync and fdatasync fails with
// EIO, after its pause: a card that has stopped taking writes.
//
// END_STALL_THREAD, END_STALL_US, END_STALL_MARK: a thread named
// END_STALL_THREAD is not run for END_STALL_US once its start routine has
// returned, before its thread exits; the file END_STALL_MARK is made as the
// stall begins. In milan-ctrld's journal writer that is right after its final
// unlock, past writer_done (nvm_file_drain). Only with END_STALL_THREAD set is
// pthread_create wrapped: a preload after this one (tests/exitcheck.c) then
// sees the wrapper's argument, not the thread's.
//
// build: cc -shared -fPIC -o slowsync.so slowsync.c -ldl

#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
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

static void pause_for_write(void)
{
	const char *us = getenv("SLOWWRITE_US");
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

// the file named by the variable exists
static int armed(const char *var)
{
	const char *path = getenv(var);
	return path != NULL && access(path, F_OK) == 0;
}

static int sync_fails(void)
{
	if (armed("FAILSYNC_FILE")) {
		errno = EIO;
		return 1;
	}
	return 0;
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
		return sync_fails() ? -1 : real(fd);
	}
	int rc = real(fd);
	pause_for_sync();
	return sync_fails() ? -1 : rc;
}

int fdatasync(int fd)
{
	int (*real)(int) = (int (*)(int))dlsym(RTLD_NEXT, "fdatasync");
	if (before()) {
		pause_for_sync();
		return sync_fails() ? -1 : real(fd);
	}
	int rc = real(fd);
	pause_for_sync();
	return sync_fails() ? -1 : rc;
}

// this thread is STALL_THREAD
static int stall_thread(void)
{
	const char *who = getenv("STALL_THREAD");
	char name[16] = "";
	return who != NULL && prctl(PR_GET_NAME, name) == 0 && strcmp(name, who) == 0;
}

// every unlock of every thread comes here: without UNLOCK_STALL_FILE it costs a getenv
int pthread_mutex_unlock(pthread_mutex_t *m)
{
	static int (*_Atomic real)(pthread_mutex_t *);
	static __thread int stalled;
	if (real == NULL) {
		real = (int (*)(pthread_mutex_t *))dlsym(RTLD_NEXT, "pthread_mutex_unlock");
	}
	int rc = real(m);
	if (!stalled && getenv("UNLOCK_STALL_FILE") != NULL && stall_thread() && armed("UNLOCK_STALL_FILE")) {
		stalled = 1;
		const char *stall = getenv("UNLOCK_STALL_US");
		long n = stall != NULL ? strtol(stall, NULL, 10) : 0;
		struct timespec ts = {n / 1000000, (n % 1000000) * 1000};
		while (n > 0 && nanosleep(&ts, &ts) != 0 && errno == EINTR) {
		}
	}
	return rc;
}

int usleep(useconds_t us)
{
	int (*real)(useconds_t) = (int (*)(useconds_t))dlsym(RTLD_NEXT, "usleep");
	if (stall_thread() && armed("STALL_FILE")) {
		const char *stall = getenv("STALL_US");
		long n = stall != NULL ? strtol(stall, NULL, 10) : 0;
		if (n > 0) {
			struct timespec ts = {n / 1000000, (n % 1000000) * 1000};
			while (nanosleep(&ts, &ts) != 0 && errno == EINTR) {
			}
			return 0;
		}
	}
	return real(us);
}

ssize_t pwrite(int fd, const void *buf, size_t n, off_t at)
{
	ssize_t (*real)(int, const void *, size_t, off_t) =
		(ssize_t (*)(int, const void *, size_t, off_t))dlsym(RTLD_NEXT, "pwrite");
	pause_for_write();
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

struct end_stall {
	void *(*start)(void *);
	void *arg;
};

static void *end_stall_start(void *p)
{
	struct end_stall e = *(struct end_stall *)p;
	free(p);
	void *rc = e.start(e.arg);
	char name[16] = "";
	const char *who = getenv("END_STALL_THREAD");
	const char *stall = getenv("END_STALL_US");
	if (prctl(PR_GET_NAME, name) == 0 && strcmp(name, who) == 0 && stall != NULL) {
		const char *mark = getenv("END_STALL_MARK");
		int fd = mark != NULL ? open(mark, O_WRONLY | O_CREAT | O_CLOEXEC, 0600) : -1;
		if (fd >= 0) {
			close(fd);
		}
		long n = strtol(stall, NULL, 10);
		struct timespec ts = {n / 1000000, (n % 1000000) * 1000};
		while (n > 0 && nanosleep(&ts, &ts) != 0 && errno == EINTR) {
		}
	}
	return rc;
}

int pthread_create(pthread_t *t, const pthread_attr_t *attr, void *(*start)(void *), void *arg)
{
	int (*real)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *) =
		(int (*)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *))dlsym(RTLD_NEXT, "pthread_create");
	struct end_stall *e = getenv("END_STALL_THREAD") != NULL ? malloc(sizeof *e) : NULL;
	if (e == NULL) {
		return real(t, attr, start, arg);
	}
	*e = (struct end_stall){start, arg};
	int rc = real(t, attr, end_stall_start, e);
	if (rc != 0) {
		free(e);
	}
	return rc;
}
