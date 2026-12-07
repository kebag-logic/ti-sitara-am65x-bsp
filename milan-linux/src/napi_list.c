// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// napi_list.c - milan-napi: which NAPI serves each queue of an interface, and
// which kernel thread runs it, from the netdev generic netlink family
// (NETDEV_CMD_QUEUE_GET, NETDEV_CMD_NAPI_GET; Documentation/netlink/specs/
// netdev.yaml). One line per queue, in the kernel's queue order:
//
//   rx 2 napi 8203 pid 512
//   tx 1 napi 8197 pid 509
//   tx 3 napi 0 pid 0
//
// pid 0: the NAPI is not threaded (echo 1 > /sys/class/net/IF/threaded).
// napi 0 pid 0: the queue names no NAPI (a TX channel's NAPI without an ID,
// the kernel before the TX NAPI ID patch, or a queue between its stop and
// start); the line is printed so that a reader can tell such a queue from a
// resolved one. Each NAPI is asked for by its ID: the NAPI dump would want the
// device's NAPI list sorted by ID, which a per-queue restart (AF_XDP, ethtool
// -L) leaves it not. avb-irq.sh gives each thread its queue's place and
// priority from these lines only, never from a thread's name.
//
// usage: milan-napi IFACE

#define _GNU_SOURCE
#include <errno.h>
#include <linux/genetlink.h>
#include <linux/netdev.h>
#include <linux/netlink.h>
#include <net/if.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#define BUF 65536
#define MAX_QUEUES 256

struct req {
	struct nlmsghdr n;
	struct genlmsghdr g;
	char attrs[64];
};

static int put_attr(struct req *r, uint16_t type, const void *data, uint16_t len)
{
	struct nlattr *a = (struct nlattr *)((char *)r + NLMSG_ALIGN(r->n.nlmsg_len));
	a->nla_type = type;
	a->nla_len = (uint16_t)(NLA_HDRLEN + len);
	memcpy((char *)a + NLA_HDRLEN, data, len);
	r->n.nlmsg_len = NLMSG_ALIGN(r->n.nlmsg_len) + NLA_ALIGN(a->nla_len);
	return 0;
}

// Send one request and hand every attribute set of the replies to fn.
static int talk(int fd, struct req *r, void (*fn)(struct nlattr **tb, void *ctx), void *ctx, unsigned max)
{
	static uint32_t seq;
	r->n.nlmsg_seq = ++seq;
	if (send(fd, r, r->n.nlmsg_len, 0) < 0) {
		return -errno;
	}
	static char buf[BUF];
	for (;;) {
		ssize_t n = recv(fd, buf, sizeof buf, 0);
		if (n < 0) {
			return -errno;
		}
		for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, (size_t)n); h = NLMSG_NEXT(h, n)) {
			if (h->nlmsg_type == NLMSG_DONE) {
				return 0;
			}
			if (h->nlmsg_type == NLMSG_ERROR) {
				const struct nlmsgerr *e = NLMSG_DATA(h);
				return e->error;
			}
			struct nlattr *tb[32] = {0};
			const struct genlmsghdr *g = NLMSG_DATA(h);

			int len = (int)h->nlmsg_len - NLMSG_LENGTH(GENL_HDRLEN);
			for (struct nlattr *a = (struct nlattr *)((char *)g + GENL_HDRLEN);
			     len >= NLA_HDRLEN && a->nla_len >= NLA_HDRLEN && a->nla_len <= len;
			     len -= NLA_ALIGN(a->nla_len), a = (struct nlattr *)((char *)a + NLA_ALIGN(a->nla_len))) {
				unsigned t = a->nla_type & NLA_TYPE_MASK;
				if (t < max && t < 32) {
					tb[t] = a;
				}
			}
			fn(tb, ctx);
			// a dump runs to NLMSG_DONE (its parts need not carry NLM_F_MULTI)
			if (!(r->n.nlmsg_flags & NLM_F_DUMP) && !(h->nlmsg_flags & NLM_F_MULTI)) {
				return 0;
			}
		}
	}
}

static uint32_t u32_of(const struct nlattr *a)
{
	uint32_t v = 0;
	memcpy(&v, (const char *)a + NLA_HDRLEN, sizeof v);
	return v;
}

static void family_id(struct nlattr **tb, void *ctx)
{
	if (tb[CTRL_ATTR_FAMILY_ID] != NULL) {
		uint16_t v;
		memcpy(&v, (const char *)tb[CTRL_ATTR_FAMILY_ID] + NLA_HDRLEN, sizeof v);
		*(uint16_t *)ctx = v;
	}
}

