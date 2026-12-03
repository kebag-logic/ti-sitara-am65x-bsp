// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// media.c - the media plane's status block (see media.h) on shmblk.h.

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
