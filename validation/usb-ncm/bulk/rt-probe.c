/* SPDX-License-Identifier: MIT */
/* Review probe (fable): ATDECC-like (AECP subtype 0xfb) latency across the NCM
 * gadget IN path, both ends in one VM so CLOCK_MONOTONIC is shared.
 *   lat send IFACE DSTMAC COUNT INTERVAL_US
 *   lat recv IFACE SECONDS OUTFILE
 *   hog CPU BUSY_US IDLE_US SECONDS   (SCHED_FIFO set by chrt outside)
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <netinet/ether.h>
#include <netpacket/packet.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static uint64_t now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (uint64_t)t.tv_sec * 1000000000ull + t.tv_nsec;
}

static int cmp(const void *a, const void *b)
{
	uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
	return x < y ? -1 : x > y;
}

int main(int argc, char **argv)
{
	if (argc == 6 && !strcmp(argv[1], "hog")) {
		argv++;
		cpu_set_t s;
		CPU_ZERO(&s);
		CPU_SET(atoi(argv[1]), &s);
		if (sched_setaffinity(0, sizeof(s), &s))
			return perror("affinity"), 1;
		uint64_t busy = atoll(argv[2]) * 1000, idle = atoll(argv[3]) * 1000;
		uint64_t end = now() + atoll(argv[4]) * 1000000000ull;
		while (now() < end) {
			uint64_t t = now() + busy;
			while (now() < t)
				;
			usleep(idle / 1000);
		}
		return 0;
	}
	if (argc < 4)
		return 2;
	int fd = socket(AF_PACKET, SOCK_RAW, htons(0x22f0));
	if (fd < 0)
		return perror("socket"), 1;
	struct ifreq ifr = {0};
	strncpy(ifr.ifr_name, argv[2], IFNAMSIZ - 1);
	if (ioctl(fd, SIOCGIFHWADDR, &ifr) < 0)
		return perror("hwaddr"), 1;
	int ifindex = if_nametoindex(argv[2]);
	if (!strcmp(argv[1], "send")) {
		struct ether_addr dst;
		if (!ether_aton_r(argv[3], &dst))
			return 2;
		int count = atoi(argv[4]), iv = atoi(argv[5]);
		struct sockaddr_ll to = {.sll_family = AF_PACKET, .sll_ifindex = ifindex,
					 .sll_halen = 6, .sll_protocol = htons(0x22f0)};
		memcpy(to.sll_addr, &dst, 6);
		unsigned char f[64] = {0};
		memcpy(f, &dst, 6);
		memcpy(f + 6, ifr.ifr_hwaddr.sa_data, 6);
		f[12] = 0x22, f[13] = 0xf0, f[14] = 0xfb;
		memcpy(f + 20, "LAT!", 4);
		uint64_t next = now();
		for (int i = 0; i < count; i++) {
			next += (uint64_t)iv * 1000;
			struct timespec ts = {next / 1000000000ull, next % 1000000000ull};
			clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL);
			uint64_t t = now();
			memcpy(f + 24, &i, 4);
			memcpy(f + 28, &t, 8);
			if (sendto(fd, f, sizeof(f), 0, (struct sockaddr *)&to, sizeof(to)) < 0)
				fprintf(stderr, "sendto %d: %s\n", i, strerror(errno));
		}
		return 0;
	}
	/* recv */
	struct sockaddr_ll me = {.sll_family = AF_PACKET, .sll_ifindex = ifindex, .sll_protocol = htons(0x22f0)};
	if (bind(fd, (struct sockaddr *)&me, sizeof(me)))
		return perror("bind"), 1;
	puts("ready");
	fflush(stdout);
	struct timeval tv = {0, 200000};
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	uint64_t end = now() + atoll(argv[3]) * 1000000000ull;
	static uint64_t lat[200000];
	int n = 0, maxseq = -1;
	unsigned char f[2048];
	while (now() < end && n < 200000) {
		ssize_t r = recv(fd, f, sizeof(f), 0);
		uint64_t t = now();
		if (r < 36 || memcmp(f + 20, "LAT!", 4))
			continue;
		int seq;
		uint64_t s;
		memcpy(&seq, f + 24, 4);
		memcpy(&s, f + 28, 8);
		lat[n++] = t - s;
		if (seq > maxseq)
			maxseq = seq;
	}
	FILE *o = fopen(argv[4], "w");
	qsort(lat, n, sizeof(lat[0]), cmp);
	fprintf(o, "received %d highest_seq %d\n", n, maxseq);
	if (n)
		fprintf(o, "p50_us %.1f p90_us %.1f p99_us %.1f max_us %.1f\n", lat[n / 2] / 1e3,
			lat[n * 9 / 10] / 1e3, lat[n * 99 / 100] / 1e3, lat[n - 1] / 1e3);
	fclose(o);
	return 0;
}
