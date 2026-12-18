// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// audio_ring.c - see audio_ring.h.

#include "audio_ring.h"
#include "loop_prefetch.h"

#include <errno.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#define LINE 64

struct ring {
	struct audio_src src;            // first: the audio_src the talker holds
	struct audio_src *inner;
	int32_t *cells;
	unsigned size;                   // frames, a power of two
	unsigned ch;
	atomic_bool on;                  // the writer has the PCM (audio_ring_on)
	_Alignas(LINE) _Atomic uint64_t head;   // frames written, by the writer
	_Atomic uint64_t xruns;          // PCM overruns the writer saw
	_Alignas(LINE) _Atomic uint64_t tail;   // frames taken, by the reader
	uint64_t xruns_seen;             // the reader's
};

static unsigned room(const struct ring *r, uint64_t head)
{
	return r->size - (unsigned)(head - atomic_load_explicit(&r->tail, memory_order_acquire));
}

// `n` frames of the PCM into the cells from frame `head` on, the wrap in two reads; frames written
static long put(struct ring *r, uint64_t head, unsigned n)
{
	long done = 0;
	while (n > 0) {
		unsigned at = (unsigned)(head + (uint64_t)done) & (r->size - 1u);
		unsigned run = r->size - at < n ? r->size - at : n;
		long got = r->inner->read(r->inner, r->cells + (size_t)at * r->ch, run);
		if (got <= 0) {
			break;
		}
		done += got;
		n -= (unsigned)got;
		if ((unsigned)got < run) {
			break;
		}
	}
	return done;
}

static void fill(struct ring *r)
{
	long a = r->inner->avail(r->inner);
	if (a < 0) {
		atomic_store_explicit(&r->xruns, atomic_load_explicit(&r->xruns, memory_order_relaxed) + 1u,
				      memory_order_relaxed);
		return;
	}
	uint64_t head = atomic_load_explicit(&r->head, memory_order_relaxed);
	unsigned free_ = room(r, head);
	unsigned n = (unsigned long)a < free_ ? (unsigned)a : free_;
	long got = put(r, head, n);
	if (got > 0) {
		atomic_store_explicit(&r->head, head + (uint64_t)got, memory_order_release);
	}
}

void audio_ring_fill(struct audio_src *s)
{
	struct ring *r = (struct ring *)s;
	if (atomic_load_explicit(&r->on, memory_order_acquire)) {
		fill(r);
	}
}

void audio_ring_on(struct audio_src *s)
{
	struct ring *r = (struct ring *)s;
	if (atomic_load_explicit(&r->on, memory_order_relaxed)) {
		return;
	}
	// the reader is the writer until it lets go: what the PCM holds, so the first slots do not run dry
	fill(r);
	atomic_store_explicit(&r->on, true, memory_order_release);
}

void audio_ring_lines(const struct audio_src *s, unsigned frames, struct pf_set *set)
{
	const struct ring *r = (const struct ring *)s;
	if (!atomic_load_explicit(&r->on, memory_order_relaxed)) {
		return;
	}
	uint64_t tail = atomic_load_explicit(&r->tail, memory_order_relaxed);
	pf_add(set, &r->tail, sizeof r->tail, true);
	pf_add(set, &r->head, sizeof r->head, false);
	pf_ring(set, r->cells, sizeof(int32_t) * r->ch, r->size - 1u, (uint32_t)tail, frames, false);
}

static long ring_avail(struct audio_src *s)
{
	struct ring *r = (struct ring *)s;
	if (!atomic_load_explicit(&r->on, memory_order_relaxed)) {
		long a = r->inner->avail(r->inner);
		s->overruns = r->inner->overruns;
		return a;
	}
	uint64_t x = atomic_load_explicit(&r->xruns, memory_order_relaxed);
	if (x != r->xruns_seen) {
		r->xruns_seen = x;
		return -1;
	}
	return (long)(atomic_load_explicit(&r->head, memory_order_acquire) -
		      atomic_load_explicit(&r->tail, memory_order_relaxed));
}

static long ring_read(struct audio_src *s, int32_t *buf, unsigned frames)
{
	struct ring *r = (struct ring *)s;
	if (!atomic_load_explicit(&r->on, memory_order_relaxed)) {
		return r->inner->read(r->inner, buf, frames);
	}
	uint64_t tail = atomic_load_explicit(&r->tail, memory_order_relaxed);
	uint64_t have = atomic_load_explicit(&r->head, memory_order_acquire) - tail;
	unsigned n = have < frames ? (unsigned)have : frames;
	unsigned at = (unsigned)tail & (r->size - 1u);
	unsigned run = r->size - at < n ? r->size - at : n;
	memcpy(buf, r->cells + (size_t)at * r->ch, (size_t)run * r->ch * sizeof(int32_t));
	if (n > run) {
		memcpy(buf + (size_t)run * r->ch, r->cells, (size_t)(n - run) * r->ch * sizeof(int32_t));
	}
	atomic_store_explicit(&r->tail, tail + n, memory_order_release);
	return (long)n;
}

// the gadget's feedback: the ALSA source's is an atomic store and an eventfd write, never a wait (audio_alsa.c)
static int ring_set_pitch(struct audio_src *s, long pitch)
{
	struct ring *r = (struct ring *)s;
	return r->inner->set_pitch(r->inner, pitch);
}

static void ring_close(struct audio_src *s)
{
	struct ring *r = (struct ring *)s;
	r->inner->close(r->inner);
	free(r->cells);
	free(r);
}

struct audio_src *audio_ring_open(struct audio_src *inner, unsigned frames)
{
	if (inner == NULL || inner->channels == 0u) {
		errno = EINVAL;
		return NULL;
	}
	unsigned want = frames;
	if (inner->buffer_frames > want) {
		want = (unsigned)inner->buffer_frames;
	}
	unsigned size = 64u;
	while (size < want) {
		if (size > (1u << 20)) {
			errno = EINVAL;
			return NULL;
		}
		size <<= 1;
	}
	struct ring *r = aligned_alloc(LINE, (sizeof *r + LINE - 1u) / LINE * LINE);
	if (r == NULL) {
		return NULL;
	}
	memset(r, 0, sizeof *r);
	r->cells = calloc((size_t)size * inner->channels, sizeof(int32_t));
	if (r->cells == NULL) {
		free(r);
		return NULL;
	}
	r->inner = inner;
	r->size = size;
	r->ch = inner->channels;
	r->src = (struct audio_src){
		.avail = ring_avail,
		.read = ring_read,
		.set_pitch = ring_set_pitch,
		.close = ring_close,
		.channels = inner->channels,
		.pitch_min = inner->pitch_min,
		.pitch_max = inner->pitch_max,
		.buffer_frames = inner->buffer_frames,
	};
	return &r->src;
}
