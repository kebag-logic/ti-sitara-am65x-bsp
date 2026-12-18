// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// xsk.c - see xsk.h.

#define _GNU_SOURCE
#include "xsk.h"
#include "loop_prefetch.h"

#include <errno.h>
#include <linux/bpf.h>
#include <linux/if_xdp.h>
#include <net/if.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

#ifndef AF_XDP
#define AF_XDP 44
#endif
#ifndef SOL_XDP
#define SOL_XDP 283
#endif
// asm-generic/socket.h; older C libraries lack the last three
#ifndef SO_INCOMING_NAPI_ID
#define SO_INCOMING_NAPI_ID 56
#endif
#ifndef SO_PREFER_BUSY_POLL
#define SO_PREFER_BUSY_POLL 69
#endif
#ifndef SO_BUSY_POLL_BUDGET
#define SO_BUSY_POLL_BUDGET 70
#endif
#define BUSY_BUDGET 64                  // one pass of the NAPI, its own NAPI_POLL_WEIGHT

#define HUGE_BYTES (2u << 20)
#define TX_CHUNKS 1024u                 // 2 MiB: 25 ms of 5 streams' PDUs at 8000/s
#define TX_RING 512u
#define RX_CHUNKS 1024u                 // 4 MiB of 4 KiB chunks: 25 ms of 40 000 PDUs/s
// a zero-copy receive takes the CPSW's whole 2 024-byte buffer past the
// kernel's 256-byte headroom: RX chunks are 4 KiB
#define RX_CHUNK 4096u
#define RX_RING 1024u
#define SMALL_RING 64u                  // the ring a direction does not use, which bind still asks for

struct ring {
	void *map;
	size_t len;
	uint32_t *producer;
	uint32_t *consumer;
	uint32_t *flags;
	void *descs;
	uint32_t mask;
	uint32_t size;
	uint32_t cached;                // RX: the consumer as peeked, not yet released
};

struct xsk {
	int fd;
	bool rx;
	bool zero_copy;
	bool huge;
	bool busy;                      // xsk_set_busy(): each call below is the queue's NAPI poll
	uint8_t *umem;
	size_t umem_len;
	unsigned chunks;
	unsigned chunk;                 // bytes
	struct ring fill, comp, ring;   // ring: the RX or the TX ring
	uint64_t *free_chunks;          // TX: the chunks not in flight, a stack
	unsigned n_free;
	unsigned peeked;                // RX: frames handed out by the last peek
	int map_fd, prog_fd, link_fd;
};

// rtc_poll.c's loop serves the zero-copy sockets' queues: no kicks (xsk.h)
static bool polled;

void xsk_set_polled(bool on)
{
	__atomic_store_n(&polled, on, __ATOMIC_RELEASE);
}

static int sys_bpf(int cmd, union bpf_attr *a)
{
	return (int)syscall(__NR_bpf, cmd, a, sizeof *a);
}

static int ring_map(int fd, struct ring *r, const struct xdp_ring_offset *o, uint32_t n, size_t esz, off_t pgoff)
{
	size_t len = o->desc + n * esz;
	uint8_t *m = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, pgoff);
	if (m == MAP_FAILED) {
		return -1;
	}
	r->map = m;
	r->len = len;
	r->producer = (uint32_t *)(m + o->producer);
	r->consumer = (uint32_t *)(m + o->consumer);
	r->flags = (uint32_t *)(m + o->flags);
	r->descs = m + o->desc;
	r->size = n;
	r->mask = n - 1;
	return 0;
}

void xsk_close(struct xsk *x)
{
	if (x == NULL) {
		return;
	}
	if (x->link_fd >= 0) {
		close(x->link_fd);      // detaches the program
	}
	if (x->prog_fd >= 0) {
		close(x->prog_fd);
	}
	if (x->map_fd >= 0) {
		close(x->map_fd);
	}
	struct ring *rs[] = {&x->fill, &x->comp, &x->ring};
	for (unsigned i = 0; i < 3; ++i) {
		if (rs[i]->map != NULL) {
			munmap(rs[i]->map, rs[i]->len);
		}
	}
	if (x->fd >= 0) {
		close(x->fd);
	}
	if (x->umem != NULL) {
		munmap(x->umem, x->umem_len);
	}
	free(x->free_chunks);
	free(x);
}

static struct xsk *fail(struct xsk *x, const char **step, const char *what)
{
	int err = errno;
	*step = what;
	xsk_close(x);
	errno = err != 0 ? err : EIO;
	return NULL;
}

