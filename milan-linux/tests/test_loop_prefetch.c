// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loop_prefetch.c - milan-mediad -Z's prefetch in the loops' spin (loop_prefetch.h): which lines for which
// pass, on rings and buffers made here.
//   - pf_add, pf_ring: a span's lines (unaligned, across lines, at a ring's wrap), PF_MAX_LINES and PF_SPANS kept,
//     what is left out counted;
//   - xsk_tx_lines: the TX ring's next descriptors, and the umem chunks the next xsk_tx_send() then really copies
//     into (the completions it reaps, the last first, then the free stack), checked against that send;
//   - xsk_rx_lines: the RX ring's next descriptors and the fill ring's, and only the frames its producer handed
//     over: none past it (the DMA rule);
//   - audio_ring_lines: nothing before audio_ring_on(), then the next read's window from the tail, at the wrap;
//   - playout_lines: the rows of the next frames, at the wrap, nothing while the writer is not placed.
// It includes xsk.c to reach its struct xsk, as test_xsk does.

#include "../src/xsk.c"

#include <stdio.h>

#include "../src/audio_ring.h"
#include "../src/loop_prefetch.h"
#include "../src/playout.h"

static int failures;

#define CHECK(cond, ...) \
	do { \
		if (!(cond)) { \
			failures++; \
			printf("%s:%d: ", __FILE__, __LINE__); \
			printf(__VA_ARGS__); \
			printf("\n"); \
		} \
	} while (0)

// the set holds exactly the span of [p, p + len)'s lines, for `write`
static bool has(const struct pf_set *s, const void *p, size_t len, bool write)
{
	uintptr_t first = (uintptr_t)p & ~(uintptr_t)(PF_LINE - 1u);
	uint32_t lines = (uint32_t)((((uintptr_t)p + len - 1u) & ~(uintptr_t)(PF_LINE - 1u)) - first) / PF_LINE + 1u;
	for (unsigned i = 0; i < s->n; ++i) {
		if (s->s[i].at == first && s->s[i].lines == lines && s->s[i].write == write) {
			return true;
		}
	}
	return false;
}

// no span of the set reaches into [p, p + len)
static bool clear_of(const struct pf_set *s, const void *p, size_t len)
{
	for (unsigned i = 0; i < s->n; ++i) {
		uintptr_t a = s->s[i].at, b = a + (uintptr_t)s->s[i].lines * PF_LINE;
		if (a < (uintptr_t)p + len && (uintptr_t)p < b) {
			return false;
		}
	}
	return true;
}

static void spans(void)
{
	static _Alignas(64) uint8_t buf[64 * 400];
	static struct pf_set s;
	pf_reset(&s);
	CHECK(pf_add(&s, NULL, 10, false) && pf_add(&s, buf, 0, false) && s.n == 0, "nothing for NULL or 0");
	CHECK(pf_add(&s, buf + 60, 10, false) && s.n == 1 && s.lines == 2 && s.s[0].at == (uintptr_t)buf, "10 bytes "
	      "across a line: 2 lines from the first");
	CHECK(pf_add(&s, buf + 128, 64, true) && s.lines == 3 && s.s[1].write, "one line, aligned, to write");
	// to PF_MAX_LINES: what is over is left out and counted
	CHECK(!pf_add(&s, buf + 256, 64 * 300, false) && s.lines == PF_MAX_LINES && s.cut == 300 - (PF_MAX_LINES - 3),
	      "cut at %u: %u lines, %u left out", PF_MAX_LINES, s.lines, s.cut);
	unsigned cut = s.cut, n = s.n;
	CHECK(!pf_add(&s, buf, 1, false) && s.n == n && s.cut == cut + 1, "full: left out");
	pf_touch(&s);   // the host's prefetches: nothing to see but no fault
	// PF_SPANS
	pf_reset(&s);
	for (unsigned i = 0; i < PF_SPANS; ++i) {
		pf_add(&s, buf + 64 * i, 1, false);
	}
	CHECK(s.n == PF_SPANS && !pf_add(&s, buf, 1, false) && s.cut == 1, "%u spans at most", PF_SPANS);
	// a ring of 8 entries of 16 bytes: entries 6..9 are 6, 7, then 0, 1
	pf_reset(&s);
	pf_ring(&s, buf, 16, 7, 6, 4, true);
	CHECK(s.n == 2 && has(&s, buf + 96, 32, true) && has(&s, buf, 32, true), "the wrap: two spans");
	pf_reset(&s);
	pf_ring(&s, buf, 16, 7, 0x7fffffffu, 100, false);
	CHECK(s.n == 2 && has(&s, buf + 112, 16, false) && has(&s, buf, 112, false),
	      "more than the ring: the ring once, entry 7 then 0..6 (%u spans %u lines)", s.n, s.lines);
	pf_reset(&s);
	pf_ring(&s, buf, 16, 7, 1, 0, false);
	pf_ring(&s, NULL, 16, 7, 1, 3, false);
	CHECK(s.n == 0, "none");
}

