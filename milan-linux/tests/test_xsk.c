// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_xsk.c - xsk_tx_send's kick, on a TX socket whose rings are plain memory
// and whose fd is one end of a datagram socketpair: each kick, a zero-length
// sendto(), arrives at the other end and is counted.
//
//   - a frame posted to an empty ring is kicked, zero-copy with the driver
//     asking for a wakeup, and in copy mode;
//   - zero-copy with no wakeup asked (the driver polling): no kick;
//   - a ring the kernel left full is kicked although nothing can be posted.
//     The board's zero-copy talker deadlocked without that after "ip link set
//     eth0 down/up": the driver refused wakeups while the port was down, the
//     ring filled, and once up no call kicked it again;
//   - descriptors not taken and no free chunk: kicked;
//   - nothing pending: no kick.
//
// And xsk_rx_release's wakeup, a zero-length recvfrom(): one datagram is
// queued at the socket, and a wakeup consumes it.
//   - zero-copy, the driver asking for a wakeup (it could not top the flow up
//     from the fill ring): the buffers returned, and woken, with frames
//     released and with none. Without it a flow that ran dry stayed dry;
//   - zero-copy, the driver not asking: no wakeup;
//   - copy mode: no wakeup (the kernel copies, there is no flow to top up).
//
// It includes xsk.c to reach its struct xsk. Built and run by make check.

#include "../src/xsk.c"

#include <stdio.h>

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

#define RING 8u
#define CHUNKS 16u

static uint32_t producer, consumer, flags;
static struct xdp_desc descs[RING];
static uint32_t comp_producer, comp_consumer;
static uint64_t comp_descs[RING];
static uint8_t umem[CHUNKS * XSK_CHUNK];
static uint64_t free_chunks[CHUNKS];
static int peer_fd;

// A TX socket with `in_ring` descriptors not taken by the kernel, `n_free` free
// chunks, zero-copy or copy mode, the driver asking for a wakeup or not
static struct xsk socket_with(unsigned in_ring, unsigned n_free, bool zero_copy, bool need_wakeup, int fd)
{
	struct xsk x;
	memset(&x, 0, sizeof x);
	x.fd = fd;
	x.zero_copy = zero_copy;
	x.umem = umem;
	x.chunks = CHUNKS;
	consumer = 100u;
	producer = consumer + in_ring;
	flags = need_wakeup ? XDP_RING_NEED_WAKEUP : 0u;
	x.ring = (struct ring){.producer = &producer, .consumer = &consumer, .flags = &flags, .descs = descs,
			       .mask = RING - 1u, .size = RING};
	comp_producer = comp_consumer = 0u;
	x.comp = (struct ring){.producer = &comp_producer, .consumer = &comp_consumer, .descs = comp_descs,
			       .mask = RING - 1u, .size = RING};
	for (unsigned i = 0; i < n_free; ++i) {
		free_chunks[i] = (uint64_t)i * XSK_CHUNK;
	}
	x.free_chunks = free_chunks;
	x.n_free = n_free;
	return x;
}

// The kicks the last call sent: the zero-length datagrams waiting at the other end
static unsigned kicks(void)
{
	unsigned n = 0;
	char b;
	while (recv(peer_fd, &b, sizeof b, MSG_DONTWAIT) == 0) {
		n++;
	}
	return n;
}

static void one(const char *what, unsigned in_ring, unsigned n_free, bool zero_copy, bool need_wakeup,
		unsigned want_posted, unsigned want_kicks, int fd)
{
	static const uint8_t frame[64];
	const uint8_t *frames[1] = {frame};
	const size_t lens[1] = {sizeof frame};
	struct xsk x = socket_with(in_ring, n_free, zero_copy, need_wakeup, fd);
	unsigned posted = xsk_tx_send(&x, frames, lens, 1);
	unsigned k = kicks();
	char detail[96];
	snprintf(detail, sizeof detail, "posted %u (want %u), kicks %u (want %u)", posted, want_posted, k, want_kicks);
	check(what, posted == want_posted && k == want_kicks, detail);
}