// The socket, its umem and its rings, bound to queue `qid`: zero-copy first
// when `zc`, else (or when the driver refuses it) copy mode.
static struct xsk *open_socket(const char *ifname, unsigned qid, bool rx, bool zc, const char **step)
{
	struct xsk *x = calloc(1, sizeof *x);
	if (x == NULL) {
		*step = "allocate";
		return NULL;
	}
	x->fd = x->map_fd = x->prog_fd = x->link_fd = -1;
	x->rx = rx;
	x->chunks = rx ? RX_CHUNKS : TX_CHUNKS;
	x->chunk = rx ? RX_CHUNK : XSK_CHUNK;
	x->umem_len = (size_t)x->chunks * x->chunk;
	unsigned ifindex = if_nametoindex(ifname);
	if (ifindex == 0) {
		return fail(x, step, "interface");
	}
	x->fd = socket(AF_XDP, SOCK_RAW | SOCK_CLOEXEC, 0);
	if (x->fd < 0) {
		return fail(x, step, "socket");
	}
	// in 2 MiB pages if reserved: contiguous, one TLB entry each
	void *m = MAP_FAILED;
	if (x->umem_len % HUGE_BYTES == 0) {
		m = mmap(NULL, x->umem_len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_POPULATE | MAP_HUGETLB, -1, 0);
		x->huge = m != MAP_FAILED;
	}
	if (m == MAP_FAILED) {
		m = mmap(NULL, x->umem_len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_POPULATE, -1, 0);
	}
	if (m == MAP_FAILED) {
		return fail(x, step, "umem");
	}
	x->umem = m;
	struct xdp_umem_reg mr = {.addr = (uint64_t)(uintptr_t)x->umem, .len = x->umem_len, .chunk_size = x->chunk};
	int fill = rx ? (int)RX_CHUNKS : (int)SMALL_RING;
	int comp = rx ? (int)SMALL_RING : (int)TX_RING;
	int ring = rx ? (int)RX_RING : (int)TX_RING;
	struct xdp_mmap_offsets off;
	socklen_t ol = sizeof off;
	if (setsockopt(x->fd, SOL_XDP, XDP_UMEM_REG, &mr, sizeof mr) != 0 ||
	    setsockopt(x->fd, SOL_XDP, XDP_UMEM_FILL_RING, &fill, sizeof fill) != 0 ||
	    setsockopt(x->fd, SOL_XDP, XDP_UMEM_COMPLETION_RING, &comp, sizeof comp) != 0 ||
	    setsockopt(x->fd, SOL_XDP, rx ? XDP_RX_RING : XDP_TX_RING, &ring, sizeof ring) != 0 ||
	    getsockopt(x->fd, SOL_XDP, XDP_MMAP_OFFSETS, &off, &ol) != 0) {
		return fail(x, step, "umem and rings");
	}
	if (ring_map(x->fd, &x->fill, &off.fr, (uint32_t)fill, sizeof(uint64_t), XDP_UMEM_PGOFF_FILL_RING) != 0 ||
	    ring_map(x->fd, &x->comp, &off.cr, (uint32_t)comp, sizeof(uint64_t), XDP_UMEM_PGOFF_COMPLETION_RING) != 0 ||
	    ring_map(x->fd, &x->ring, rx ? &off.rx : &off.tx, (uint32_t)ring, sizeof(struct xdp_desc),
		     rx ? XDP_PGOFF_RX_RING : XDP_PGOFF_TX_RING) != 0) {
		return fail(x, step, "ring map");
	}
	if (rx) {
		// every chunk to the fill ring
		uint64_t *f = x->fill.descs;
		for (uint32_t i = 0; i < RX_CHUNKS; ++i) {
			f[i] = (uint64_t)i * x->chunk;
		}
		__atomic_store_n(x->fill.producer, RX_CHUNKS, __ATOMIC_RELEASE);
	} else {
		x->free_chunks = malloc(sizeof(uint64_t) * x->chunks);
		if (x->free_chunks == NULL) {
			return fail(x, step, "allocate");
		}
		for (unsigned i = 0; i < x->chunks; ++i) {
			x->free_chunks[i] = (uint64_t)(x->chunks - 1u - i) * XSK_CHUNK;
		}
		x->n_free = x->chunks;
	}
	struct sockaddr_xdp sx = {.sxdp_family = AF_XDP, .sxdp_ifindex = ifindex, .sxdp_queue_id = qid};
	if (zc) {
		sx.sxdp_flags = XDP_ZEROCOPY | XDP_USE_NEED_WAKEUP;
		x->zero_copy = bind(x->fd, (struct sockaddr *)&sx, sizeof sx) == 0;
	}
	if (!x->zero_copy) {
		sx.sxdp_flags = XDP_COPY;
		if (bind(x->fd, (struct sockaddr *)&sx, sizeof sx) != 0) {
			return fail(x, step, "bind");
		}
	}
	return x;
}

