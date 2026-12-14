// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// msrp_bridged.c - the embedded bridge's MSRP daemon: one MSRP participant on
// each port's netdev, and the bridge's attribute propagation between them
// (msrp_map.h).
//
// A SKELETON (docs/design/embedded-bridge.md): built and run by
// make check-bridge on a build host. No image installs it.
//
// usage: msrp-bridged BRIDGE-ID PRIORITY:VID IFACE:LATENCY-NS IFACE:LATENCY-NS [IFACE:LATENCY-NS ...]
//
//   BRIDGE-ID         the Bridge Identifier, 16 hex digits
//   PRIORITY:VID      SR class A as this bridge declares it on every port
//   IFACE:LATENCY-NS  a port's netdev and its portTcMaxLatency for class A
//
// Nothing has a default: each value is the bridge's configuration, and the
// work that derives it is not done (the design page's items 1a and 3a).
//
// It prints one line for each change of a stream's entry on a port (IEEE
// 802.1Q-2018 Table 35-12). The line is all there is: the skeleton writes no
// forwarding entry and no idle slope, takes every port as asCapable, and does
// not speak MVRP.

#include "msrp_map.h"

#include <arpa/inet.h>
#include <errno.h>
#include <inttypes.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "shish_lan/mrp.h"

#define ETH_HEADER 14u
#define ETH_MIN 60u
#define TICK_NS 10000000ll  // lwSRP's timers count centiseconds

// IEEE 802.1Q-2018 35.2.2.1, Table 8-1: the Nearest Bridge group address
static const uint8_t MSRP_DA[6] = { 0x01, 0x80, 0xc2, 0x00, 0x00, 0x0e };

struct port {
	char name[IFNAMSIZ];
	int fd;
	uint8_t mac[6];
	// One frame, the MRPDU after the header's room. lwSRP keeps an MRPDU
	// here until the socket takes it.
	uint8_t frame[1514];
};

static struct port ports[MSRP_MAP_MAX_PORTS];
static volatile sig_atomic_t stop;

static void on_signal(int sig)
{
	(void)sig;
	stop = 1;
}

static int port_open(struct port *p, const char *name)
{
	struct ifreq ifr = { 0 };
	struct sockaddr_ll addr = { .sll_family = AF_PACKET, .sll_protocol = htons(MRP_ETHERTYPE_MSRP) };
	struct packet_mreq group = { .mr_type = PACKET_MR_MULTICAST, .mr_alen = 6 };

	snprintf(p->name, sizeof p->name, "%s", name);
	snprintf(ifr.ifr_name, sizeof ifr.ifr_name, "%s", name);
	addr.sll_ifindex = group.mr_ifindex = (int)if_nametoindex(name);
	memcpy(group.mr_address, MSRP_DA, 6);
	p->fd = socket(AF_PACKET, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, htons(MRP_ETHERTYPE_MSRP));
	if (p->fd < 0 || addr.sll_ifindex == 0 || ioctl(p->fd, SIOCGIFHWADDR, &ifr) < 0 ||
	    bind(p->fd, (struct sockaddr *)&addr, sizeof addr) < 0 ||
	    setsockopt(p->fd, SOL_PACKET, PACKET_ADD_MEMBERSHIP, &group, sizeof group) < 0)
		return -1;
	memcpy(p->mac, ifr.ifr_hwaddr.sa_data, 6);
	return 0;
}

// lwSRP's send function: 0 once the socket took the whole frame.
static int port_send(void *ctx, uint8_t port_id, const uint8_t *pdu, size_t len)
{
	struct port *p = &ports[port_id];
	size_t n = ETH_HEADER + len;
	(void)ctx, (void)pdu;  // the MRPDU is in p->frame, where msrp_map_transmit was told to build it

	memcpy(p->frame, MSRP_DA, 6);
	memcpy(p->frame + 6, p->mac, 6);
	p->frame[12] = MRP_ETHERTYPE_MSRP >> 8;
	p->frame[13] = MRP_ETHERTYPE_MSRP & 0xff;
	if (n < ETH_MIN) {
		memset(p->frame + n, 0, ETH_MIN - n);
		n = ETH_MIN;
	}
	return send(p->fd, p->frame, n, 0) == (ssize_t)n ? 0 : -1;
}

static void port_receive(struct msrp_map *map, uint8_t port_id)
{
	uint8_t frame[1514];
	struct sockaddr_ll from;
	for (;;) {
		socklen_t from_len = sizeof from;
		ssize_t n = recvfrom(ports[port_id].fd, frame, sizeof frame, 0, (struct sockaddr *)&from, &from_len);
		if (n < 0)
			return;  // drained, or the netdev went down: the Registrars' timers do the rest
		if (from.sll_pkttype == PACKET_OUTGOING || n <= (ssize_t)ETH_HEADER || memcmp(frame, MSRP_DA, 6) != 0)
			continue;
		(void)msrp_map_rx(map, port_id, frame + ETH_HEADER, (size_t)n - ETH_HEADER);
	}
}

