// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loopback.c - see loopback.h.

#include "loopback.h"

#include <errno.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

// A tag: the channel's generation over the frame's number. 48 bits hold the
// frames of gPTP time for 180 years. The generation is the channel's count of
// cuts modulo GEN_NONE; the count itself, 32 bits, tells the talker's read
// floor one generation from another. The count is CUTTING only while a wrap
// voids the tags (loopback_cut), and no read takes it, so TAG_NONE, generation
// GEN_NONE, is no frame's tag.
#define FRAME_BITS 48
#define FRAME_MASK ((UINT64_C(1) << FRAME_BITS) - 1u)
#define GEN_NONE 0xFFFFu
#define TAG_NONE UINT64_MAX
#define CUTTING UINT32_MAX

static uint64_t tag_of(unsigned cuts, int64_t frame)
{
	return (uint64_t)(cuts % GEN_NONE) << FRAME_BITS | ((uint64_t)frame & FRAME_MASK);
}

void loopback_cut(struct loopback *l, unsigned k)
{
	struct loopback_channel *c = &l->ch[k];
	unsigned g = atomic_load_explicit(&c->generation, memory_order_relaxed) + 1u;
	g = g == CUTTING ? 0u : g;
	if (g % GEN_NONE == 0u) {
		// generation 0 again: a cell still tagged under the old 0 would answer
		// its frame. CUTTING first, which no read takes, then every tag void;
		// a reader that takes the new count after its store finds them so.
		// line_frames stores, once every 65535 cuts
		atomic_store(&c->generation, CUTTING);
		for (unsigned i = 0; i < l->line_frames; ++i) {
			atomic_store_explicit(&c->tag[i], TAG_NONE, memory_order_relaxed);
		}
	}
	atomic_store(&c->generation, g);
	c->last = INT64_MIN;
	atomic_fetch_add_explicit(&c->cuts, 1, memory_order_relaxed);
}

void loopback_write(struct loopback *l, unsigned k, int64_t f, const int32_t *samples, unsigned stride,
		    unsigned frames)
{
	struct loopback_channel *c = &l->ch[k];
	if (c->last != INT64_MIN && f <= c->last) {
		// the timeline went back: what the line holds is not this one's
		loopback_cut(l, k);
	}
	const unsigned generation = atomic_load_explicit(&c->generation, memory_order_relaxed);
	const int64_t read_next = atomic_load_explicit(&l->read_next, memory_order_relaxed);
	unsigned late = 0;
	for (unsigned j = 0; j < frames; ++j) {
		const int64_t g = f + (int64_t)j;
		const size_t at = (size_t)((uint64_t)g & (l->line_frames - 1u));
		// the tag away first: a reader that finds this frame's tag before and
		// after its load of the sample has this frame's sample
		atomic_store(&c->tag[at], TAG_NONE);
		atomic_store(&c->sample[at], samples[(size_t)j * stride]);
		atomic_store(&c->tag[at], tag_of(generation, g));
		late += read_next != INT64_MIN && g < read_next ? 1u : 0u;
	}
	c->last = f + (int64_t)frames - 1;
	atomic_fetch_add_explicit(&c->frames, frames, memory_order_relaxed);
	if (late != 0u) {
		atomic_fetch_add_explicit(&c->late, late, memory_order_relaxed);
	}
}

// Where tests/test_loopback.c runs the listener's thread inside the talker's
// read, to order the two exactly; nothing in milan-mediad
#ifndef LOOPBACK_TEST_POINT
#define LOOPBACK_TEST_POINT(l, k, at) ((void)0)
#endif

// The talker's slot of frames f .. f + frames - 1 carries the line's frames
// LOOPBACK_DELAY_FRAMES before them; a frame the line does not hold is silence,
// and so is one the talker has passed under the same generation (its timeline
// put back): it went out once
static void tap_read(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames)
{
	struct loopback *l = (struct loopback *)t;
	const int64_t from = f - LOOPBACK_DELAY_FRAMES;
	const int64_t end = from + (int64_t)frames;
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		struct loopback_channel *c = &l->ch[k];
		// the talker's maps and the listener's line on the same input selection.
		// Loaded before the generation: the listener stores its selection after
		// the cut, so the generation read next is that cut's or a later one, and
		// no frame of the source it replaced is read under the new selection
		const bool agreed = c->wanted == atomic_load(&c->applied);
		LOOPBACK_TEST_POINT(l, k, 0);
		const unsigned generation = atomic_load(&c->generation);
		const int64_t passed = c->floor_gen == generation ? c->read_floor : INT64_MIN;
		unsigned sent = 0;
		for (unsigned j = 0; j < frames; ++j) {
			const int64_t g = from + (int64_t)j;
			const size_t at = (size_t)((uint64_t)g & (l->line_frames - 1u));
			const uint64_t want = tag_of(generation, g);
			const uint64_t before = atomic_load(&c->tag[at]);
			const int32_t s = atomic_load(&c->sample[at]);
			const bool held = agreed && generation != CUTTING && g >= passed && before == want &&
					  atomic_load(&c->tag[at]) == want;
			buf[(size_t)j * LOOPBACK_CLUSTERS + k] = held ? s : 0;
			sent += held ? 1u : 0u;
		}
		LOOPBACK_TEST_POINT(l, k, 1);
		// The two loads above are not one: between them, or during the reads,
		// the listener may have cut and applied another selection (and back),
		// and written its frames under the generation taken. A selection changes
		// only after a cut, or while the line holds none of its frames, whose
		// first write then cuts. So frames read under a generation that is still
		// current, with the talker's selection still applied, are that
		// selection's; otherwise the slot is silence here
		if (sent != 0u && (atomic_load(&c->applied) != c->wanted || atomic_load(&c->generation) != generation)) {
			for (unsigned j = 0; j < frames; ++j) {
				buf[(size_t)j * LOOPBACK_CLUSTERS + k] = 0;
			}
			sent = 0;
		}
		if (c->floor_gen != generation || end > c->read_floor) {
			c->floor_gen = generation;
			c->read_floor = end;
		}
		if (sent != 0u) {
			atomic_fetch_add_explicit(&c->sent, sent, memory_order_relaxed);
		}
	}
	atomic_store_explicit(&l->read_next, from + (int64_t)frames, memory_order_relaxed);
}