// rings as the kernel maps them: producer and consumer on their own lines, then the descriptors
struct fake_ring {
	_Alignas(64) uint32_t producer;
	_Alignas(64) uint32_t consumer;
	_Alignas(64) uint32_t flags;
	_Alignas(64) uint64_t descs[16];        // 8 xdp_desc, or 16 addresses
};

static void ring_of(struct ring *r, struct fake_ring *f, uint32_t size)
{
	memset(f, 0, sizeof *f);
	r->producer = &f->producer;
	r->consumer = &f->consumer;
	r->flags = &f->flags;
	r->descs = f->descs;
	r->size = size;
	r->mask = size - 1u;
}

static void tx(void)
{
	static _Alignas(4096) uint8_t umem[16 * XSK_CHUNK];
	static struct fake_ring txr, comp;
	static uint64_t free_chunks[16];
	struct xsk x;
	memset(&x, 0, sizeof x);
	x.fd = -1;
	x.umem = umem;
	x.umem_len = sizeof umem;
	x.chunks = 16;
	x.chunk = XSK_CHUNK;
	x.free_chunks = free_chunks;
	ring_of(&x.ring, &txr, 8);
	ring_of(&x.comp, &comp, 8);
	// three free; two completions to reap (their addresses with an offset in the chunk, as a driver may give)
	free_chunks[0] = 0 * XSK_CHUNK;
	free_chunks[1] = 1 * XSK_CHUNK;
	free_chunks[2] = 2 * XSK_CHUNK;
	x.n_free = 3;
	comp.consumer = 3;
	comp.producer = 5;
	comp.descs[3] = 4 * XSK_CHUNK + 5;
	comp.descs[4] = 5 * XSK_CHUNK;
	txr.producer = txr.consumer = 6;
	const size_t lens[4] = {100, 200, 300, 400};
	static struct pf_set s;
	pf_reset(&s);
	xsk_tx_lines(&x, lens, 4, &s);
	CHECK(has(&s, &txr.producer, 4, true) && has(&s, &txr.consumer, 4, false), "the TX ring's indexes");
	const uint8_t *d = (const uint8_t *)txr.descs;
	CHECK(has(&s, d + 6 * 16, 32, true) && has(&s, d, 32, true), "descriptors 6, 7, 0, 1");
	CHECK(has(&s, &comp.producer, 4, false) && has(&s, &comp.consumer, 4, true) &&
	      has(&s, &comp.descs[3], 16, false), "the completions to reap");
	CHECK(has(&s, &free_chunks[1], 16, false), "the free stack's top two");
	// the send itself: the chunks it copied into are the ones prefetched, each for its frame's length
	static uint8_t f[4][400];
	const uint8_t *fr[4] = {f[0], f[1], f[2], f[3]};
	unsigned sent = xsk_tx_send(&x, fr, lens, 4);
	CHECK(sent == 4 && txr.producer == 10, "sent %u", sent);
	const struct xdp_desc *dd = (const struct xdp_desc *)txr.descs;
	for (unsigned j = 0; j < 4; ++j) {
		const struct xdp_desc *e = &dd[(6 + j) & 7u];
		CHECK(e->len == lens[j] && has(&s, umem + e->addr, lens[j], true), "frame %u: chunk %llu, prefetched", j,
		      (unsigned long long)(e->addr / XSK_CHUNK));
	}
	// in order: the last completion first (chunk 5), then 4, then the free stack's 2 and 1
	CHECK(dd[6].addr == 5 * XSK_CHUNK && dd[7].addr == 4 * XSK_CHUNK && dd[0].addr == 2 * XSK_CHUNK &&
	      dd[1].addr == 1 * XSK_CHUNK, "the send's order");
	CHECK(clear_of(&s, umem + 0 * XSK_CHUNK, XSK_CHUNK) && clear_of(&s, umem + 3 * XSK_CHUNK, XSK_CHUNK),
	      "no chunk it does not take: not 0, and not 3, in flight");
	pf_reset(&s);
	xsk_tx_lines(&x, lens, 0, &s);
	xsk_tx_lines(NULL, lens, 4, &s);
	CHECK(s.n == 0, "none");
}

