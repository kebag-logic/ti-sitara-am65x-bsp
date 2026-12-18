// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loop_prefetch.h - milan-mediad -Z: what a loop's next pass will touch, brought into the L1 data cache while the
// loop spins for that pass's time (AVB_LOOP_PREFETCH, default 1; 0 for none, an A/B).
//
// Once a slot, when the spin has AVB_LOOP_PREFETCH_MIN_US (default 20) or more left, the loop gathers its next
// pass's lines into a pf_set and issues one prefetch a line (pf_touch: PRFM PLDL1KEEP for a line it will read,
// PSTL1KEEP for one it will write), then spins on. Nothing is read or written by it, so it changes no data; a line
// it brings in can only be evicted again or taken by its writer before the pass. Which lines, the talker
// (talker.c): its next PDUs' frame buffers, the USB ring's next read window (audio_ring_lines) and the buffer it
// copies into, the streams' state, the XSK TX ring's producer and descriptors, the completion ring and the umem
// chunks the next send will copy into (xsk_tx_lines). The listener (listener.c): the XSK RX ring's consumer and
// descriptors and the fill ring's (xsk_rx_lines), the playout rings' next write windows (playout_lines), the
// inputs' state, the CRF input's (crf_rx_lines).
//
// The DMA rule: the network's buffers are mapped non-coherent, a line the CPU holds is not one the device writes.
// So nothing here touches a buffer the device may still write: of the RX umem, only the frames the RX ring's
// producer already handed over (between its consumer and producer, read after the producer with acquire, as the
// receive does); of the TX umem, only chunks the completion ring gave back or that are free, which the device no
// longer reads. Rings and descriptors are the kernel's and ours, in cached memory the CPU writes. The on-chip SRAM
// is not used.
//
// The cost of each prefetch, its ticks and cycles, and the lines it issued, go to the pass's record, and the passes
// with and without one (the wait too short) to the 10 s counts (loop_prof.h).

#ifndef MILAN_LOOP_PREFETCH_H
#define MILAN_LOOP_PREFETCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PF_LINE 64u             // the Cortex-A53's cache line
#define PF_SPANS 64u            // spans a set holds
#define PF_MAX_LINES 256u       // 16 KiB, half the A53's L1 data cache: no more a pass
#define PF_MIN_US 20u           // AVB_LOOP_PREFETCH_MIN_US's default

struct pf_span {
	uintptr_t at;           // its first line's address, line aligned
	uint32_t lines;
	bool write;
};

struct pf_set {
	unsigned n;             // spans
	unsigned lines;         // over them all
	unsigned cut;           // lines left out: no span left, or over PF_MAX_LINES
	struct pf_span s[PF_SPANS];
};

static inline void pf_reset(struct pf_set *s)
{
	s->n = s->lines = s->cut = 0;
}

// The lines of [p, p + len) into the set, as many as PF_MAX_LINES leaves room for; false when some were left out.
// NULL or a length of 0 adds nothing.
static inline bool pf_add(struct pf_set *s, const void *p, size_t len, bool write)
{
	if (p == NULL || len == 0u) {
		return true;
	}
	uintptr_t first = (uintptr_t)p & ~(uintptr_t)(PF_LINE - 1u);
	uintptr_t last = ((uintptr_t)p + len - 1u) & ~(uintptr_t)(PF_LINE - 1u);
	size_t lines = (size_t)((last - first) / PF_LINE) + 1u;
	size_t room = PF_MAX_LINES - s->lines;
	if (s->n == PF_SPANS || room == 0u) {
		s->cut += (unsigned)(lines < UINT32_MAX ? lines : UINT32_MAX);
		return false;
	}
	size_t take = lines < room ? lines : room;
	s->s[s->n++] = (struct pf_span){first, (uint32_t)take, write};
	s->lines += (unsigned)take;
	s->cut += (unsigned)(lines - take);
	return take == lines;
}

// Entries [from, from + n) of a ring of entries of esz bytes at base, indexed by a free-running counter with `mask`
// (its size less one, a power of two): one span, or two at the wrap. n over the ring's size is cut to it.
static inline void pf_ring(struct pf_set *s, const void *base, size_t esz, uint32_t mask, uint32_t from, uint32_t n,
			   bool write)
{
	if (base == NULL || n == 0u) {
		return;
	}
	uint64_t size = (uint64_t)mask + 1u;
	if (n > size) {
		n = (uint32_t)size;
	}
	uint32_t at = from & mask;
	uint32_t run = size - at < n ? (uint32_t)(size - at) : n;
	const uint8_t *b = base;
	pf_add(s, b + (size_t)at * esz, (size_t)run * esz, write);
	if (n > run) {
		pf_add(s, b, (size_t)(n - run) * esz, write);
	}
}

// One prefetch for each line of the set, into L1, to keep (PLDL1KEEP / PSTL1KEEP on arm64).
static inline void pf_touch(const struct pf_set *s)
{
	for (unsigned i = 0; i < s->n; ++i) {
		const struct pf_span *sp = &s->s[i];
		const char *a = (const char *)sp->at;
		if (sp->write) {
			for (uint32_t k = 0; k < sp->lines; ++k) {
				__builtin_prefetch(a + (size_t)k * PF_LINE, 1, 3);
			}
		} else {
			for (uint32_t k = 0; k < sp->lines; ++k) {
				__builtin_prefetch(a + (size_t)k * PF_LINE, 0, 3);
			}
		}
	}
}

#endif // MILAN_LOOP_PREFETCH_H