// The talker's new snapshot of the maps: the selections they name
static void tap_follow(struct talker_tap *t, const struct milan_dp *dp)
{
	struct loopback *l = (struct loopback *)t;
	unsigned sel[LOOPBACK_CLUSTERS];
	loopback_select(dp, l->n_inputs, l->run, sel);
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		l->ch[k].wanted = sel[k];
	}
}

void loopback_select(const struct milan_dp *dp, unsigned n, const unsigned *channels,
		     unsigned sel[LOOPBACK_CLUSTERS])
{
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		sel[k] = LOOPBACK_NONE;
	}
	for (unsigned p = 0; p < dp->n_ports && p < MILAN_DP_MAX_PORTS && p < n; ++p) {
		const struct milan_dp_map *m = &dp->input_maps[p];
		// the port's last two clusters, past its run; none on a model whose
		// port has only its run
		if (m->clusters < channels[p] + LOOPBACK_CLUSTERS) {
			continue;
		}
		const unsigned first = m->clusters - LOOPBACK_CLUSTERS;
		for (unsigned r = 0; r < m->count && r < MILAN_DP_MAP_ROWS; ++r) {
			const struct milan_dp_mapping *x = &m->rows[r];
			if (x->stream >= n || x->channel >= LOOPBACK_STREAM_CHANNELS || x->cluster_channel != 0u ||
			    x->cluster < first || x->cluster >= first + LOOPBACK_CLUSTERS) {
				continue;
			}
			unsigned *s = &sel[x->cluster - first];
			*s = *s == LOOPBACK_NONE ? LOOPBACK_SEL(x->stream, x->channel) : *s;
		}
	}
}

void loopback_applied(struct loopback *l, const unsigned sel[LOOPBACK_CLUSTERS])
{
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		atomic_store(&l->ch[k].applied, sel[k]);
	}
}

void loopback_inputs(struct loopback *l, unsigned n, const unsigned *channels)
{
	l->n_inputs = n < MILAN_DP_MAX_PORTS ? n : MILAN_DP_MAX_PORTS;
	for (unsigned p = 0; p < l->n_inputs; ++p) {
		l->run[p] = channels[p];
	}
}

// The talker starts its slots again: until its first read, no write is late.
// The floors stay: a frame read before the restart is not read again
static void tap_restart(struct talker_tap *t)
{
	struct loopback *l = (struct loopback *)t;
	atomic_store_explicit(&l->read_next, INT64_MIN, memory_order_relaxed);
}

int loopback_init(struct loopback *l, unsigned ahead_frames)
{
	memset(l, 0, sizeof *l);
	// the frames between the talker's read and the listener's farthest write,
	// and room: a frame that comes round finds its cell's tag another frame's
	const uint64_t need = (uint64_t)LOOPBACK_DELAY_FRAMES + ahead_frames + 64u;
	l->line_frames = LOOPBACK_MIN_FRAMES;
	while (l->line_frames < need && l->line_frames < (1u << 20)) {
		l->line_frames <<= 1;
	}
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		struct loopback_channel *c = &l->ch[k];
		c->tag = malloc(sizeof c->tag[0] * l->line_frames);
		c->sample = calloc(l->line_frames, sizeof c->sample[0]);
		if (c->tag == NULL || c->sample == NULL) {
			loopback_close(l);
			return ENOMEM;
		}
		for (unsigned i = 0; i < l->line_frames; ++i) {
			atomic_init(&c->tag[i], TAG_NONE);
		}
		c->last = INT64_MIN;
		c->read_floor = INT64_MIN;
	}
	atomic_init(&l->read_next, INT64_MIN);
	l->tap = (struct talker_tap){
		.channels = LOOPBACK_CLUSTERS,
		.from_end = LOOPBACK_CLUSTERS,  // each port's last two, whatever taps come before
		.all_ports = true,
		.read = tap_read,
		.restart = tap_restart,
		.follow = tap_follow,
	};
	return 0;
}

void loopback_close(struct loopback *l)
{
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		free(l->ch[k].tag);
		free(l->ch[k].sample);
		l->ch[k].tag = NULL;
		l->ch[k].sample = NULL;
	}
}

void loopback_report(const struct loopback *l, struct loopback_counts *out)
{
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		out->frames[k] = atomic_load_explicit(&l->ch[k].frames, memory_order_relaxed);
		out->late[k] = atomic_load_explicit(&l->ch[k].late, memory_order_relaxed);
		out->cuts[k] = atomic_load_explicit(&l->ch[k].cuts, memory_order_relaxed);
		out->sent[k] = atomic_load_explicit(&l->ch[k].sent, memory_order_relaxed);
	}
}
