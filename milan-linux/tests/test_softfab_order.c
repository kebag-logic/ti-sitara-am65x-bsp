// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_softfab_order.c - the soft fabric serves MRP before ATDECC (the traffic
// order, docs/traffic-priority.md; src/softfab.c softfab_pump). Run inside a
// private network namespace on a veth pair (tests/run-netns-softfab.sh):
//
//   test_softfab_order <fabric interface> <peer interface>
//
// The peer queues 100 ADP frames, then one MSRP and one MVRP frame, before the
// fabric's first look. One pump hands the model at most 64 frames of a socket:
// with one socket for both, the MRP frames would wait behind 64 ADP; with
// MRP's own, read first, that pump hands both MRP frames and 64 ADP. The
// following pumps take the remaining 36 ADP. Exit 0 = pass, 1 = fail.

#define _GNU_SOURCE
#include <arpa/inet.h>
#include <linux/if_packet.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "softfab.h"

static int send_frame(int fd, int ifindex, const uint8_t dst[6], uint16_t type, uint8_t first)
{
	uint8_t f[64] = {0};
	memcpy(f, dst, 6);
	const uint8_t src[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0x02};
	memcpy(f + 6, src, 6);
	f[12] = (uint8_t)(type >> 8);
	f[13] = (uint8_t)type;
	f[14] = first;
	struct sockaddr_ll to = {.sll_family = AF_PACKET, .sll_ifindex = ifindex, .sll_halen = 6};
	memcpy(to.sll_addr, dst, 6);
	return sendto(fd, f, sizeof f, 0, (struct sockaddr *)&to, sizeof to) == (ssize_t)sizeof f ? 0 : -1;
}

int main(int argc, char **argv)
{
	if (argc != 3) {
		fprintf(stderr, "usage: test_softfab_order <fabric interface> <peer interface>\n");
		return 2;
	}
	struct softfab sf;
	struct softfab_config cfg = {.ifname = argv[1]};
	if (softfab_open(&sf, &cfg) != 0) {
		return 1;
	}
	int peer = socket(AF_PACKET, SOCK_RAW, htons(ETH_P_ALL));
	int ifindex = (int)if_nametoindex(argv[2]);
	if (peer < 0 || ifindex == 0) {
		perror("peer socket");
		return 1;
	}
	static const uint8_t adp[6] = {0x91, 0xE0, 0xF0, 0x01, 0x00, 0x00};
	static const uint8_t nearest[6] = {0x01, 0x80, 0xC2, 0x00, 0x00, 0x0E};
	static const uint8_t mvrp[6] = {0x01, 0x80, 0xC2, 0x00, 0x00, 0x21};
	for (int k = 0; k < 100; ++k) {
		if (send_frame(peer, ifindex, adp, 0x22F0, 0xFA) != 0) {
			perror("send ADP");
			return 1;
		}
	}
	if (send_frame(peer, ifindex, nearest, 0x22EA, 0x00) != 0 || send_frame(peer, ifindex, mvrp, 0x88F5, 0x00) != 0) {
		perror("send MRP");
		return 1;
	}
	struct timespec settle = {0, 100 * 1000 * 1000};
	nanosleep(&settle, NULL);

	softfab_pump(&sf, false);
	unsigned long long first = sf.stats.rx_frames, first_mrp = sf.stats.rx_mrp_frames;
	for (int k = 0; k < 10; ++k) {
		softfab_pump(&sf, false);
	}
	unsigned long long total = sf.stats.rx_frames, total_mrp = sf.stats.rx_mrp_frames;
	softfab_close(&sf);
	close(peer);

	int fail = 0;
	printf("first pump: %llu frames, %llu of them MRP (want 66, 2: both MRP frames ahead of the ADP backlog)\n",
	       first, first_mrp);
	if (first != 66 || first_mrp != 2) {
		fail = 1;
	}
	printf("all pumps: %llu frames, %llu MRP (want 102, 2)\n", total, total_mrp);
	if (total != 102 || total_mrp != 2) {
		fail = 1;
	}
	printf("test_softfab_order: %s\n", fail ? "FAIL" : "PASS");
	return fail;
}
