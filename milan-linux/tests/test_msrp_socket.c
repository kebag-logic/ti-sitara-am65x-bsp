// SPDX-License-Identifier: Apache-2.0
// Exercise the daemon's actual RX loop and TX callback with a scripted socket.
// Use a single Domain registration so a lost Leave is visible at the boundary.
#define main daemon_main
#define recvfrom fixture_receive
#define send fixture_send
#include "../bridge/msrp_bridged.c"
#undef send
#undef recvfrom
#undef main

#undef NDEBUG
#include <assert.h>

static unsigned queued;
static bool refuse;
static uint8_t event;
static const uint8_t group[] = { 1, 0x80, 0xc2, 0, 0, 0xe };

ssize_t fixture_send(int fd, const void *buf, size_t n, int flags)
{
	(void)fd; (void)buf; (void)flags;
	errno = EAGAIN;
	return refuse ? -1 : (ssize_t)n;
}

ssize_t fixture_receive(int fd, void *buf, size_t cap, int flags, struct sockaddr *from, socklen_t *addrlen)
{
	(void)fd; (void)flags;
	struct sockaddr_ll addr = { .sll_pkttype = PACKET_MULTICAST };
	// One MSRP Domain: vector length one, class A, priority 3, VID 2.
	uint8_t pdu[] = { 0, 4, 4, 0, 9, 0, 1, 6, 3, 0, 2, event, 0, 0, 0, 0 };
	if (!queued) {
		errno = EAGAIN;
		return -1;
	}
	queued--;
	assert(*addrlen >= sizeof addr && cap >= ETH_HEADER + sizeof pdu);
	memcpy(from, &addr, sizeof addr);
	memcpy(buf, group, sizeof group);
	memcpy((uint8_t *)buf + ETH_HEADER, pdu, sizeof pdu);
	return ETH_HEADER + sizeof pdu;
}

int main(void)
{
	struct msrp_map_config cfg = { .n_ports = 2, .domain = { 6, 3, 2 } };
	struct msrp_map *map = msrp_map_create(&cfg);
	assert(map);
	queued = 1;
	port_receive(map, 0);
	assert(!msrp_map_boundary(map, 0));

	refuse = true;
	int r = 0;
	for (unsigned i = 0; i < 50 && !r; i++) {
		msrp_map_tick(map);
		r = msrp_map_transmit(map, 0, ports[0].frame + ETH_HEADER, 1500, port_send, map);
	}
	assert(r < 0);
	event = 5 * 36;  // Leave, first of the three packed events
	queued = 1;
	port_receive(map, 0);
	refuse = false;
	assert(msrp_map_transmit(map, 0, ports[0].frame + ETH_HEADER, 1500, port_send, map) == 1);
	port_receive(map, 0);
	for (unsigned i = 0; i <= MRP_LEAVE_TIME_CS; i++)
		msrp_map_tick(map);
	assert(msrp_map_boundary(map, 0));

	queued = 100;
	port_receive(map, 0);
	assert(queued > 0 && queued < 100);
	msrp_map_destroy(map);
	puts("PASS: one-shot Leave during send refusal and bounded receive");
	return 0;
}
