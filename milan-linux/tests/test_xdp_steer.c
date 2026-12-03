// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_xdp_steer.c - the AF_XDP steering program of xsk.c, loaded by
// xsk_rx_open on a veth with several receive queues and run by the kernel.
//
//   matrix IF QUEUE NQUEUES   BPF_PROG_TEST_RUN of every frame of a set on
//                             every queue 0..NQUEUES-1: only a Stream Data PDU
//                             (untagged or behind one 802.1Q tag) on QUEUE
//                             goes to the socket; every other frame, and
//                             every frame on another queue, is XDP_PASS. The
//                             socket map holds QUEUE's socket only. Prints
//                             the program's mean run time per frame class.
//   hold IF QUEUE MS          the RX socket open for MS ms, drained: one line
//                             per (source MAC's last byte, AVTP subtype,
//                             tagged) with the frames it received.
//   tso-off IF                TCP segmentation offload off (ETHTOOL_STSO):
//                             veth runs native XDP only for frames it may
//                             aggregate, which a sender without TSO sends.
//
// Needs CAP_BPF and CAP_NET_ADMIN: run-netns-xdp.sh runs it as root in a
// private network namespace. It includes xsk.c to reach its struct xsk.

#include "../src/xsk.c"

#include <linux/ethtool.h>
#include <linux/sockios.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <time.h>

static int failures;

