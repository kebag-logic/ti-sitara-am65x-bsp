// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
//
// trace-skip-trigger: freeze the kernel's trace buffer when a talker skips.
//
// Developer tool for the trace kernel (docs/developer/trace-kernel.md); run by
// trace-skip.sh. It reads the media plane's status block (/dev/shm/milan-media,
// milan-linux/src/media.h) every PERIOD_US and waits for the skipped count of
// any AAF talker to rise (talker.c: a slot whose wake came too late to be
// played), or with -c late its count of late PDUs (sent more than the late
// bound after their slot). It then writes a marker to TRACEFS/trace_marker, stops recording
// (TRACEFS/tracing_on = 0) so the buffer keeps the seconds before the skip,
// prints one SKIP line and exits 0. A timeout exits 2; an error exits 1.
//
// It is built against the media.h of the image it runs on: the block's magic
// and version are checked on every read.
//
// usage: trace-skip-trigger [-t TRACEFS] [-m MEDIA_NAME] [-p PERIOD_US] [-w TIMEOUT_S] [-c skipped|late]

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "media.h"
#include "shmblk.h"

// media.h declares it for milan-mediad's workers; this reader never sets it.
bool media_diagnostics;

static uint64_t mono_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}

static int open_trace_file(const char *dir, const char *name)
{
	char path[512];
	snprintf(path, sizeof path, "%s/%s", dir, name);
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd < 0) {
		fprintf(stderr, "trace-skip-trigger: %s: %s\n", path, strerror(errno));
	}
	return fd;
}

static int usage(void)
{
	fprintf(stderr, "usage: trace-skip-trigger [-t TRACEFS] [-m MEDIA_NAME] [-p PERIOD_US] [-w TIMEOUT_S] "
		"[-c skipped|late]\n");
	return 1;
}

int main(int argc, char **argv)
{
	const char *tracefs = "/sys/kernel/tracing";
	const char *media = MILAN_MEDIA_NAME;
	long period_us = 10000;
	long timeout_s = 0;            // 0: wait for ever
	bool late = false;             // watch the late PDUs instead of the skipped slots
	int opt;
	while ((opt = getopt(argc, argv, "t:m:p:w:c:")) != -1) {
		switch (opt) {
		case 't': tracefs = optarg; break;
		case 'm': media = optarg; break;
		case 'p': period_us = strtol(optarg, NULL, 10); break;
		case 'w': timeout_s = strtol(optarg, NULL, 10); break;
		case 'c':
			if (strcmp(optarg, "late") != 0 && strcmp(optarg, "skipped") != 0) {
				return usage();
			}
			late = strcmp(optarg, "late") == 0;
			break;
		default: return usage();
		}
	}
	if (optind != argc || period_us < 1000 || period_us > 1000000 || timeout_s < 0) {
		return usage();
	}
	int marker = open_trace_file(tracefs, "trace_marker");
	int on = open_trace_file(tracefs, "tracing_on");
	if (marker < 0 || on < 0) {
		return 1;
	}

	const char *counter = late ? "late" : "skipped";
	static struct milan_media m;
	uint64_t base[MILAN_MEDIA_MAX_AAF] = {0};
	uint32_t writer = 0;
	bool have_base = false;
	const uint64_t start = mono_ns();
	struct timespec next;
	clock_gettime(CLOCK_MONOTONIC, &next);
	for (;;) {
		if (shmblk_read(media, &m, sizeof m, MILAN_MEDIA_MAGIC, MILAN_MEDIA_VERSION)) {
			unsigned n = m.n_talkers < MILAN_MEDIA_MAX_AAF ? m.n_talkers : MILAN_MEDIA_MAX_AAF;
			// a new writer (milan-mediad restarted) starts its counts again
			if (!have_base || m.writer_pid != writer) {
				for (unsigned i = 0; i < MILAN_MEDIA_MAX_AAF; ++i) {
					base[i] = i < n ? (late ? m.talker[i].late : m.talker[i].skipped) : 0;
				}
				writer = m.writer_pid;
				have_base = true;
				printf("ARMED mono_ns=%" PRIu64 " writer_pid=%u talkers=%u counter=%s\n", mono_ns(), writer, n,
				       counter);
				fflush(stdout);
			}
			for (unsigned i = 0; i < n; ++i) {
				const struct milan_media_talker *t = &m.talker[i];
				uint64_t count = late ? t->late : t->skipped;
				if (count <= base[i]) {
					continue;
				}
				uint64_t now = mono_ns();
				char line[256];
				int len = snprintf(line, sizeof line,
						   "trace-skip-trigger: talker=%u %s=%" PRIu64 "->%" PRIu64
						   " detect_mono_ns=%" PRIu64 " late_last_ns=%" PRIu64 "\n",
						   i, counter, base[i], count, now, t->late_last_ns);
				// the marker first: once tracing_on is 0 nothing more is recorded
				if (write(marker, line, (size_t)len) != len || write(on, "0", 1) != 1) {
					fprintf(stderr, "trace-skip-trigger: freeze: %s\n", strerror(errno));
					return 1;
				}
				printf("SKIP mono_ns=%" PRIu64 " talker=%u %s=%" PRIu64 "->%" PRIu64 " late_last_ns=%" PRIu64
				       " late_worst_ns=%d late_worst_wake_ns=%d frames_tx=%" PRIu64 "\n",
				       now, i, counter, base[i], count, t->late_last_ns, t->late_worst_ns,
				       t->late_worst_wake_ns, t->frames_tx);
				return 0;
			}
		}
		if (timeout_s > 0 && mono_ns() - start >= (uint64_t)timeout_s * 1000000000u) {
			printf("TIMEOUT mono_ns=%" PRIu64 " armed=%d\n", mono_ns(), have_base);
			return 2;
		}
		next.tv_nsec += period_us * 1000;
		while (next.tv_nsec >= 1000000000) {
			next.tv_nsec -= 1000000000;
			next.tv_sec++;
		}
		while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) == EINTR) {
		}
	}
}
