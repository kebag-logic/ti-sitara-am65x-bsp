// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// datapath.c - the datapath block (see datapath.h) on shmblk.h.

#include "datapath.h"

#include <string.h>

#include <stddef.h>
#include <sys/mman.h>

#include "shmblk.h"

_Static_assert(offsetof(struct milan_dp, magic) == offsetof(struct shmblk_hdr, magic) &&
		       offsetof(struct milan_dp, seq) == offsetof(struct shmblk_hdr, seq) &&
		       offsetof(struct milan_dp, writer_pid) == offsetof(struct shmblk_hdr, writer_pid),
	       "the datapath block starts with the shmblk header");

struct milan_dp *milan_dp_create(const char *name)
{
	// the bind counts of the block taken over, read word by word (a writer
	// killed inside an update tears no aligned word), so a binding restored
	// at boot moves its sink's count past the one the media plane last zeroed for
	uint32_t binds[MILAN_DP_MAX_SINKS] = {0};
	const struct milan_dp *old = milan_dp_open(name);
	if (old != NULL) {
		for (unsigned k = 0; k < MILAN_DP_MAX_SINKS; ++k) {
			binds[k] = __atomic_load_n(&old->sinks[k].binds, __ATOMIC_RELAXED);
		}
		munmap((void *)(uintptr_t)old, sizeof *old);
	}
	struct milan_dp *dp = shmblk_create(name, sizeof(struct milan_dp), MILAN_DP_MAGIC, MILAN_DP_VERSION);
	if (dp != NULL) {
		milan_dp_begin(dp);
		for (unsigned k = 0; k < MILAN_DP_MAX_SINKS; ++k) {
			dp->sinks[k].binds = binds[k];
		}
		milan_dp_end(dp);
	}
	return dp;
}

const struct milan_dp *milan_dp_open(const char *name)
{
	return shmblk_open(name, sizeof(struct milan_dp), MILAN_DP_MAGIC, MILAN_DP_VERSION);
}

void milan_dp_begin(struct milan_dp *dp)
{
	shmblk_begin(dp);
}

void milan_dp_end(struct milan_dp *dp)
{
	shmblk_end(dp);
}

bool milan_dp_snapshot(const struct milan_dp *dp, struct milan_dp *out)
{
	return shmblk_snapshot(dp, out, sizeof *out);
}

uint32_t milan_dp_seq(const struct milan_dp *dp)
{
	return shmblk_seq(dp);
}

bool milan_dp_sink_view(const struct milan_dp *dp, unsigned k, bool self_loop, struct milan_dp_sink *out)
{
	memset(out, 0, sizeof *out);
	if (!self_loop) {
		if (k >= dp->n_sinks || k >= MILAN_DP_MAX_SINKS) {
			return false;
		}
		*out = dp->sinks[k];
		return true;
	}
	if (k >= dp->n_sources || k >= MILAN_DP_MAX_SOURCES) {
		return false;
	}
	const struct milan_dp_source *s = &dp->sources[k];
	if (s->dest_mac_valid) {
		out->stream_id = s->stream_id;
		out->dest_mac = s->dest_mac;
		out->vlan_id = s->vlan_id;
		out->listening = 1;
		out->bound = 1;
		out->started = 1;
	}
	out->binds = 1;
	return true;
}

bool milan_dp_sink_receives(const struct milan_dp_sink *k)
{
	return k->listening != 0u && k->started != 0u;
}