// An RX socket with `received` frames peeked off its RX ring, zero-copy or copy mode, the driver asking for a
// wakeup on the fill ring or not
static uint32_t fill_producer, fill_consumer, fill_flags;
static uint64_t fill_descs[RING];

static struct xsk rx_socket_with(unsigned received, bool zero_copy, bool need_wakeup, int fd)
{
	struct xsk x;
	memset(&x, 0, sizeof x);
	x.fd = fd;
	x.rx = true;
	x.zero_copy = zero_copy;
	x.umem = umem;
	x.chunk = XSK_CHUNK;
	consumer = 100u;
	producer = consumer + received;
	for (unsigned i = 0; i < received; ++i) {
		descs[(consumer + i) & (RING - 1u)] = (struct xdp_desc){.addr = (uint64_t)i * XSK_CHUNK, .len = 64};
	}
	x.ring = (struct ring){.producer = &producer, .consumer = &consumer, .descs = descs, .mask = RING - 1u,
			       .size = RING};
	fill_producer = fill_consumer = 0u;
	fill_flags = need_wakeup ? XDP_RING_NEED_WAKEUP : 0u;
	x.fill = (struct ring){.producer = &fill_producer, .consumer = &fill_consumer, .flags = &fill_flags,
			       .descs = fill_descs, .mask = RING - 1u, .size = RING};
	return x;
}

// Whether the release woke the kernel: the datagram queued at the socket is gone
static void rx_one(const char *what, unsigned received, bool zero_copy, bool need_wakeup, bool want_wakeup, int fd)
{
	const uint8_t *f[RING];
	size_t l[RING];
	char b = 0;
	(void)send(peer_fd, &b, 1, 0);
	struct xsk x = rx_socket_with(received, zero_copy, need_wakeup, fd);
	unsigned n = xsk_rx_peek(&x, f, l, RING);
	xsk_rx_release(&x, n);
	bool woken = recv(fd, &b, 1, MSG_DONTWAIT | MSG_PEEK) < 0;
	while (recv(fd, &b, 1, MSG_DONTWAIT) >= 0) {
	}
	char detail[96];
	snprintf(detail, sizeof detail, "%u frames back on the fill ring (want %u), woken %d (want %d)",
		 fill_producer, received, woken, want_wakeup);
	check(what, fill_producer == received && woken == want_wakeup, detail);
}

int main(void)
{
	int sv[2];
	if (socketpair(AF_UNIX, SOCK_DGRAM, 0, sv) != 0) {
		perror("socketpair");
		return 2;
	}
	peer_fd = sv[1];
	one("zero-copy, wakeup asked: a frame posted to an empty ring is kicked", 0, CHUNKS, true, true, 1, 1, sv[0]);
	one("copy mode: a frame posted to an empty ring is kicked", 0, CHUNKS, false, false, 1, 1, sv[0]);
	one("zero-copy, the driver polling (no wakeup asked): no kick", 0, CHUNKS, true, false, 1, 0, sv[0]);
	one("zero-copy, a full ring the kernel did not take: nothing posted, and kicked", RING, CHUNKS, true, true,
	    0, 1, sv[0]);
	one("zero-copy, descriptors not taken and no free chunk: nothing posted, and kicked", 3, 0, true, true, 0, 1,
	    sv[0]);
	one("nothing pending and nothing to post: no kick", 0, 0, true, true, 0, 0, sv[0]);
	rx_one("RX zero-copy, the driver asking for a wakeup: the frames back on the fill ring, and woken", 3, true,
	       true, true, sv[0]);
	rx_one("RX zero-copy, the driver asking for a wakeup, nothing received: woken", 0, true, true, true, sv[0]);
	rx_one("RX zero-copy, the driver not asking: the frames back, no wakeup", 3, true, false, false, sv[0]);
	rx_one("RX copy mode: the frames back, no wakeup", 3, false, true, false, sv[0]);
	printf("test_xsk: %s (%d failures)\n", failures ? "FAIL" : "PASS", failures);
	return failures ? 1 : 0;
}
