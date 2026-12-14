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

#include "shish_lan/error.h"
#include "shish_lan/mrp.h"

#define ETH_HEADER 14u
#define ETH_MIN 60u
#define TICK_NS 10000000ll  // lwSRP's timers count centiseconds

#define RX_BUDGET 16u  // frames per port before timers and other ports run

struct port {
	char name[IFNAMSIZ];
	int fd;
	unsigned ifindex;
	bool tx_blocked;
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

static int port_open(struct port *p, const uint8_t *group_addr)
{
	struct ifreq ifr = { 0 };
	struct sockaddr_ll addr = { .sll_family = AF_PACKET, .sll_protocol = htons(MRP_ETHERTYPE_MSRP) };
	struct packet_mreq group = { .mr_type = PACKET_MR_MULTICAST, .mr_alen = 6 };

	memcpy(ifr.ifr_name, p->name, sizeof ifr.ifr_name);
	addr.sll_ifindex = group.mr_ifindex = (int)p->ifindex;
	memcpy(group.mr_address, group_addr, 6);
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
	(void)pdu;  // the MRPDU is in p->frame, where msrp_map_transmit was told to build it

	memcpy(p->frame, msrp_map_app(ctx)->ops->group_addr, 6);
	memcpy(p->frame + 6, p->mac, 6);
	p->frame[12] = MRP_ETHERTYPE_MSRP >> 8;
	p->frame[13] = MRP_ETHERTYPE_MSRP & 0xff;
	if (n < ETH_MIN) {
		memset(p->frame + n, 0, ETH_MIN - n);
		n = ETH_MIN;
	}
	ssize_t sent = send(p->fd, p->frame, n, 0);
	p->tx_blocked = sent < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == ENOBUFS || errno == EINTR);
	if (sent < 0)
		return -errno;
	return sent == (ssize_t)n ? 0 : -EIO;
}

static int port_receive(struct msrp_map *map, uint8_t port_id)
{
	uint8_t frame[1514];
	struct sockaddr_ll from = { 0 };
	// lwSRP rejects RX while a prepared TX awaits retry. Leave the frames
	// in the socket queue, including any one-shot Leave.
	if (ports[port_id].tx_blocked)
		return 0;
	for (unsigned i = 0; i < RX_BUDGET; i++) {
		socklen_t from_len = sizeof from;
		ssize_t n = recvfrom(ports[port_id].fd, frame, sizeof frame, 0, (struct sockaddr *)&from, &from_len);
		if (n < 0)
			return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR ? 0 : -errno;
		if (from.sll_pkttype == PACKET_OUTGOING || n <= (ssize_t)ETH_HEADER || memcmp(frame, msrp_map_app(map)->ops->group_addr, 6) != 0)
			continue;
		// A malformed frame is local to this datagram.
		int r = msrp_map_rx(map, port_id, frame + ETH_HEADER, (size_t)n - ETH_HEADER);
		if (r == -SHLAN_ERROR_NO_MEMORY)
			return -ENOMEM;
	}
	return 0;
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
		ports[p].ifindex = if_nametoindex(head);
		if (!ports[p].ifindex) {
			fprintf(stderr, "msrp-bridged: unknown interface %s\n", head);
			return 2;
		}
		for (uint8_t i = 0; i < p; i++) {
			if (ports[i].ifindex == ports[p].ifindex) {
				fprintf(stderr, "msrp-bridged: duplicate interface %s\n", head);
				return 2;
			}
		}
		snprintf(ports[p].name, sizeof ports[p].name, "%s", head);
		config.latency_ns[p] = (uint32_t)latency;
	}
	struct msrp_map *map = msrp_map_create(&config);
	if (!map) {
		fprintf(stderr, "msrp-bridged: no memory\n");
		return 1;
	}
	for (uint8_t p = 0; p < config.n_ports; p++) {
		if (port_open(&ports[p], msrp_map_app(map)->ops->group_addr) < 0) {
			fprintf(stderr, "msrp-bridged: %s: %s\n", ports[p].name, strerror(errno));
			msrp_map_destroy(map);
			return 1;
		}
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
			int r = msrp_map_transmit(map, p, ports[p].frame + ETH_HEADER, sizeof ports[p].frame - ETH_HEADER,
				port_send, map);
			if (r < 0 && !ports[p].tx_blocked) {
				fprintf(stderr, "msrp-bridged: transmit %s: %s\n", ports[p].name, strerror(-r));
				goto failed;
			}
			// Retry on the next timer tick. ENOBUFS can occur on a writable socket.
			fds[p] = (struct pollfd){ .fd = ports[p].fd, .events = ports[p].tx_blocked ? 0 : POLLIN };
		}
		int64_t wait_ns = next_tick - now_ns();
		int ready = poll(fds, config.n_ports, wait_ns > 0 ? (int)(wait_ns / 1000000) + 1 : 0);
		if (ready < 0 && errno != EINTR) {
			perror("msrp-bridged: poll");
			goto failed;
		}
		if (ready <= 0)
			continue;
		for (uint8_t p = 0; p < config.n_ports; p++) {
			if (fds[p].revents & (POLLERR | POLLHUP | POLLNVAL)) {
				fprintf(stderr, "msrp-bridged: lost socket on %s\n", ports[p].name);
				goto failed;
			}
			if (fds[p].revents & POLLIN) {
				int r = port_receive(map, p);
				if (r < 0) {
					fprintf(stderr, "msrp-bridged: receive %s: %s\n", ports[p].name, strerror(-r));
					goto failed;
				}
			}
		}
	}
	msrp_map_destroy(map);
	return 0;

failed:
	// This host skeleton has no hardware entries to undo. A new process
	// opens fresh participants after the link or socket is restored.
	msrp_map_destroy(map);
	return 1;
}
