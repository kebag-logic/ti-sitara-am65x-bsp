// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
//
// Fake writer of the media plane status block for test-trace-skip.sh: it
// creates the block, waits DELAY_MS, raises talker[TALKER].skipped, waits
// 3 seconds, then unlinks the block and exits.

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>

#include "media.h"
#include "shmblk.h"

bool media_diagnostics;

static void nap(long ms)
{
	struct timespec ts;

	ts.tv_sec = ms / 1000;
	ts.tv_nsec = (ms % 1000) * 1000000L;
	while (nanosleep(&ts, NULL) == -1 && errno == EINTR) {
	}
}

static void usage(const char *what)
{
	fprintf(stderr, "trace-skip-fake-media: %s\n", what);
	fprintf(stderr, "usage: trace-skip-fake-media NAME TALKER DELAY_MS SKIPPED\n");
}

int main(int argc, char **argv)
{
	char *end;
	const char *name;
	long delay_ms;
	long talker;
	unsigned long long skipped;
	struct milan_media *m;

	if (argc != 5) {
		usage("four arguments are needed");
		return 1;
	}
	name = argv[1];
	talker = strtol(argv[2], &end, 10);
	if (*end != '\0' || talker < 0 || talker >= (long)MILAN_MEDIA_MAX_AAF) {
		usage("TALKER must be a number from 0 to 3");
		return 1;
	}
	delay_ms = strtol(argv[3], &end, 10);
	if (*end != '\0' || delay_ms < 0) {
		usage("DELAY_MS must be a number >= 0");
		return 1;
	}
	skipped = strtoull(argv[4], &end, 10);
	if (*end != '\0') {
		usage("SKIPPED must be a number");
		return 1;
	}

	m = shmblk_create(name, sizeof(struct milan_media),
			  MILAN_MEDIA_MAGIC, MILAN_MEDIA_VERSION);
	if (m == NULL) {
		fprintf(stderr, "trace-skip-fake-media: %s: block create failed\n",
			name);
		return 1;
	}

	shmblk_begin(m);
	m->n_talkers = 4;
	shmblk_end(m);

	nap(delay_ms);

	shmblk_begin(m);
	m->talker[talker].skipped = skipped;
	m->talker[talker].late_last_ns = 123456789;
	shmblk_end(m);

	nap(3000);

	if (shm_unlink(name) != 0) {
		fprintf(stderr, "trace-skip-fake-media: %s: unlink failed: %s\n",
			name, strerror(errno));
		return 1;
	}
	return 0;
}