struct xsk *xsk_tx_open(const char *ifname, unsigned qid, const char **step)
{
	return open_socket(ifname, qid, false, true, step);
}

// Give completed chunks back to the free stack.
static void reap(struct xsk *x)
{
	uint32_t cons = *x->comp.consumer;
	uint32_t prod = __atomic_load_n(x->comp.producer, __ATOMIC_ACQUIRE);
	const uint64_t *c = x->comp.descs;
	while (cons != prod && x->n_free < x->chunks) {
		x->free_chunks[x->n_free++] = c[cons & x->comp.mask] & ~(uint64_t)(XSK_CHUNK - 1u);
		cons++;
	}
	__atomic_store_n(x->comp.consumer, cons, __ATOMIC_RELEASE);
}

unsigned xsk_tx_send(struct xsk *x, const uint8_t *const *frames, const size_t *lens, unsigned n)
{
	reap(x);
	struct xdp_desc *d = x->ring.descs;
	uint32_t prod = *x->ring.producer;
	uint32_t cons = __atomic_load_n(x->ring.consumer, __ATOMIC_ACQUIRE);
	unsigned j = 0;
	for (; j < n; ++j) {
		if (x->n_free == 0 || prod - cons >= x->ring.size || lens[j] > XSK_CHUNK) {
			break;
		}
		uint64_t a = x->free_chunks[--x->n_free];
		memcpy(x->umem + a, frames[j], lens[j]);
		d[prod & x->ring.mask] = (struct xdp_desc){.addr = a, .len = (uint32_t)lens[j], .options = 0};
		prod++;
	}
	__atomic_store_n(x->ring.producer, prod, __ATOMIC_RELEASE);
	// A kick whenever the ring holds descriptors the kernel has not taken, not only when this call added some:
	// copy mode sends them in the kick, zero-copy takes them once woken, if the driver asks for a wakeup
	// (XDP_USE_NEED_WAKEUP). A ring the driver left full, its wakeups refused while the port was down, would
	// otherwise never be woken again: this call adds nothing to a full ring, and with nothing in flight the
	// driver has no completion to poll for. The streams then stay silent (the board after eth0 down and up).
	// In busy mode (xsk_set_busy) exactly one sendto per call, descriptors or not: it is the poll that
	// reaps the last slot's completions and pushes this slot's descriptors, in this thread.
	if (x->busy || (prod != cons && (!x->zero_copy || (!__atomic_load_n(&polled, __ATOMIC_RELAXED) &&
					       (__atomic_load_n(x->ring.flags, __ATOMIC_ACQUIRE) & XDP_RING_NEED_WAKEUP))))) {
		(void)sendto(x->fd, NULL, 0, MSG_DONTWAIT, NULL, 0);
	}
	return j;
}

void xsk_tx_lines(const struct xsk *x, const size_t *lens, unsigned n, struct pf_set *s)
{
	if (x == NULL || x->rx || n == 0u) {
		return;
	}
	uint32_t prod = *x->ring.producer;
	pf_add(s, x->ring.producer, sizeof(uint32_t), true);
	pf_add(s, x->ring.consumer, sizeof(uint32_t), false);
	pf_ring(s, x->ring.descs, sizeof(struct xdp_desc), x->ring.mask, prod, n, true);
	// reap() pushes the completions onto the free stack, oldest first; the send pops the top: the last one first
	uint32_t ccons = *x->comp.consumer;
	uint32_t cprod = __atomic_load_n(x->comp.producer, __ATOMIC_ACQUIRE);
	uint32_t done = cprod - ccons;
	if (done > x->chunks - x->n_free) {
		done = x->chunks - x->n_free;
	}
	pf_add(s, x->comp.producer, sizeof(uint32_t), false);
	pf_add(s, x->comp.consumer, sizeof(uint32_t), true);
	pf_ring(s, x->comp.descs, sizeof(uint64_t), x->comp.mask, ccons, done, false);
	const uint64_t *c = x->comp.descs;
	unsigned all = x->n_free + done;
	unsigned m = n < all ? n : all;
	if (m > done) {
		pf_add(s, &x->free_chunks[x->n_free - (m - done)], sizeof(uint64_t) * (m - done), false);
	}
	for (unsigned j = 0; j < m; ++j) {
		unsigned idx = all - 1u - j;
		uint64_t a = idx >= x->n_free ? c[(ccons + (idx - x->n_free)) & x->comp.mask] & ~(uint64_t)(XSK_CHUNK - 1u)
					       : x->free_chunks[idx];
		if (a + XSK_CHUNK <= x->umem_len) {
			pf_add(s, x->umem + a, lens[j] < XSK_CHUNK ? lens[j] : XSK_CHUNK, true);
		}
	}
}