static void on_entry(void *ctx, uint8_t port, const struct msrp_stream_id *stream,
	const struct msrp_talker_adv *talker, enum msrp_map_entry entry)
{
	static const char *const name[] = { "none", "filtering", "forwarding" };
	const uint8_t *s = stream->bytes;
	(void)ctx;
	printf("entry port=%s stream=%02x%02x%02x%02x%02x%02x%02x%02x", ports[port].name, s[0], s[1], s[2], s[3], s[4],
		s[5], s[6], s[7]);
	if (talker)
		printf(" da=%02x:%02x:%02x:%02x:%02x:%02x vid=%u", talker->dest_mac[0], talker->dest_mac[1],
			talker->dest_mac[2], talker->dest_mac[3], talker->dest_mac[4], talker->dest_mac[5], talker->vlan_id);
	printf(" %s\n", name[entry]);
}

static int64_t now_ns(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (int64_t)t.tv_sec * 1000000000ll + t.tv_nsec;
}

// "HEAD:NUMBER": HEAD copied to head, NUMBER at most max. -1 if malformed.
static int split(const char *arg, char *head, size_t head_size, unsigned long max, unsigned long *number)
{
	const char *colon = strrchr(arg, ':');
	size_t n = colon ? (size_t)(colon - arg) : 0;
	char *end;

	if (n == 0 || n >= head_size || !colon[1])
		return -1;
	memcpy(head, arg, n);
	head[n] = 0;
	errno = 0;
	*number = strtoul(colon + 1, &end, 10);
	return errno || *end || *number > max ? -1 : 0;
}

int main(int argc, char **argv)
{
	struct msrp_map_config config = { .on_entry = on_entry };
	struct sigaction sa = { .sa_handler = on_signal };
	unsigned long vid, latency;
	char head[IFNAMSIZ];

	if (argc < 5 || argc > 3 + (int)MSRP_MAP_MAX_PORTS || strlen(argv[1]) != 16 ||
	    strspn(argv[1], "0123456789abcdefABCDEF") != 16 || split(argv[2], head, sizeof head, 4094, &vid) < 0 ||
	    strlen(head) != 1 || head[0] < '0' || head[0] > '7') {
		fprintf(stderr, "usage: msrp-bridged BRIDGE-ID PRIORITY:VID IFACE:LATENCY-NS IFACE:LATENCY-NS [...]\n");
		return 2;
	}
	for (unsigned i = 0; i < 8; i++)
		sscanf(argv[1] + 2 * i, "%2hhx", &config.bridge_id[i]);
	// 35.2.2.9.2: SR class A has the ID 6
	config.domain = (struct msrp_domain){ .class_id = 6, .priority = (uint8_t)(head[0] - '0'), .vid = (uint16_t)vid };
	config.n_ports = (uint8_t)(argc - 3);
	for (uint8_t p = 0; p < config.n_ports; p++) {
		if (split(argv[3 + p], head, sizeof head, UINT32_MAX, &latency) < 0) {
			fprintf(stderr, "msrp-bridged: %s: not IFACE:LATENCY-NS\n", argv[3 + p]);
			return 2;
		}
		if (port_open(&ports[p], head) < 0) {
			fprintf(stderr, "msrp-bridged: %s: %s\n", head, strerror(errno));
			return 1;
		}
		config.latency_ns[p] = (uint32_t)latency;
	}
	struct msrp_map *map = msrp_map_create(&config);
	if (!map) {
		fprintf(stderr, "msrp-bridged: no memory\n");
		return 1;
	}
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("msrp-bridged: %u ports, SR class A priority %u VID %u\n", config.n_ports, config.domain.priority,
		config.domain.vid);

	int64_t next_tick = now_ns() + TICK_NS;
	while (!stop) {
		struct pollfd fds[MSRP_MAP_MAX_PORTS];
		for (; now_ns() >= next_tick; next_tick += TICK_NS)
			msrp_map_tick(map);
		for (uint8_t p = 0; p < config.n_ports; p++) {
			(void)msrp_map_transmit(map, p, ports[p].frame + ETH_HEADER, sizeof ports[p].frame - ETH_HEADER,
				port_send, NULL);
			fds[p] = (struct pollfd){ .fd = ports[p].fd, .events = POLLIN };
		}
		int64_t wait_ns = next_tick - now_ns();
		if (poll(fds, config.n_ports, wait_ns > 0 ? (int)(wait_ns / 1000000) + 1 : 0) <= 0)
			continue;
		for (uint8_t p = 0; p < config.n_ports; p++)
			if (fds[p].revents & (POLLIN | POLLERR))  // reading also takes a netdev-down error off the socket
				port_receive(map, p);
	}
	msrp_map_destroy(map);
	return 0;
}
