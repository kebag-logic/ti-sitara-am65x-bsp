// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// gptp_shm.c - see gptp_shm.h.

#define _GNU_SOURCE
#include "gptp_shm.h"

#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define READ_RETRIES 8

int gptp_shm_open(struct gptp_shm *g, const char *name)
{
	memset(g, 0, sizeof *g);

	// shm_open names start with one '/'; take the name with or without it
	if (name[0] == '/') {
		name++;
	}

	if (strlen(name) >= sizeof g->name) {
		return -EINVAL;
	}

	strcpy(g->name, name);
	return 0;
}

void gptp_shm_close(struct gptp_shm *g)
{
	if (g->block != NULL) {
		munmap((void *)g->block, g->len);
	}

	g->block = NULL;
	g->len = 0;
	g->status_bytes = 0;
}

// The status's bytes in a layout this reader takes, 0 for another.
static size_t status_bytes(uint32_t layout)
{
	if (layout == GPTP_SHM_LAYOUT) {
		return sizeof(struct gptp_status);
	}
	if (layout == 2u) {
		return GPTP_SHM_LAYOUT_2_BYTES;
	}
	return layout == 1u ? GPTP_SHM_LAYOUT_1_BYTES : 0u;
}

// Map the block if it exists and is a layout we know: the whole file, which
// holds the header and the status of the block's own layout.
static bool map_block(struct gptp_shm *g)
{
	char path[80];
	snprintf(path, sizeof path, "/%s", g->name);

	int fd = shm_open(path, O_RDONLY | O_CLOEXEC, 0);
	if (fd < 0) {
		return false;
	}

	struct stat st;
	size_t header = offsetof(struct gptp_shm_block, status);
	if (fstat(fd, &st) != 0 || (size_t)st.st_size < header + GPTP_SHM_LAYOUT_1_BYTES) {
		close(fd);
		return false;
	}

	size_t len = (size_t)st.st_size;
	void *p = mmap(NULL, len, PROT_READ, MAP_SHARED, fd, 0);
	close(fd);

	if (p == MAP_FAILED) {
		return false;
	}

	const struct gptp_shm_block *b = p;
	size_t bytes = status_bytes(b->layout);

	bool known = memcmp(b->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC) == 0 && bytes != 0u &&
		     b->size == bytes && len >= header + bytes;

	if (!known) {
		munmap(p, len);
		return false;
	}

	g->block = b;
	g->len = len;
	g->status_bytes = bytes;
	return true;
}

// A count past the entries the block's layout holds (none in layout 1, 17 in
// layout 2, 63 in layout 3) is a malformed block's: no path, never a cut one.
static void drop_overlong_path(struct gptp_status *s, size_t bytes)
{
	size_t at = offsetof(struct gptp_status, path_trace);
	size_t held = bytes > at ? (bytes - at) / sizeof s->path_trace[0] : 0u;
	if (s->path_trace_n > held) {
		s->path_trace_n = 0;
	}
}

bool gptp_shm_read(struct gptp_shm *g, struct gptp_status *out)
{
	if (g->block == NULL && !map_block(g)) {
		return false;
	}

	const _Atomic uint32_t *seq = (const _Atomic uint32_t *)&g->block->seq;

	for (int i = 0; i < READ_RETRIES; ++i) {
		uint32_t before = atomic_load_explicit(seq, memory_order_acquire);
		if (before & 1u) {
			continue;
		}

		memset(out, 0, sizeof *out);
		memcpy(out, (const void *)&g->block->status, g->status_bytes);
		atomic_thread_fence(memory_order_acquire);

		uint32_t after = atomic_load_explicit(seq, memory_order_relaxed);
		if (after == before) {
			drop_overlong_path(out, g->status_bytes);
			return true;
		}
	}

	return false;
}