void xsk_rx_lines(const struct xsk *x, unsigned n, size_t head, struct pf_set *s)
{
	if (x == NULL || !x->rx || n == 0u) {
		return;
	}
	uint32_t cons = *x->ring.consumer;
	pf_add(s, x->ring.consumer, sizeof(uint32_t), true);
	pf_add(s, x->ring.producer, sizeof(uint32_t), false);
	pf_ring(s, x->ring.descs, sizeof(struct xdp_desc), x->ring.mask, cons, n, false);
	pf_add(s, x->fill.producer, sizeof(uint32_t), true);
	pf_ring(s, x->fill.descs, sizeof(uint64_t), x->fill.mask, *x->fill.producer, n, true);
	// the frames the kernel handed over: past its producer's store (release), synced for the CPU before it
	uint32_t prod = __atomic_load_n(x->ring.producer, __ATOMIC_ACQUIRE);
	const struct xdp_desc *d = x->ring.descs;
	for (uint32_t k = cons; k != prod && k - cons < n; ++k) {
		const struct xdp_desc *e = &d[k & x->ring.mask];
		if (e->addr + e->len <= x->umem_len) {
			pf_add(s, x->umem + e->addr, head < e->len ? head : e->len, false);
		}
	}
}

void xsk_tx_poll(struct xsk *x)
{
	reap(x);
	(void)sendto(x->fd, NULL, 0, MSG_DONTWAIT, NULL, 0);
}

#define INSN(c, d, s_, o, i) ((struct bpf_insn){.code = (c), .dst_reg = (d), .src_reg = (s_), .off = (o), .imm = (i)})

