// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cbs_qdisc.c - the class A credit-based shaper's idle slope through the
// cbs qdisc, over rtnetlink (see cbs_qdisc.h).

#include "cbs_qdisc.h"

#include <errno.h>
#include <linux/netlink.h>
#include <linux/pkt_sched.h>
#include <linux/rtnetlink.h>
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

// A reply is due at once, and the control loop must not wait long for one.
#define REPLY_TIMEOUT_US 200000

struct request {
	struct nlmsghdr n;
	struct tcmsg t;
	// TCA_KIND "cbs", TCA_OPTIONS and TCA_CBS_PARMS in it
	char attrs[RTA_SPACE(4) + RTA_SPACE(0) + RTA_SPACE(sizeof(struct tc_cbs_qopt))];
};

bool cbs_qdisc_parse_parent(const char *text, uint32_t *parent)
{
	unsigned maj, min;
	char trailing;
	if (sscanf(text, "%x:%x%c", &maj, &min, &trailing) != 2 || maj == 0u || maj > 0xFFFFu || min > 0xFFFFu) {
		return false;
	}
	*parent = maj << 16 | min;
	return true;
}

// Appends an attribute to the request; returns it
static struct rtattr *put_attr(struct request *r, unsigned short type, const void *data, size_t len)
{
	struct rtattr *a = (struct rtattr *)((char *)&r->n + NLMSG_ALIGN(r->n.nlmsg_len));
	a->rta_type = type;
	a->rta_len = (unsigned short)RTA_LENGTH(len);
	if (len != 0u) {
		memcpy(RTA_DATA(a), data, len);
	}
	r->n.nlmsg_len = NLMSG_ALIGN(r->n.nlmsg_len) + RTA_SPACE(len);
	return a;
}

static int send_request(struct cbs_qdisc *q, struct request *r)
{
	struct sockaddr_nl kernel = {.nl_family = AF_NETLINK};
	r->n.nlmsg_seq = ++q->seq;
	if (sendto(q->fd, &r->n, r->n.nlmsg_len, 0, (struct sockaddr *)&kernel, sizeof kernel) < 0) {
		return -errno;
	}
	return 0;
}

// The parameters of a dumped qdisc that is the cbs at q's parent into *parms:
// true; false for any other message
static bool cbs_parms_of(const struct cbs_qdisc *q, struct nlmsghdr *h, struct tc_cbs_qopt *parms)
{
	if (h->nlmsg_type != RTM_NEWQDISC || h->nlmsg_len < NLMSG_LENGTH(sizeof(struct tcmsg))) {
		return false;
	}
	struct tcmsg *t = NLMSG_DATA(h);
	if (t->tcm_ifindex != q->ifindex || t->tcm_parent != q->parent) {
		return false;
	}
	bool is_cbs = false, has_parms = false;
	int len = (int)(h->nlmsg_len - NLMSG_LENGTH(sizeof *t));
	for (struct rtattr *a = (struct rtattr *)((char *)t + NLMSG_ALIGN(sizeof *t)); RTA_OK(a, len);
	     a = RTA_NEXT(a, len)) {
		if (a->rta_type == TCA_KIND) {
			is_cbs = RTA_PAYLOAD(a) == 4u && memcmp(RTA_DATA(a), "cbs", 4) == 0;
		} else if ((a->rta_type & NLA_TYPE_MASK) == TCA_OPTIONS) {
			int olen = (int)RTA_PAYLOAD(a);
			for (struct rtattr *o = RTA_DATA(a); RTA_OK(o, olen); o = RTA_NEXT(o, olen)) {
				if (o->rta_type == TCA_CBS_PARMS && RTA_PAYLOAD(o) >= sizeof(struct tc_cbs_qopt)) {
					memcpy(parms, RTA_DATA(o), sizeof *parms);
					has_parms = true;
				}
			}
		}
	}
	return is_cbs && has_parms;
}