struct queue {
	uint32_t type, id, napi;
};
static struct queue queues[MAX_QUEUES];
static unsigned n_queues;
static int too_many;

static void queue_one(struct nlattr **tb, void *ctx)
{
	(void)ctx;
	if (tb[NETDEV_A_QUEUE_ID] == NULL || tb[NETDEV_A_QUEUE_TYPE] == NULL) {
		return;
	}
	if (n_queues >= MAX_QUEUES) {
		too_many = 1;
		return;
	}
	queues[n_queues].type = u32_of(tb[NETDEV_A_QUEUE_TYPE]);
	queues[n_queues].id = u32_of(tb[NETDEV_A_QUEUE_ID]);
	queues[n_queues].napi = tb[NETDEV_A_QUEUE_NAPI_ID] != NULL ? u32_of(tb[NETDEV_A_QUEUE_NAPI_ID]) : 0u;
	n_queues++;
}

static void napi_pid(struct nlattr **tb, void *ctx)
{
	if (tb[NETDEV_A_NAPI_PID] != NULL) {
		*(uint32_t *)ctx = u32_of(tb[NETDEV_A_NAPI_PID]);
	}
}

int main(int argc, char **argv)
{
	if (argc != 2) {
		fprintf(stderr, "usage: milan-napi IFACE\n");
		return 2;
	}
	uint32_t ifindex = if_nametoindex(argv[1]);
	if (ifindex == 0) {
		fprintf(stderr, "milan-napi: %s: %s\n", argv[1], strerror(errno));
		return 1;
	}
	int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_GENERIC);
	if (fd < 0) {
		fprintf(stderr, "milan-napi: netlink: %s\n", strerror(errno));
		return 1;
	}
	struct req r;
	memset(&r, 0, sizeof r);
	r.n.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
	r.n.nlmsg_type = GENL_ID_CTRL;
	r.n.nlmsg_flags = NLM_F_REQUEST;
	r.g.cmd = CTRL_CMD_GETFAMILY;
	r.g.version = 1;
	put_attr(&r, CTRL_ATTR_FAMILY_NAME, NETDEV_FAMILY_NAME, sizeof NETDEV_FAMILY_NAME);
	uint16_t family = 0;
	int rc = talk(fd, &r, family_id, &family, CTRL_ATTR_MAX + 1);
	if (rc != 0 || family == 0) {
		fprintf(stderr, "milan-napi: no netdev netlink family: %s\n", strerror(rc ? -rc : ENOENT));
		return 1;
	}

	memset(&r, 0, sizeof r);
	r.n.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
	r.n.nlmsg_type = family;
	r.n.nlmsg_flags = NLM_F_REQUEST | NLM_F_DUMP;
	r.g.cmd = NETDEV_CMD_QUEUE_GET;
	r.g.version = NETDEV_FAMILY_VERSION;
	put_attr(&r, NETDEV_A_QUEUE_IFINDEX, &ifindex, sizeof ifindex);
	rc = talk(fd, &r, queue_one, NULL, NETDEV_A_QUEUE_MAX + 1);
	if (rc != 0) {
		fprintf(stderr, "milan-napi: QUEUE_GET: %s\n", strerror(-rc));
		return 1;
	}
	if (too_many) {
		fprintf(stderr, "milan-napi: %s: more than %d queues\n", argv[1], MAX_QUEUES);
		return 1;
	}

	for (unsigned i = 0; i < n_queues; ++i) {
		uint32_t pid = 0;
		if (queues[i].napi != 0) {
			memset(&r, 0, sizeof r);
			r.n.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
			r.n.nlmsg_type = family;
			r.n.nlmsg_flags = NLM_F_REQUEST;
			r.g.cmd = NETDEV_CMD_NAPI_GET;
			r.g.version = NETDEV_FAMILY_VERSION;
			put_attr(&r, NETDEV_A_NAPI_ID, &queues[i].napi, sizeof queues[i].napi);
			rc = talk(fd, &r, napi_pid, &pid, NETDEV_A_NAPI_MAX + 1);
			// gone since the queue named it (a restart): unresolved, as no NAPI
			if (rc == -ENOENT) {
				queues[i].napi = 0;
				pid = 0;
			} else if (rc != 0) {
				fprintf(stderr, "milan-napi: NAPI_GET %u: %s\n", queues[i].napi, strerror(-rc));
				return 1;
			}
		}
		printf("%s %u napi %u pid %u\n", queues[i].type == NETDEV_QUEUE_TYPE_TX ? "tx" : "rx", queues[i].id,
		       queues[i].napi, pid);
	}
	close(fd);
	return 0;
}
