// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cluster_names.c - see cluster_names.h.

#define _GNU_SOURCE
#include "cluster_names.h"

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

#include "thread_best_effort.h"

#define FILE_BYTES (CLUSTER_NAMES_MAX * (CLUSTER_NAME_BYTES + 1u))

static struct {
	pthread_t thread;
	pthread_mutex_t lock;
	pthread_cond_t cond;
	char path[4096], temp[4096 + 8];
	void (*log)(int, const char *, ...);
	uint8_t names[CLUSTER_NAMES_MAX][CLUSTER_NAME_BYTES];
	unsigned count;
	bool posted, writing, stop, started;
} cn = {.cond = PTHREAD_COND_INITIALIZER};

unsigned cluster_names_format(char *out, const uint8_t (*names)[CLUSTER_NAME_BYTES], unsigned count)
{
	unsigned at = 0;
	for (unsigned k = 0; k < count; ++k) {
		for (unsigned b = 0; b < CLUSTER_NAME_BYTES && names[k][b] != 0u; ++b) {
			uint8_t c = names[k][b];
			out[at++] = (char)(c < 0x20u || c == 0x7fu ? ' ' : c);
		}
		out[at++] = '\n';
	}
	return at;
}

static int write_file(const char *text, unsigned len)
{
	int fd = open(cn.temp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
	if (fd < 0) return -errno;
	int rc = 0;
	for (unsigned done = 0; done < len && rc == 0;) {
		ssize_t n = write(fd, text + done, len - done);
		if (n > 0) done += (unsigned)n;
		else if (n < 0 && errno != EINTR) rc = -errno;
	}
	if (rc == 0 && fsync(fd) != 0) rc = -errno;
	if (close(fd) != 0 && rc == 0) rc = -errno;
	if (rc == 0 && rename(cn.temp, cn.path) != 0) rc = -errno;
	return rc;
}

static void *writer(void *unused)
{
	(void)unused;
	thread_make_best_effort("cluster-names");
	static uint8_t names[CLUSTER_NAMES_MAX][CLUSTER_NAME_BYTES];
	static char text[FILE_BYTES];
	pthread_mutex_lock(&cn.lock);
	for (;;) {
		while (!cn.posted && !cn.stop) pthread_cond_wait(&cn.cond, &cn.lock);
		if (!cn.posted) break;
		unsigned count = cn.count;
		memcpy(names, cn.names, sizeof names);
		cn.posted = false;
		cn.writing = true;
		pthread_mutex_unlock(&cn.lock);
		int rc = write_file(text, cluster_names_format(text, (const uint8_t (*)[CLUSTER_NAME_BYTES])names, count));
		if (rc != 0 && cn.log) cn.log(LOG_WARNING, "cluster names %s: %s", cn.path, strerror(-rc));
		pthread_mutex_lock(&cn.lock);
		cn.writing = false;
		pthread_cond_broadcast(&cn.cond);
	}
	pthread_mutex_unlock(&cn.lock);
	return NULL;
}

int cluster_names_start(const char *path, void (*log)(int, const char *, ...))
{
	if (path == NULL) return 0;
	if ((size_t)snprintf(cn.path, sizeof cn.path, "%s", path) >= sizeof cn.path) return -ENAMETOOLONG;
	snprintf(cn.temp, sizeof cn.temp, "%s.new", path);
	cn.log = log;
	cn.posted = cn.writing = cn.stop = false;
	// the control thread posts under it: a writer holding it runs at that thread's priority
	pthread_mutexattr_t attr;
	pthread_mutexattr_init(&attr);
	pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
	int rc = pthread_mutex_init(&cn.lock, &attr);
	pthread_mutexattr_destroy(&attr);
	if (rc != 0) return -rc;
	rc = pthread_create(&cn.thread, NULL, writer, NULL);
	if (rc != 0) return -rc;
	cn.started = true;
	return 0;
}

void cluster_names_post(const uint8_t (*names)[CLUSTER_NAME_BYTES], unsigned count)
{
	if (!cn.started) return;
	if (count > CLUSTER_NAMES_MAX) count = CLUSTER_NAMES_MAX;
	pthread_mutex_lock(&cn.lock);
	memcpy(cn.names, names, (size_t)count * CLUSTER_NAME_BYTES);
	cn.count = count;
	cn.posted = true;
	pthread_cond_signal(&cn.cond);
	pthread_mutex_unlock(&cn.lock);
}

int cluster_names_close_within(unsigned ms)
{
	if (!cn.started) return 0;
	struct timespec until;
	clock_gettime(CLOCK_REALTIME, &until);
	until.tv_sec += ms / 1000u;
	until.tv_nsec += (long)(ms % 1000u) * 1000000L;
	if (until.tv_nsec >= 1000000000L) {
		until.tv_sec++;
		until.tv_nsec -= 1000000000L;
	}
	int rc = 0;
	pthread_mutex_lock(&cn.lock);
	cn.stop = true;
	pthread_cond_broadcast(&cn.cond);
	while ((cn.posted || cn.writing) && rc == 0) rc = pthread_cond_timedwait(&cn.cond, &cn.lock, &until);
	pthread_mutex_unlock(&cn.lock);
	if (rc != 0) {
		pthread_detach(cn.thread);   // the card holds it; the process ends regardless
		return -ETIMEDOUT;
	}
	pthread_join(cn.thread, NULL);
	pthread_mutex_destroy(&cn.lock);
	cn.started = false;
	return 0;
}