// The steering program. A frame on any queue but `qid` is XDP_PASS before a
// byte of it is read: the NIC keeps SR class traffic on `qid`, everything else
// reaches the stack. On `qid`, a Stream Data PDU (EtherType 0x22f0, subtype <0x80)
// behind one 802.1Q tag, or untagged, goes to the map's one socket; control and
// every other frame there is XDP_PASS.
static int attach(struct xsk *x, unsigned ifindex, unsigned qid)
{
	union bpf_attr a;
	memset(&a, 0, sizeof a);
	a.map_type = BPF_MAP_TYPE_XSKMAP;
	a.key_size = 4;
	a.value_size = 4;
	a.max_entries = 1;              // the socket bound to qid, at key 0
	x->map_fd = sys_bpf(BPF_MAP_CREATE, &a);
	if (x->map_fd < 0) {
		return -1;
	}
	struct bpf_insn p[] = {
		INSN(BPF_LDX | BPF_MEM | BPF_W, 2, 1, 16, 0),           // 0: r2 = rx_queue_index
		INSN(BPF_JMP | BPF_JNE | BPF_K, 2, 0, 20, (int32_t)qid), // 1: another queue -> 22 pass
		INSN(BPF_LDX | BPF_MEM | BPF_W, 2, 1, 0, 0),            // 2: r2 = data
		INSN(BPF_LDX | BPF_MEM | BPF_W, 3, 1, 4, 0),            // 3: r3 = data_end
		INSN(BPF_ALU64 | BPF_MOV | BPF_X, 4, 2, 0, 0),          // 4: r4 = data
		INSN(BPF_ALU64 | BPF_ADD | BPF_K, 4, 0, 0, 19),         // 5: r4 += 19
		INSN(BPF_JMP | BPF_JGT | BPF_X, 4, 3, 15, 0),           // 6: past the end -> 22 pass
		INSN(BPF_LDX | BPF_MEM | BPF_H, 5, 2, 12, 0),           // 7: r5 = EtherType (as loaded, LE)
		INSN(BPF_JMP | BPF_JEQ | BPF_K, 5, 0, 5, 0xF022),       // 8: 0x22f0 -> 14 untagged
		INSN(BPF_JMP | BPF_JNE | BPF_K, 5, 0, 12, 0x0081),      // 9: not 0x8100 -> 22 pass
		INSN(BPF_LDX | BPF_MEM | BPF_H, 5, 2, 16, 0),           // 10: r5 = the inner EtherType
		INSN(BPF_JMP | BPF_JNE | BPF_K, 5, 0, 10, 0xF022),      // 11: not 0x22f0 -> 22 pass
		INSN(BPF_LDX | BPF_MEM | BPF_B, 5, 2, 18, 0),           // 12: r5 = subtype (tagged)
		INSN(BPF_JMP | BPF_JA, 0, 0, 1, 0),                     // 13: -> 15
		INSN(BPF_LDX | BPF_MEM | BPF_B, 5, 2, 14, 0),           // 14: r5 = subtype (untagged)
		INSN(BPF_JMP | BPF_JSET | BPF_K, 5, 0, 6, 0x80),        // 15: control subtype -> 22 pass
		INSN(BPF_LD | BPF_DW | BPF_IMM, 1, BPF_PSEUDO_MAP_FD, 0, x->map_fd), // 16-17: r1 = the map
		INSN(0, 0, 0, 0, 0),
		INSN(BPF_ALU64 | BPF_MOV | BPF_K, 2, 0, 0, 0),          // 18: r2 = key 0
		INSN(BPF_ALU64 | BPF_MOV | BPF_K, 3, 0, 0, XDP_PASS),   // 19: r3 = XDP_PASS when no socket
		INSN(BPF_JMP | BPF_CALL, 0, 0, 0, BPF_FUNC_redirect_map), // 20
		INSN(BPF_JMP | BPF_EXIT, 0, 0, 0, 0),                   // 21
		INSN(BPF_ALU64 | BPF_MOV | BPF_K, 0, 0, 0, XDP_PASS),   // 22: pass
		INSN(BPF_JMP | BPF_EXIT, 0, 0, 0, 0),                   // 23
	};
	memset(&a, 0, sizeof a);
	a.prog_type = BPF_PROG_TYPE_XDP;
	a.insns = (uint64_t)(uintptr_t)p;
	a.insn_cnt = sizeof p / sizeof p[0];
	a.license = (uint64_t)(uintptr_t)"GPL";
	a.expected_attach_type = BPF_XDP;
	x->prog_fd = sys_bpf(BPF_PROG_LOAD, &a);
	if (x->prog_fd < 0) {
		return -1;
	}
	uint32_t key = 0, val = (uint32_t)x->fd;
	memset(&a, 0, sizeof a);
	a.map_fd = (uint32_t)x->map_fd;
	a.key = (uint64_t)(uintptr_t)&key;
	a.value = (uint64_t)(uintptr_t)&val;
	a.flags = BPF_ANY;
	if (sys_bpf(BPF_MAP_UPDATE_ELEM, &a) != 0) {
		return -1;
	}
	// native XDP, or the generic hook where the driver has none (a host's veth)
	for (unsigned flags = 0; flags <= 2u; flags += 2u) {
		memset(&a, 0, sizeof a);
		a.link_create.prog_fd = (uint32_t)x->prog_fd;
		a.link_create.target_ifindex = ifindex;
		a.link_create.attach_type = BPF_XDP;
		a.link_create.flags = flags;    // 2: XDP_FLAGS_SKB_MODE
		x->link_fd = sys_bpf(BPF_LINK_CREATE, &a);
		if (x->link_fd >= 0) {
			return 0;
		}
	}
	return -1;
}

struct xsk *xsk_rx_open(const char *ifname, unsigned qid, const char **step)
{
	// zero-copy where the driver takes it (the Ethernet Cap kernel's 0007 on the
	// flows zc_rx_flows names), else copy mode
	struct xsk *x = open_socket(ifname, qid, true, true, step);
	if (x == NULL) {
		return NULL;
	}
	if (attach(x, if_nametoindex(ifname), qid) != 0) {
		return fail(x, step, "XDP program");
	}
	return x;
}

unsigned xsk_rx_peek(struct xsk *x, const uint8_t **frames, size_t *lens, unsigned max)
{
	uint32_t cons = *x->ring.consumer;
	uint32_t prod = __atomic_load_n(x->ring.producer, __ATOMIC_ACQUIRE);
	const struct xdp_desc *d = x->ring.descs;
	unsigned n = 0;
	for (; n < max && cons + n != prod; ++n) {
		const struct xdp_desc *e = &d[(cons + n) & x->ring.mask];
		frames[n] = x->umem + e->addr;
		lens[n] = e->len;
	}
	x->peeked = n;
	return n;
}