static void check(const char *what, bool ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

#define AVTP 0x22F0u
#define AAF 0x02u

struct frame {
	uint8_t b[64];
	size_t len;
	char name[48];
};

static size_t put_eth(uint8_t *b, unsigned tags, uint8_t pcp, uint16_t type)
{
	static const uint8_t dst[6] = {0x91, 0xE0, 0xF0, 0x00, 0x9C, 0x09};
	static const uint8_t src[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0x10};
	memcpy(b, dst, 6);
	memcpy(b + 6, src, 6);
	size_t o = 12;
	for (unsigned t = 0; t < tags; ++t) {
		b[o] = 0x81;
		b[o + 1] = 0x00;
		b[o + 2] = (uint8_t)(pcp << 5);
		b[o + 3] = 2;           // VID 2
		o += 4;
	}
	b[o] = (uint8_t)(type >> 8);
	b[o + 1] = (uint8_t)type;
	return o + 2;
}

// Every AVTP subtype byte untagged and behind one tag of PCP 3, 2 and 0; two
// tags; an 802.1ad outer tag; the other protocols the port carries; frames too
// short to hold a subtype, and the shortest that does.
#define FRAMES 1040u                    // 4 x 256 AVTP subtypes and 14 others

static unsigned build(struct frame *f)
{
	unsigned n = 0;
	static const struct {
		unsigned tags;
		uint8_t pcp;
	} shapes[] = {{0, 0}, {1, 3}, {1, 2}, {1, 0}};
	for (unsigned s = 0; s < sizeof shapes / sizeof shapes[0]; ++s) {
		for (unsigned sub = 0; sub < 256u; ++sub, ++n) {
			memset(&f[n], 0, sizeof f[n]);
			size_t o = put_eth(f[n].b, shapes[s].tags, shapes[s].pcp, AVTP);
			f[n].b[o] = (uint8_t)sub;
			f[n].len = 60;
			snprintf(f[n].name, sizeof f[n].name, "AVTP 0x%02x tags %u PCP %u", sub, shapes[s].tags,
				 shapes[s].pcp);
		}
	}
	// AAF behind two 802.1Q tags, and behind an 802.1ad tag: not the program's
	memset(&f[n], 0, sizeof f[n]);
	f[n].b[put_eth(f[n].b, 2, 3, AVTP)] = AAF;
	f[n].len = 60;
	snprintf(f[n].name, sizeof f[n].name, "AAF behind two 802.1Q tags");
	n++;
	memset(&f[n], 0, sizeof f[n]);
	size_t o = put_eth(f[n].b, 1, 3, AVTP);
	f[n].b[12] = 0x88;
	f[n].b[13] = 0xA8;
	f[n].b[o] = AAF;
	f[n].len = 60;
	snprintf(f[n].name, sizeof f[n].name, "AAF behind an 802.1ad tag");
	n++;
	static const uint16_t others[] = {0x88F7, 0x22EA, 0x88F5, 0x0800, 0x0806, 0x86DD};
	for (unsigned k = 0; k < sizeof others / sizeof others[0]; ++k, ++n) {
		memset(&f[n], 0, sizeof f[n]);
		f[n].b[put_eth(f[n].b, 0, 0, others[k])] = AAF;
		f[n].len = 60;
		snprintf(f[n].name, sizeof f[n].name, "EtherType 0x%04x", others[k]);
	}
	for (size_t len = ETH_HLEN; len <= 19u; ++len, ++n) {
		memset(&f[n], 0, sizeof f[n]);
		f[n].b[put_eth(f[n].b, 0, 0, AVTP)] = AAF;
		f[n].len = len;
		snprintf(f[n].name, sizeof f[n].name, "untagged AAF cut at %zu bytes", len);
	}
	return n;
}

// The program's contract: the socket's queue, and an AAF PDU there.
static bool to_socket(const struct frame *f, unsigned q, unsigned queue)
{
	if (q != queue || f->len < 19u) {
		return false;
	}
	unsigned type = (unsigned)f->b[12] << 8 | f->b[13];
	if (type == AVTP) {
		return (f->b[14] & 0x80) == 0;
	}
	return type == 0x8100u && ((unsigned)f->b[16] << 8 | f->b[17]) == AVTP && (f->b[18] & 0x80) == 0;
}

static int run(int prog, unsigned ifindex, unsigned q, const struct frame *f, uint32_t repeat, uint32_t *retval,
	       uint32_t *ns)
{
	struct xdp_md md = {.data_end = (uint32_t)f->len, .ingress_ifindex = ifindex, .rx_queue_index = q};
	union bpf_attr a;
	memset(&a, 0, sizeof a);
	a.test.prog_fd = (uint32_t)prog;
	a.test.data_in = (uint64_t)(uintptr_t)f->b;
	a.test.data_size_in = (uint32_t)f->len;
	a.test.ctx_in = (uint64_t)(uintptr_t)&md;
	a.test.ctx_size_in = sizeof md;
	a.test.repeat = repeat;
	if (sys_bpf(BPF_PROG_TEST_RUN, &a) != 0) {
		return -1;
	}
	*retval = a.test.retval;
	*ns = a.test.duration;
	return 0;
}

// The fastest of five mean run times over `repeat` runs.
static uint32_t timing(int prog, unsigned ifindex, unsigned q, const struct frame *f)
{
	uint32_t best = UINT32_MAX;
	for (unsigned k = 0; k < 5u; ++k) {
		uint32_t rv, ns;
		if (run(prog, ifindex, q, f, 1000000u, &rv, &ns) == 0 && ns < best) {
			best = ns;
		}
	}
	return best;
}

static int matrix(const char *ifname, unsigned queue, unsigned nqueues)
{
	const char *step = "";
	struct xsk *x = xsk_rx_open(ifname, queue, &step);
	if (x == NULL) {
		fprintf(stderr, "xsk_rx_open %s queue %u: %s: %s\n", ifname, queue, step, strerror(errno));
		return 2;
	}
	unsigned ifindex = if_nametoindex(ifname);
	char detail[160];

	struct bpf_map_info info;
	memset(&info, 0, sizeof info);
	union bpf_attr a;
	memset(&a, 0, sizeof a);
	a.info.bpf_fd = (uint32_t)x->map_fd;
	a.info.info_len = sizeof info;
	a.info.info = (uint64_t)(uintptr_t)&info;
	bool got = sys_bpf(BPF_OBJ_GET_INFO_BY_FD, &a) == 0;
	snprintf(detail, sizeof detail, "max_entries %u", got ? info.max_entries : 0u);
	check("the socket map holds one socket, the AVB queue's: no other queue can be redirected", got &&
	      info.max_entries == 1u, detail);

	static struct frame f[FRAMES];
	unsigned n = build(f);
	unsigned wrong = 0, runs = 0, redirected = 0;
	for (unsigned q = 0; q < nqueues; ++q) {
		for (unsigned k = 0; k < n; ++k) {
			uint32_t rv = 0, ns = 0;
			if (run(x->prog_fd, ifindex, q, &f[k], 1, &rv, &ns) != 0) {
				printf("  test run of %s on queue %u: %s\n", f[k].name, q, strerror(errno));
				wrong++;
				continue;
			}
			runs++;
			uint32_t want = to_socket(&f[k], q, queue) ? XDP_REDIRECT : XDP_PASS;
			redirected += rv == XDP_REDIRECT;
			if (rv != want) {
				if (wrong < 10u) {
					printf("  %s on queue %u: verdict %u, want %u\n", f[k].name, q, rv, want);
				}
				wrong++;
			}
		}
	}
	snprintf(detail, sizeof detail, "%u runs (%u frames x %u queues), %u to the socket, %u wrong", runs, n,
		 nqueues, redirected, wrong);
	check("XDP_REDIRECT only for Stream Data (AAF+CRF) on the AVB queue; ADP, AECP, ACMP and every other frame XDP_PASS on "
	      "every queue", wrong == 0 && runs == n * nqueues, detail);

	// mean run times: the class A frame on its queue, AVDECC on the
	// best-effort queue and on the AVB queue
	struct frame aaf, adp;
	memset(&aaf, 0, sizeof aaf);
	aaf.b[put_eth(aaf.b, 1, 3, AVTP)] = AAF;
	aaf.len = 60;
	memset(&adp, 0, sizeof adp);
	adp.b[put_eth(adp.b, 0, 0, AVTP)] = 0xFA;
	adp.len = 60;
	unsigned best_effort = queue == 0u ? 1u : 0u;
	printf("timing aaf_avb_queue_ns=%u adp_best_effort_queue_ns=%u adp_avb_queue_ns=%u\n",
	       timing(x->prog_fd, ifindex, queue, &aaf), timing(x->prog_fd, ifindex, best_effort, &adp),
	       timing(x->prog_fd, ifindex, queue, &adp));
	xsk_close(x);
	return failures == 0 ? 0 : 1;
}

static int hold(const char *ifname, unsigned queue, unsigned ms)
{
	const char *step = "";
	struct xsk *x = xsk_rx_open(ifname, queue, &step);
	if (x == NULL) {
		fprintf(stderr, "xsk_rx_open %s queue %u: %s: %s\n", ifname, queue, step, strerror(errno));
		return 2;
	}
	printf("ready %s\n", xsk_zero_copy(x) ? "zero-copy" : "copy");
	fflush(stdout);
	static unsigned counts[256][256][2];
	struct timespec t0, t;
	clock_gettime(CLOCK_MONOTONIC, &t0);
	do {
		const uint8_t *fr[64];
		size_t len[64];
		unsigned got = xsk_rx_peek(x, fr, len, 64);
		for (unsigned k = 0; k < got; ++k) {
			if (len[k] < 19u) {
				continue;
			}
			bool tagged = fr[k][12] == 0x81 && fr[k][13] == 0x00;
			counts[fr[k][11]][fr[k][tagged ? 18 : 14]][tagged]++;
		}
		xsk_rx_release(x, got);
		if (got == 0u) {
			struct timespec nap = {0, 200000};
			nanosleep(&nap, NULL);
		}
		clock_gettime(CLOCK_MONOTONIC, &t);
	} while ((t.tv_sec - t0.tv_sec) * 1000 + (t.tv_nsec - t0.tv_nsec) / 1000000 < (long)ms);
	for (unsigned s = 0; s < 256u; ++s) {
		for (unsigned sub = 0; sub < 256u; ++sub) {
			for (unsigned tg = 0; tg < 2u; ++tg) {
				if (counts[s][sub][tg] != 0u) {
					printf("xsk src=%u subtype=%u tagged=%u frames=%u\n", s, sub, tg, counts[s][sub][tg]);
				}
			}
		}
	}
	printf("drops %llu\n", (unsigned long long)xsk_rx_drops(x));
	xsk_close(x);
	return 0;
}

static int tso_off(const char *ifname)
{
	struct ethtool_value v = {.cmd = ETHTOOL_STSO, .data = 0};
	struct ifreq ifr;
	memset(&ifr, 0, sizeof ifr);
	snprintf(ifr.ifr_name, sizeof ifr.ifr_name, "%s", ifname);
	ifr.ifr_data = (void *)&v;
	int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	int rc = fd < 0 ? -1 : ioctl(fd, SIOCETHTOOL, &ifr);
	if (rc != 0) {
		fprintf(stderr, "ETHTOOL_STSO %s: %s\n", ifname, strerror(errno));
	}
	if (fd >= 0) {
		close(fd);
	}
	return rc == 0 ? 0 : 2;
}

int main(int argc, char **argv)
{
	if (argc == 5 && strcmp(argv[1], "matrix") == 0) {
		return matrix(argv[2], (unsigned)atoi(argv[3]), (unsigned)atoi(argv[4]));
	}
	if (argc == 5 && strcmp(argv[1], "hold") == 0) {
		return hold(argv[2], (unsigned)atoi(argv[3]), (unsigned)atoi(argv[4]));
	}
	if (argc == 3 && strcmp(argv[1], "tso-off") == 0) {
		return tso_off(argv[2]);
	}
	fprintf(stderr, "usage: %s matrix IF QUEUE NQUEUES | hold IF QUEUE MS | tso-off IF\n", argv[0]);
	return 2;
}