// Reads the replies to the last request up to the dump's end or the ack.
// A dump's cbs at q's parent fills *parms and sets *found (when parms is not
// NULL). Returns 0, or the negative errno the kernel or the socket gave.
static int receive(struct cbs_qdisc *q, struct tc_cbs_qopt *parms, bool *found)
{
	char buf[8192] __attribute__((aligned(NLMSG_ALIGNTO)));
	for (;;) {
		ssize_t got = recv(q->fd, buf, sizeof buf, 0);
		if (got < 0) {
			return errno == EAGAIN ? -ETIMEDOUT : -errno;
		}
		int len = (int)got;
		for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, len); h = NLMSG_NEXT(h, len)) {
			if (h->nlmsg_seq != q->seq) {
				continue;
			}
			if (h->nlmsg_type == NLMSG_DONE) {
				return 0;
			}
			if (h->nlmsg_type == NLMSG_ERROR) {
				return ((struct nlmsgerr *)NLMSG_DATA(h))->error;   // 0: the ack
			}
			if (parms != NULL && cbs_parms_of(q, h, parms)) {
				*found = true;
			}
		}
	}
}

int cbs_qdisc_open(struct cbs_qdisc *q, const char *ifname, uint32_t parent)
{
	*q = (struct cbs_qdisc){.fd = -1, .parent = parent};
	q->ifindex = (int)if_nametoindex(ifname);
	if (q->ifindex == 0) {
		return -ENODEV;
	}
	q->fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_ROUTE);
	if (q->fd < 0) {
		return -errno;
	}
	struct timeval timeout = {0, REPLY_TIMEOUT_US};
	(void)setsockopt(q->fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
	struct request r = {
		.n = {.nlmsg_len = NLMSG_LENGTH(sizeof(struct tcmsg)), .nlmsg_type = RTM_GETQDISC,
		      .nlmsg_flags = NLM_F_REQUEST | NLM_F_DUMP},
		.t = {.tcm_family = AF_UNSPEC, .tcm_ifindex = q->ifindex},
	};
	struct tc_cbs_qopt parms;
	bool found = false;
	int err = send_request(q, &r);
	if (err == 0) {
		err = receive(q, &parms, &found);
	}
	if (err == 0 && !found) {
		err = -ENOENT;
	}
	if (err != 0) {
		cbs_qdisc_close(q);
		return err;
	}
	q->offload = parms.offload;
	q->idle_bps = parms.idleslope > 0 ? (uint32_t)parms.idleslope * 1000u : 0u;
	return 0;
}

int cbs_qdisc_set(struct cbs_qdisc *q, uint32_t idle_bps, uint32_t link_bps)
{
	const int64_t link_kbps = link_bps / 1000u;
	if (q->fd < 0 || link_kbps == 0) {
		return -EINVAL;
	}
	// rounded up, so the shaper never passes less than SRP admitted
	const int64_t idle_kbps = ((int64_t)idle_bps + 999) / 1000;
	const int64_t send_kbps = idle_kbps - link_kbps;
	// IEEE 802.1Q-2018 Annex L, in octets: hiCredit = maxInterferenceSize x
	// idleSlope / portTransmitRate, rounded up; loCredit = maxFrameSize x
	// sendSlope / portTransmitRate, rounded down (sendSlope is negative); both
	// sizes MAX_FRAME_OCTETS. Only a software cbs uses the credits: the CPSW
	// runs its own.
	struct tc_cbs_qopt parms = {
		.offload = q->offload,
		.hicredit = (int32_t)((MAX_FRAME_OCTETS * idle_kbps + link_kbps - 1) / link_kbps),
		.locredit = (int32_t)-((MAX_FRAME_OCTETS * -send_kbps + link_kbps - 1) / link_kbps),
		.idleslope = (int32_t)idle_kbps,
		.sendslope = (int32_t)send_kbps,
	};
	// "tc qdisc change dev IF parent MAJ:MIN cbs ...": no NLM_F_CREATE, so
	// only the qdisc already there changes
	struct request r = {
		.n = {.nlmsg_len = NLMSG_LENGTH(sizeof(struct tcmsg)), .nlmsg_type = RTM_NEWQDISC,
		      .nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK},
		.t = {.tcm_family = AF_UNSPEC, .tcm_ifindex = q->ifindex, .tcm_parent = q->parent},
	};
	(void)put_attr(&r, TCA_KIND, "cbs", 4);
	struct rtattr *options = put_attr(&r, TCA_OPTIONS | NLA_F_NESTED, NULL, 0);
	(void)put_attr(&r, TCA_CBS_PARMS, &parms, sizeof parms);
	options->rta_len = (unsigned short)((char *)&r.n + r.n.nlmsg_len - (char *)options);
	int err = send_request(q, &r);
	return err != 0 ? err : receive(q, NULL, NULL);
}

void cbs_qdisc_close(struct cbs_qdisc *q)
{
	if (q->fd >= 0) {
		close(q->fd);
	}
	q->fd = -1;
}