static void rx(void)
{
	static _Alignas(4096) uint8_t umem[4 * 4096];
	static struct fake_ring rxr, fill;
	struct xsk x;
	memset(&x, 0, sizeof x);
	x.rx = true;
	x.fd = -1;
	x.umem = umem;
	x.umem_len = sizeof umem;
	x.chunks = 4;
	x.chunk = 4096;
	ring_of(&x.ring, &rxr, 8);
	ring_of(&x.fill, &fill, 16);
	// two frames handed over (6 and 7); the next descriptor (0) already holds an address, not yet handed over
	struct xdp_desc *d = (struct xdp_desc *)rxr.descs;
	rxr.consumer = 6;
	rxr.producer = 8;
	d[6] = (struct xdp_desc){.addr = 0x100, .len = 90};
	d[7] = (struct xdp_desc){.addr = 0x1100, .len = 1000};
	d[0] = (struct xdp_desc){.addr = 0x2100, .len = 1000};
	fill.producer = 3;
	static struct pf_set s;
	pf_reset(&s);
	xsk_rx_lines(&x, 5, 128, &s);
	CHECK(has(&s, &rxr.consumer, 4, true) && has(&s, &rxr.producer, 4, false), "the RX ring's indexes");
	CHECK(has(&s, &d[6], 32, false) && has(&s, &d[0], 48, false), "descriptors 6, 7, 0, 1, 2");
	CHECK(has(&s, &fill.producer, 4, true) && has(&s, &fill.descs[3], 40, true), "the fill ring's 3..7");
	CHECK(has(&s, umem + 0x100, 90, false) && has(&s, umem + 0x1100, 128, false), "the frames handed over: their "
	      "first 128 bytes, or all of a shorter one");
	CHECK(clear_of(&s, umem + 0x2000, 0x2000), "none past the producer: the device's");
	pf_reset(&s);
	rxr.consumer = rxr.producer = 8;
	xsk_rx_lines(&x, 5, 128, &s);
	CHECK(clear_of(&s, umem, sizeof umem), "an empty ring: no frame");
}

// the gadget's capture, as the ring sees it: frames always there, the cells it reads into noted
static int32_t *first_cells;
static long fake_avail(struct audio_src *s)
{
	(void)s;
	return 62;
}
static long fake_read(struct audio_src *s, int32_t *buf, unsigned frames)
{
	if (first_cells == NULL) {
		first_cells = buf;
	}
	memset(buf, 0, sizeof(int32_t) * frames * s->channels);
	return frames;
}
static int fake_pitch(struct audio_src *s, long pitch)
{
	(void)s;
	(void)pitch;
	return 0;
}
static void fake_close(struct audio_src *s)
{
	(void)s;
}

static void usb_ring(void)
{
	static struct audio_src inner = {fake_avail, fake_read, fake_pitch, fake_close, 2, 0, 0, 0, 0};
	struct audio_src *r = audio_ring_open(&inner, 60);  // 64 frames of 2 channels, 8 bytes each
	CHECK(r != NULL, "open");
	if (r == NULL) {
		return;
	}
	static struct pf_set s;
	pf_reset(&s);
	audio_ring_lines(r, 6, &s);
	CHECK(s.n == 0, "before audio_ring_on: the PCM's, nothing");
	audio_ring_on(r);       // fills from frame 0: the cells' start noted
	static int32_t buf[64 * 2];
	CHECK(r->read(r, buf, 60) == 60, "read to frame 60");
	pf_reset(&s);
	audio_ring_lines(r, 6, &s);
	CHECK(first_cells != NULL && has(&s, first_cells + 60 * 2, 4 * 8, false) && has(&s, first_cells, 2 * 8, false),
	      "frames 60..63, then 0..1");
	CHECK(s.n == 4, "and the tail's and the head's lines (%u spans)", s.n);
	r->close(r);
}

static void playout_rows(void)
{
	static struct playout p;
	static int32_t ring[64 * 8];
	memset(&p, 0, sizeof p);
	p.cfg.channels = 8;
	p.ring = ring;
	p.ring_frames = 64;
	static struct pf_set s;
	pf_reset(&s);
	playout_lines(&p, 62, 6, &s);
	CHECK(s.n == 0, "the writer not placed: nothing");
	atomic_store(&p.running, true);
	playout_lines(&p, 62, 6, &s);
	CHECK(s.n == 3 && has(&s, &p.next, sizeof p.next, false) && has(&s, ring + 62 * 8, 2 * 32, true) &&
	      has(&s, ring, 4 * 32, true), "rows 62, 63, then 0..3, to write");
	pf_reset(&s);
	playout_lines(&p, -2, 6, &s);
	CHECK(has(&s, ring + 62 * 8, 2 * 32, true), "frame -2 is row 62");
}

int main(void)
{
	spans();
	tx();
	rx();
	usb_ring();
	playout_rows();
	if (failures != 0) {
		printf("test_loop_prefetch: %d FAILED\n", failures);
		return 1;
	}
	printf("test_loop_prefetch: OK\n");
	return 0;
}