void xsk_rx_release(struct xsk *x, unsigned n)
{
	if (n > x->peeked) {
		n = x->peeked;
	}
	uint32_t cons = *x->ring.consumer;
	const struct xdp_desc *d = x->ring.descs;
	uint64_t *f = x->fill.descs;
	uint32_t fp = *x->fill.producer;
	for (unsigned i = 0; i < n; ++i) {
		f[(fp + i) & x->fill.mask] = d[(cons + i) & x->ring.mask].addr & ~(uint64_t)(x->chunk - 1u);
	}
	__atomic_store_n(x->fill.producer, fp + n, __ATOMIC_RELEASE);
	__atomic_store_n(x->ring.consumer, cons + n, __ATOMIC_RELEASE);
	x->peeked = 0;
	// A zero-copy flow the driver could not top up from the fill ring waits for this socket's wakeup
	// (XDP_USE_NEED_WAKEUP: the driver sets the flag, a receive call wakes its NAPI) before it takes the buffers
	// returned since. A flow that ran dry receives nothing, so it raises no interrupt that would refill it either:
	// without the wakeup it stays dry, and the AAF inputs receive nothing again.
	// In busy mode no kick: the next xsk_rx_poll() is the NAPI's poll, which takes the buffers.
	if (x->zero_copy && !x->busy && !__atomic_load_n(&polled, __ATOMIC_RELAXED) &&
	    (__atomic_load_n(x->fill.flags, __ATOMIC_ACQUIRE) & XDP_RING_NEED_WAKEUP)) {
		(void)recvfrom(x->fd, NULL, 0, MSG_DONTWAIT, NULL, NULL);
	}
}

void xsk_rx_poll(struct xsk *x)
{
	(void)recvfrom(x->fd, NULL, 0, MSG_DONTWAIT, NULL, NULL);
}

unsigned xsk_set_busy(struct xsk *x, bool on)
{
	int one = on ? 1 : 0, budget = BUSY_BUDGET;
	unsigned id = 0;
	socklen_t l = sizeof id;
	if (x == NULL) {
		errno = EINVAL;
		return 0;
	}
	if (on && !x->zero_copy) {
		// a copy-mode socket transmits in its kick, not in the NAPI's poll
		errno = EOPNOTSUPP;
		return 0;
	}
	x->busy = false;
	if (!on) {
		// sk_ll_usec 0 first: no call busy-polls from here on, whatever the preference
		(void)setsockopt(x->fd, SOL_SOCKET, SO_BUSY_POLL, &one, sizeof one);
		(void)setsockopt(x->fd, SOL_SOCKET, SO_PREFER_BUSY_POLL, &one, sizeof one);
		return 0;
	}
	if (setsockopt(x->fd, SOL_SOCKET, SO_PREFER_BUSY_POLL, &one, sizeof one) != 0 ||
	    setsockopt(x->fd, SOL_SOCKET, SO_BUSY_POLL_BUDGET, &budget, sizeof budget) != 0 ||
	    setsockopt(x->fd, SOL_SOCKET, SO_BUSY_POLL, &one, sizeof one) != 0 ||
	    getsockopt(x->fd, SOL_SOCKET, SO_INCOMING_NAPI_ID, &id, &l) != 0) {
		int err = errno;
		(void)xsk_set_busy(x, false);
		errno = err;
		return 0;
	}
	if (id == 0u) {
		// no NAPI behind the queue: the calls would not poll anything
		(void)xsk_set_busy(x, false);
		errno = ENODEV;
		return 0;
	}
	x->busy = true;
	return id;
}

unsigned xsk_napi_id(const struct xsk *x)
{
	unsigned id = 0;
	socklen_t l = sizeof id;
	if (x == NULL || getsockopt(x->fd, SOL_SOCKET, SO_INCOMING_NAPI_ID, &id, &l) != 0) {
		return 0;
	}
	return id;
}

uint64_t xsk_rx_drops(const struct xsk *x)
{
	struct xdp_statistics s;
	socklen_t l = sizeof s;
	if (getsockopt(x->fd, SOL_XDP, XDP_STATISTICS, &s, &l) != 0) {
		return 0;
	}
	return s.rx_dropped + s.rx_ring_full + s.rx_fill_ring_empty_descs;
}

bool xsk_zero_copy(const struct xsk *x)
{
	return x->zero_copy;
}

bool xsk_huge_pages(const struct xsk *x)
{
	return x->huge;
}
