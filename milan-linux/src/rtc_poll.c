// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// rtc_poll.c - run-to-completion polling of the AVB interface (rtc_poll.h).

#define _GNU_SOURCE
#include "rtc_poll.h"
#include "xsk.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/ethtool.h>
#include <linux/genetlink.h>
#include <linux/io_uring.h>
#include <linux/netlink.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <sched.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

// The uapi this needs from kernels newer than some toolchains' headers
// (linux/netdev.h, linux/io_uring.h of 6.13 and later), by value.
#define NL_NETDEV_CMD_QUEUE_GET 10
#define NL_NETDEV_CMD_NAPI_GET 11
#define NL_NETDEV_CMD_NAPI_SET 14
#define NL_NETDEV_A_QUEUE_ID 1
#define NL_NETDEV_A_QUEUE_IFINDEX 2
#define NL_NETDEV_A_QUEUE_TYPE 3
#define NL_NETDEV_A_QUEUE_NAPI_ID 4
#define NL_NETDEV_QUEUE_TYPE_TX 1
#define NL_NETDEV_A_NAPI_ID 2
#define NL_NETDEV_A_NAPI_PID 4
#define NL_NETDEV_A_NAPI_DEFER_HARD_IRQS 5
#define NL_NETDEV_A_NAPI_GRO_FLUSH_TIMEOUT 6
#define NL_NETDEV_FAMILY_VERSION 1
#define IOU_REGISTER_NAPI 27
#define IOU_UNREGISTER_NAPI 28
#define IOU_NAPI_REGISTER_OP 0
#define IOU_NAPI_STATIC_ADD_ID 1
#define IOU_NAPI_TRACKING_STATIC 1
struct iou_napi {
	uint32_t busy_poll_to;
	uint8_t prefer_busy_poll;
	uint8_t opcode;
	uint8_t pad[2];
	uint32_t op_param;
	uint32_t resv;
};

#define POLL_PRIO 2             // the loop: below every other real-time thread on its core
#define HK_PRIO 3               // rcuc/N, ktimers/N, irq_work/N on the core: above the loop
#define DEFER_IRQS 2u
#define HOLDOFF_NS 50000u       // gro_flush_timeout: the loop's absence before the NAPI thread takes over
#define SQ_IDLE_MS (1u << 30)   // the SQPOLL thread's idle before it sleeps (12 days; the tick wakes it)
#define FLAG_NAME "combined-napi"
#define MAP_PARAM "/sys/module/ti_am65_cpsw_nuss/parameters/combined_napi_flows"
#define MAX_IDS (2 * RTC_POLL_MAX_Q)
#define DEBUGFS "/sys/kernel/debug"
#define FS_KNOB DEBUGFS "/sched/fair_server/cpu%d/%s"
#define FS_RUNTIME_NS 20000u    // the fair server on the loop's core: 20 us ...
#define FS_PERIOD_NS 1000000u   // ... per 1 ms (2%, as against 50 ms per 1 s)

struct order {
	const struct rtc_poll_queues *q;
	const int *flow_of_tx;
	uint32_t *ids;
	unsigned n, max;
	bool rx_taken[RTC_POLL_MAX_Q];
};

static void order_add(struct order *o, uint32_t id)
{
	if (id == 0u || o->n >= o->max) {
		return;
	}
	for (unsigned i = 0; i < o->n; ++i) {
		if (o->ids[i] == id) {
			return;
		}
	}
	o->ids[o->n++] = id;
}

static void order_rx(struct order *o, int f)
{
	if (f < 0 || (unsigned)f >= o->q->n_rx || (unsigned)f >= RTC_POLL_MAX_Q || o->rx_taken[f]) {
		return;
	}
	order_add(o, o->q->rx[f]);
	o->rx_taken[f] = true;
}

// a TX channel: the RX flow serving it, or its own NAPI
static void order_tx(struct order *o, int t)
{
	if (t < 0 || (unsigned)t >= o->q->n_tx || (unsigned)t >= RTC_POLL_MAX_Q) {
		return;
	}
	int f = o->flow_of_tx != NULL ? o->flow_of_tx[t] : -1;
	if (f >= 0 && (unsigned)f < o->q->n_rx && (unsigned)f < RTC_POLL_MAX_Q) {
		order_add(o, o->q->rx[f]);
		o->rx_taken[f] = true;
	} else {
		order_add(o, o->q->tx[t]);
	}
}

unsigned rtc_poll_order(const struct rtc_poll_queues *q, const int *flow_of_tx, int xsk_tx, int xsk_rx,
			bool class_a_only, uint32_t *ids, unsigned max)
{
	struct order o = {.q = q, .flow_of_tx = flow_of_tx, .ids = ids, .max = max};
	order_tx(&o, xsk_tx);
	order_rx(&o, xsk_rx);
	if (!class_a_only) {
		for (int t = (int)q->n_tx - 1; t >= 0; --t) {
			order_tx(&o, t);
		}
		for (int f = (int)q->n_rx - 1; f >= 0; --f) {
			order_rx(&o, f);
		}
	}
	return o.n;
}

// ---- the state everything is put back from ----

struct moved {                  // a NAPI thread moved off the core
	pid_t pid;
	char comm[20];
	cpu_set_t was;
};
struct hk {                     // a housekeeping thread raised above the loop
	pid_t pid;
	char comm[20];
	int policy, prio;
};
struct napi_was {
	uint32_t id;
	uint32_t defer;
	uint64_t gro;
};

static struct {
	bool on;
	struct rtc_poll_cfg cfg;
	unsigned ifindex;
	int nl;                 // generic netlink socket
	uint16_t family;
	int ring;               // the io_uring, -1 for none
	volatile uint32_t *sq_flags;
	void *sq_map;
	size_t sq_map_len;
	pid_t sqp_tid;
	uint32_t ids[MAX_IDS];
	unsigned n_ids;
	struct napi_was napi[MAX_IDS];
	unsigned n_napi;
	struct moved moved[MAX_IDS];
	unsigned n_moved;
	struct hk hk[3];
	unsigned n_hk;
	int flag_bit;           // the combined-napi bit, -1 when the driver has none
	bool flag_set;          // set by this, to clear at stop
	char map_was[64];       // combined_napi_flows as found, "" when not changed
	char fs_runtime_was[24], fs_period_was[24];
	bool fs_set;            // the fair server narrowed, to put back at stop
	bool fs_mounted;        // debugfs mounted by this, to unmount at stop
	unsigned tick;
	unsigned rebuilds, wakeups;
} S = {.nl = -1, .ring = -1, .flag_bit = -1};

static void say(int level, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void say(int level, const char *fmt, ...)
{
	char buf[512];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(buf, sizeof buf, fmt, ap);
	va_end(ap);
	if (S.cfg.log != NULL) {
		S.cfg.log(level, "rtc-poll: %s", buf);
	} else {
		fprintf(stderr, "rtc-poll: %s\n", buf);
	}
}

// ---- generic netlink (netdev family) ----

struct req {
	struct nlmsghdr n;
	struct genlmsghdr g;
	char attrs[64];
};

static void put_attr(struct req *r, uint16_t type, const void *data, uint16_t len)
{
	struct nlattr *a = (struct nlattr *)((char *)r + NLMSG_ALIGN(r->n.nlmsg_len));
	a->nla_type = type;
	a->nla_len = (uint16_t)(NLA_HDRLEN + len);
	memcpy((char *)a + NLA_HDRLEN, data, len);
	r->n.nlmsg_len = NLMSG_ALIGN(r->n.nlmsg_len) + NLA_ALIGN(a->nla_len);
}

static void req_init(struct req *r, uint16_t type, uint8_t cmd, uint16_t flags)
{
	memset(r, 0, sizeof *r);
	r->n.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
	r->n.nlmsg_type = type;
	r->n.nlmsg_flags = (uint16_t)(NLM_F_REQUEST | flags);
	r->g.cmd = cmd;
	r->g.version = type == GENL_ID_CTRL ? 1 : NL_NETDEV_FAMILY_VERSION;
}

// One request; every reply's attributes to fn. 0, or -errno (the kernel's).
static int talk(struct req *r, void (*fn)(struct nlattr **tb, void *ctx), void *ctx)
{
	static uint32_t seq;
	static char buf[32768];
	r->n.nlmsg_seq = ++seq;
	if (send(S.nl, r, r->n.nlmsg_len, 0) < 0) {
		return -errno;
	}
	for (;;) {
		ssize_t n = recv(S.nl, buf, sizeof buf, 0);
		if (n < 0) {
			return -errno;
		}
		for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, (size_t)n); h = NLMSG_NEXT(h, n)) {
			if (h->nlmsg_seq != r->n.nlmsg_seq) {
				continue;
			}
			if (h->nlmsg_type == NLMSG_DONE) {
				return 0;
			}
			if (h->nlmsg_type == NLMSG_ERROR) {
				return ((const struct nlmsgerr *)NLMSG_DATA(h))->error;
			}
			struct nlattr *tb[16] = {0};
			int len = (int)h->nlmsg_len - NLMSG_LENGTH(GENL_HDRLEN);
			for (struct nlattr *a = (struct nlattr *)((char *)NLMSG_DATA(h) + GENL_HDRLEN);
			     len >= NLA_HDRLEN && a->nla_len >= NLA_HDRLEN && a->nla_len <= len;
			     len -= NLA_ALIGN(a->nla_len), a = (struct nlattr *)((char *)a + NLA_ALIGN(a->nla_len))) {
				unsigned t = a->nla_type & NLA_TYPE_MASK;
				if (t < 16u) {
					tb[t] = a;
				}
			}
			if (fn != NULL) {
				fn(tb, ctx);
			}
			if (!(r->n.nlmsg_flags & NLM_F_DUMP) && !(r->n.nlmsg_flags & NLM_F_ACK)) {
				return 0;
			}
		}
	}
}

static uint64_t uint_of(const struct nlattr *a)
{
	if (a->nla_len >= NLA_HDRLEN + 8) {
		uint64_t v;
		memcpy(&v, (const char *)a + NLA_HDRLEN, sizeof v);
		return v;
	}
	uint32_t v = 0;
	memcpy(&v, (const char *)a + NLA_HDRLEN, sizeof v);
	return v;
}

static void family_id(struct nlattr **tb, void *ctx)
{
	if (tb[CTRL_ATTR_FAMILY_ID] != NULL) {
		memcpy(ctx, (const char *)tb[CTRL_ATTR_FAMILY_ID] + NLA_HDRLEN, sizeof(uint16_t));
	}
}

static void queue_one(struct nlattr **tb, void *ctx)
{
	struct rtc_poll_queues *q = ctx;
	if (tb[NL_NETDEV_A_QUEUE_ID] == NULL || tb[NL_NETDEV_A_QUEUE_TYPE] == NULL) {
		return;
	}
	uint32_t id = (uint32_t)uint_of(tb[NL_NETDEV_A_QUEUE_ID]);
	uint32_t napi = tb[NL_NETDEV_A_QUEUE_NAPI_ID] != NULL ? (uint32_t)uint_of(tb[NL_NETDEV_A_QUEUE_NAPI_ID]) : 0u;
	if (id >= RTC_POLL_MAX_Q) {
		return;
	}
	if (uint_of(tb[NL_NETDEV_A_QUEUE_TYPE]) == NL_NETDEV_QUEUE_TYPE_TX) {
		q->tx[id] = napi;
		q->n_tx = id + 1 > q->n_tx ? id + 1 : q->n_tx;
	} else {
		q->rx[id] = napi;
		q->n_rx = id + 1 > q->n_rx ? id + 1 : q->n_rx;
	}
}

static int list_queues(struct rtc_poll_queues *q)
{
	struct req r;
	memset(q, 0, sizeof *q);
	req_init(&r, S.family, NL_NETDEV_CMD_QUEUE_GET, NLM_F_DUMP);
	put_attr(&r, NL_NETDEV_A_QUEUE_IFINDEX, &S.ifindex, sizeof S.ifindex);
	return talk(&r, queue_one, q);
}

struct napi_info {
	uint32_t pid, defer;
	uint64_t gro;
};

static void napi_one(struct nlattr **tb, void *ctx)
{
	struct napi_info *i = ctx;
	if (tb[NL_NETDEV_A_NAPI_PID] != NULL) {
		i->pid = (uint32_t)uint_of(tb[NL_NETDEV_A_NAPI_PID]);
	}
	if (tb[NL_NETDEV_A_NAPI_DEFER_HARD_IRQS] != NULL) {
		i->defer = (uint32_t)uint_of(tb[NL_NETDEV_A_NAPI_DEFER_HARD_IRQS]);
	}
	if (tb[NL_NETDEV_A_NAPI_GRO_FLUSH_TIMEOUT] != NULL) {
		i->gro = uint_of(tb[NL_NETDEV_A_NAPI_GRO_FLUSH_TIMEOUT]);
	}
}

static int napi_get(uint32_t id, struct napi_info *i)
{
	struct req r;
	memset(i, 0, sizeof *i);
	req_init(&r, S.family, NL_NETDEV_CMD_NAPI_GET, 0);
	put_attr(&r, NL_NETDEV_A_NAPI_ID, &id, sizeof id);
	return talk(&r, napi_one, i);
}

static int napi_set(uint32_t id, uint32_t defer, uint64_t gro)
{
	struct req r;
	req_init(&r, S.family, NL_NETDEV_CMD_NAPI_SET, NLM_F_ACK);
	put_attr(&r, NL_NETDEV_A_NAPI_ID, &id, sizeof id);
	put_attr(&r, NL_NETDEV_A_NAPI_DEFER_HARD_IRQS, &defer, sizeof defer);
	put_attr(&r, NL_NETDEV_A_NAPI_GRO_FLUSH_TIMEOUT, &gro, sizeof gro);
	return talk(&r, NULL, NULL);
}

// ---- the driver's flag and map ----

static int ethtool(void *cmd)
{
	struct ifreq ifr;
	memset(&ifr, 0, sizeof ifr);
	snprintf(ifr.ifr_name, sizeof ifr.ifr_name, "%s", S.cfg.ifname);
	ifr.ifr_data = cmd;
	int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (fd < 0) {
		return -errno;
	}
	int rc = ioctl(fd, SIOCETHTOOL, &ifr) == 0 ? 0 : -errno;
	close(fd);
	return rc;
}

static int flag_bit(void)
{
	struct {
		struct ethtool_sset_info h;
		uint32_t len;
	} si = {.h = {.cmd = ETHTOOL_GSSET_INFO, .sset_mask = 1ull << ETH_SS_PRIV_FLAGS}};
	if (ethtool(&si) != 0 || !(si.h.sset_mask & (1ull << ETH_SS_PRIV_FLAGS)) || si.len == 0u || si.len > 32u) {
		return -1;
	}
	struct {
		struct ethtool_gstrings h;
		char s[32][ETH_GSTRING_LEN];
	} gs = {.h = {.cmd = ETHTOOL_GSTRINGS, .string_set = ETH_SS_PRIV_FLAGS, .len = si.len}};
	if (ethtool(&gs) != 0) {
		return -1;
	}
	for (unsigned i = 0; i < si.len; ++i) {
		if (strncmp(gs.s[i], FLAG_NAME, ETH_GSTRING_LEN) == 0) {
			return (int)i;
		}
	}
	return -1;
}

static int flags_get(uint32_t *v)
{
	struct ethtool_value e = {.cmd = ETHTOOL_GPFLAGS};
	int rc = ethtool(&e);
	*v = e.data;
	return rc;
}

static int flag_put(bool on)
{
	uint32_t v;
	int rc = flags_get(&v);
	if (rc != 0) {
		return rc;
	}
	struct ethtool_value e = {.cmd = ETHTOOL_SPFLAGS,
				  .data = on ? v | (1u << S.flag_bit) : v & ~(1u << S.flag_bit)};
	return ethtool(&e);
}

static int file_read(const char *path, char *buf, size_t len)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) {
		return -errno;
	}
	ssize_t n = read(fd, buf, len - 1);
	close(fd);
	if (n < 0) {
		return -errno;
	}
	buf[n] = '\0';
	buf[strcspn(buf, "\n")] = '\0';
	return 0;
}

static int file_write(const char *path, const char *s)
{
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd < 0) {
		return -errno;
	}
	ssize_t n = write(fd, s, strlen(s));
	int rc = n == (ssize_t)strlen(s) ? 0 : (n < 0 ? -errno : -EIO);
	close(fd);
	return rc;
}

// combined_napi_flows ("4,6,5,2,-1,..."): the RX flow serving each TX channel
static void map_parse(const char *s, int *flow_of_tx)
{
	for (unsigned t = 0; t < RTC_POLL_MAX_Q; ++t) {
		flow_of_tx[t] = -1;
	}
	for (unsigned t = 0; t < RTC_POLL_MAX_Q && *s != '\0'; ++t) {
		char *end;
		long v = strtol(s, &end, 10);
		if (end == s) {
			break;
		}
		flow_of_tx[t] = (int)v;
		s = *end == ',' ? end + 1 : end;
	}
}

// ---- threads ----

static int comm_of(pid_t pid, char *buf, size_t len)
{
	char path[64];
	snprintf(path, sizeof path, "/proc/%d/comm", (int)pid);
	return file_read(path, buf, len);
}

// a thread moved off the core when its NAPI is polled from it
static void move_off(pid_t pid)
{
	cpu_set_t was, to;
	if (pid <= 0 || S.n_moved >= MAX_IDS || sched_getaffinity(pid, sizeof was, &was) != 0 ||
	    !CPU_ISSET(S.cfg.cpu, &was)) {
		return;
	}
	struct moved *m = &S.moved[S.n_moved];
	if (comm_of(pid, m->comm, sizeof m->comm) != 0) {
		return;
	}
	CPU_ZERO(&to);
	CPU_SET(S.cfg.hk_cpu, &to);
	if (sched_setaffinity(pid, sizeof to, &to) != 0) {
		say(LOG_WARNING, "thread %d (%s) stays on CPU %d: %s", (int)pid, m->comm, S.cfg.cpu, strerror(errno));
		return;
	}
	m->pid = pid;
	m->was = was;
	S.n_moved++;
}

static void moved_back(void)
{
	for (unsigned i = 0; i < S.n_moved; ++i) {
		char comm[20];
		struct moved *m = &S.moved[i];
		if (comm_of(m->pid, comm, sizeof comm) == 0 && strcmp(comm, m->comm) == 0) {
			(void)sched_setaffinity(m->pid, sizeof m->was, &m->was);
		}
	}
	S.n_moved = 0;
}

static void hk_raise(void)
{
	static const char *const names[] = {"rcuc", "ktimers", "irq_work"};
	DIR *d = opendir("/proc");
	if (d == NULL) {
		return;
	}
	for (struct dirent *e; (e = readdir(d)) != NULL && S.n_hk < 3;) {
		pid_t pid = (pid_t)atoi(e->d_name);
		char comm[20];
		if (pid <= 0 || comm_of(pid, comm, sizeof comm) != 0) {
			continue;
		}
		for (unsigned k = 0; k < 3; ++k) {
			char want[20];
			snprintf(want, sizeof want, "%s/%d", names[k], S.cfg.cpu);
			if (strcmp(comm, want) != 0) {
				continue;
			}
			struct sched_param sp;
			int pol = sched_getscheduler(pid);
			if (pol < 0 || sched_getparam(pid, &sp) != 0) {
				break;
			}
			if ((pol == SCHED_FIFO || pol == SCHED_RR) && sp.sched_priority >= HK_PRIO) {
				break;
			}
			struct sched_param to = {.sched_priority = HK_PRIO};
			if (sched_setscheduler(pid, SCHED_FIFO, &to) != 0) {
				say(LOG_WARNING, "%s stays below the loop: %s", comm, strerror(errno));
				break;
			}
			S.hk[S.n_hk++] = (struct hk){.pid = pid, .policy = pol, .prio = sp.sched_priority};
			snprintf(S.hk[S.n_hk - 1].comm, sizeof S.hk[0].comm, "%s", comm);
		}
	}
	closedir(d);
}

static void hk_back(void)
{
	for (unsigned i = 0; i < S.n_hk; ++i) {
		char comm[20];
		struct hk *h = &S.hk[i];
		if (comm_of(h->pid, comm, sizeof comm) == 0 && strcmp(comm, h->comm) == 0) {
			struct sched_param sp = {.sched_priority = h->prio};
			(void)sched_setscheduler(h->pid, h->policy, &sp);
		}
	}
	S.n_hk = 0;
}

// The fair server of the loop's core: runtime first when narrowing and period
// first when putting back, so that runtime <= period at each step (the kernel
// refuses the write otherwise).
static void fs_path(char *buf, size_t len, const char *knob)
{
	snprintf(buf, len, FS_KNOB, S.cfg.cpu, knob);
}

static void fs_narrow(void)
{
	char rt[96], pd[96], v[24];
	fs_path(rt, sizeof rt, "runtime");
	fs_path(pd, sizeof pd, "period");
	if (access(rt, F_OK) != 0 && mount("debugfs", DEBUGFS, "debugfs", 0, NULL) == 0) {
		S.fs_mounted = true;
	}
	if (file_read(rt, S.fs_runtime_was, sizeof S.fs_runtime_was) != 0 ||
	    file_read(pd, S.fs_period_was, sizeof S.fs_period_was) != 0) {
		say(LOG_WARNING, "no fair server knob for CPU %d: a fair task there takes 50 ms of each second from the loop",
		    S.cfg.cpu);
		if (S.fs_mounted) {
			(void)umount2(DEBUGFS, MNT_DETACH);
			S.fs_mounted = false;
		}
		return;
	}
	S.fs_set = true;
	snprintf(v, sizeof v, "%u", FS_RUNTIME_NS);
	int rc = file_write(rt, v);
	if (rc == 0) {
		snprintf(v, sizeof v, "%u", FS_PERIOD_NS);
		rc = file_write(pd, v);
	}
	if (rc != 0) {
		say(LOG_WARNING, "fair server on CPU %d not narrowed: %s", S.cfg.cpu, strerror(-rc));
	} else {
		say(LOG_INFO, "fair server on CPU %d: %u ns per %u ns (was %s per %s)", S.cfg.cpu, FS_RUNTIME_NS,
		    FS_PERIOD_NS, S.fs_runtime_was, S.fs_period_was);
	}
}

static void fs_back(void)
{
	if (S.fs_set) {
		char rt[96], pd[96];
		fs_path(rt, sizeof rt, "runtime");
		fs_path(pd, sizeof pd, "period");
		int rc = file_write(pd, S.fs_period_was);
		if (rc == 0) {
			rc = file_write(rt, S.fs_runtime_was);
		}
		if (rc != 0) {
			say(LOG_ERR, "fair server on CPU %d not put back to %s per %s: %s", S.cfg.cpu, S.fs_runtime_was,
			    S.fs_period_was, strerror(-rc));
		}
		S.fs_set = false;
	}
	if (S.fs_mounted) {
		(void)umount2(DEBUGFS, MNT_DETACH);
		S.fs_mounted = false;
	}
}

// ---- the io_uring ----

static int ring_open(void)
{
	struct io_uring_params p;
	memset(&p, 0, sizeof p);
	p.flags = IORING_SETUP_SQPOLL | IORING_SETUP_SQ_AFF;
	p.sq_thread_cpu = (uint32_t)S.cfg.cpu;
	p.sq_thread_idle = SQ_IDLE_MS;
	// the SQPOLL thread takes its creator's policy: the creator at the loop's for the call
	struct sched_param was_p, sp = {.sched_priority = POLL_PRIO};
	int was_pol = sched_getscheduler(0);
	(void)sched_getparam(0, &was_p);
	if (sched_setscheduler(0, SCHED_FIFO, &sp) != 0) {
		return -errno;
	}
	int fd = (int)syscall(__NR_io_uring_setup, 4, &p);
	int err = fd < 0 ? errno : 0;
	if (fd < 0 && err == EINVAL) {
		// the core outside the cpuset SQ_AFF checks against (isolcpus): unpinned, pinned below
		memset(&p, 0, sizeof p);
		p.flags = IORING_SETUP_SQPOLL;
		p.sq_thread_idle = SQ_IDLE_MS;
		fd = (int)syscall(__NR_io_uring_setup, 4, &p);
		err = fd < 0 ? errno : 0;
	}
	(void)sched_setscheduler(0, was_pol, &was_p);
	if (fd < 0) {
		return -err;
	}
	S.ring = fd;
	S.sq_map_len = p.sq_off.array + p.sq_entries * sizeof(uint32_t);
	S.sq_map = mmap(NULL, S.sq_map_len, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, IORING_OFF_SQ_RING);
	if (S.sq_map == MAP_FAILED) {
		S.sq_map = NULL;
		return -errno;
	}
	S.sq_flags = (volatile uint32_t *)((char *)S.sq_map + p.sq_off.flags);
	// the thread: iou-sqp-<pid> among this process's
	char want[20], comm[20], dir[64];
	snprintf(want, sizeof want, "iou-sqp-%d", (int)getpid());
	snprintf(dir, sizeof dir, "/proc/%d/task", (int)getpid());
	DIR *d = opendir(dir);
	for (struct dirent *e; d != NULL && (e = readdir(d)) != NULL;) {
		pid_t tid = (pid_t)atoi(e->d_name);
		if (tid > 0 && comm_of(tid, comm, sizeof comm) == 0 && strcmp(comm, want) == 0) {
			S.sqp_tid = tid;
		}
	}
	if (d != NULL) {
		closedir(d);
	}
	if (S.sqp_tid <= 0) {
		return -ESRCH;
	}
	if (!(p.flags & IORING_SETUP_SQ_AFF)) {
		// unpinned, the thread sets itself to every online CPU when it first runs: pin it after that
		cpu_set_t to, now;
		CPU_ZERO(&to);
		CPU_SET(S.cfg.cpu, &to);
		bool pinned = false;
		for (unsigned i = 0; i < 10u && !pinned; ++i) {
			struct timespec ts = {0, 20000000};
			nanosleep(&ts, NULL);
			if (sched_setaffinity(S.sqp_tid, sizeof to, &to) != 0) {
				return -errno;
			}
			nanosleep(&ts, NULL);
			pinned = sched_getaffinity(S.sqp_tid, sizeof now, &now) == 0 && CPU_EQUAL(&now, &to);
		}
		if (!pinned) {
			return -EAGAIN;
		}
		say(LOG_INFO, "the core is outside the SQ_AFF cpuset: thread %d pinned by affinity", (int)S.sqp_tid);
	}
	return 0;
}

static void ring_close(void)
{
	if (S.ring >= 0) {
		struct iou_napi n;
		memset(&n, 0, sizeof n);
		(void)syscall(__NR_io_uring_register, S.ring, IOU_UNREGISTER_NAPI, &n, 1);
	}
	if (S.sq_map != NULL) {
		munmap(S.sq_map, S.sq_map_len);
		S.sq_map = NULL;
		S.sq_flags = NULL;
	}
	if (S.ring >= 0) {
		close(S.ring);
		S.ring = -1;
	}
	S.sqp_tid = 0;
}

static int napi_register(uint8_t op, uint32_t param)
{
	struct iou_napi n;
	memset(&n, 0, sizeof n);
	n.busy_poll_to = 1;     // nonzero, or the SQPOLL thread does not poll; no end with a static list
	n.prefer_busy_poll = 1;
	n.opcode = op;
	n.op_param = param;
	return syscall(__NR_io_uring_register, S.ring, IOU_REGISTER_NAPI, &n, 1) == 0 ? 0 : -errno;
}

// ---- the NAPI list ----

static void napi_restore(void)
{
	for (unsigned i = 0; i < S.n_napi; ++i) {
		(void)napi_set(S.napi[i].id, S.napi[i].defer, S.napi[i].gro);
	}
	S.n_napi = 0;
}

static int wanted(uint32_t *ids, unsigned *n)
{
	struct rtc_poll_queues q;
	int rc = list_queues(&q);
	if (rc != 0) {
		return rc;
	}
	int flow_of_tx[RTC_POLL_MAX_Q];
	char map[64] = "";
	if (S.flag_bit >= 0 && file_read(MAP_PARAM, map, sizeof map) == 0) {
		map_parse(map, flow_of_tx);
	} else {
		map_parse("", flow_of_tx);
	}
	*n = rtc_poll_order(&q, flow_of_tx, S.cfg.xsk_tx, S.cfg.xsk_rx, S.cfg.class_a_only, ids, MAX_IDS);
	return 0;
}

// (Re)build the list: the IDs in order, each NAPI's interrupt hold-off, its thread off the core.
static int build(const uint32_t *ids, unsigned n)
{
	xsk_set_polled(false);
	// a static list is cleared by unregistering (harmless when none is registered)
	struct iou_napi u;
	memset(&u, 0, sizeof u);
	(void)syscall(__NR_io_uring_register, S.ring, IOU_UNREGISTER_NAPI, &u, 1);
	S.n_ids = 0;
	napi_restore();
	moved_back();
	int rc = napi_register(IOU_NAPI_REGISTER_OP, IOU_NAPI_TRACKING_STATIC);
	if (rc != 0) {
		return rc;
	}
	for (unsigned i = 0; i < n; ++i) {
		struct napi_info inf;
		rc = napi_get(ids[i], &inf);
		if (rc != 0) {
			return rc;
		}
		S.napi[S.n_napi++] = (struct napi_was){.id = ids[i], .defer = inf.defer, .gro = inf.gro};
		rc = napi_set(ids[i], DEFER_IRQS, HOLDOFF_NS);
		if (rc != 0) {
			return rc;
		}
		move_off((pid_t)inf.pid);
	}
	for (unsigned i = 0; i < n; ++i) {
		rc = napi_register(IOU_NAPI_STATIC_ADD_ID, ids[i]);
		if (rc != 0) {
			return rc;
		}
		S.ids[S.n_ids++] = ids[i];
	}
	xsk_set_polled(true);
	char list[256];
	size_t o = 0;
	for (unsigned i = 0; i < n && o < sizeof list; ++i) {
		o += (size_t)snprintf(list + o, sizeof list - o, "%s%u", i ? "," : "", ids[i]);
	}
	say(LOG_INFO, "polling NAPIs %s on CPU %d, %u threads moved to CPU %d", n ? list : "(none)", S.cfg.cpu,
	    S.n_moved, S.cfg.hk_cpu);
	return 0;
}

void rtc_poll_stop(void)
{
	xsk_set_polled(false);
	ring_close();
	S.n_ids = 0;
	napi_restore();
	if (S.flag_set) {
		int rc = flag_put(false);
		if (rc != 0) {
			say(LOG_ERR, "%s stays on: %s", FLAG_NAME, strerror(-rc));
		}
		S.flag_set = false;
	}
	if (S.map_was[0] != '\0') {
		(void)file_write(MAP_PARAM, S.map_was);
		S.map_was[0] = '\0';
	}
	moved_back();
	hk_back();
	fs_back();
	if (S.nl >= 0) {
		close(S.nl);
		S.nl = -1;
	}
	if (S.on) {
		say(LOG_INFO, "stopped after %u rebuilds, %u wakeups; the interface's interrupts as they were",
		    S.rebuilds, S.wakeups);
	}
	S.on = false;
}

static int fail(const char *what, int rc)
{
	say(LOG_ERR, "%s: %s; not polling, the interrupt path as it was", what, strerror(rc < 0 ? -rc : rc));
	rtc_poll_stop();
	return rc;
}

int rtc_poll_start(const struct rtc_poll_cfg *cfg)
{
	S.cfg = *cfg;
	S.tick = S.rebuilds = S.wakeups = 0;
	S.ifindex = if_nametoindex(cfg->ifname);
	if (S.ifindex == 0u) {
		return fail(cfg->ifname, -errno);
	}
	if (cfg->cpu < 0 || cfg->cpu >= CPU_SETSIZE) {
		return fail("the polling CPU", -EINVAL);
	}
	S.nl = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_GENERIC);
	if (S.nl < 0) {
		return fail("netlink", -errno);
	}
	struct req r;
	req_init(&r, GENL_ID_CTRL, CTRL_CMD_GETFAMILY, 0);
	put_attr(&r, CTRL_ATTR_FAMILY_NAME, "netdev", sizeof "netdev");
	S.family = 0;
	int rc = talk(&r, family_id, &S.family);
	if (rc != 0 || S.family == 0u) {
		return fail("the netdev netlink family", rc ? rc : -ENOENT);
	}
	// one poll per queue: the driver's flag, the class A pair only when asked
	S.flag_bit = flag_bit();
	if (S.flag_bit >= 0) {
		if (cfg->class_a_only && cfg->xsk_tx >= 0 && cfg->xsk_rx >= 0) {
			char map[64] = "", want[64] = "";
			if (file_read(MAP_PARAM, map, sizeof map) == 0) {
				size_t o = 0;
				for (int t = 0; t < RTC_POLL_MAX_Q / 2 && o < sizeof want; ++t) {
					o += (size_t)snprintf(want + o, sizeof want - o, "%s%d", t ? "," : "",
							      t == cfg->xsk_tx ? cfg->xsk_rx : -1);
				}
				if (strcmp(map, want) != 0) {
					rc = file_write(MAP_PARAM, want);
					if (rc != 0) {
						return fail(MAP_PARAM, rc);
					}
					snprintf(S.map_was, sizeof S.map_was, "%s", map);
				}
			}
		}
		uint32_t v = 0;
		rc = flags_get(&v);
		if (rc == 0 && !(v & (1u << S.flag_bit))) {
			rc = flag_put(true);
			S.flag_set = rc == 0;
		}
		if (rc != 0) {
			return fail(FLAG_NAME, rc);
		}
	} else {
		say(LOG_WARNING, "the driver has no %s flag: its TX channels' NAPIs are polled on their own", FLAG_NAME);
	}
	hk_raise();
	fs_narrow();
	rc = ring_open();
	if (rc != 0) {
		return fail("io_uring SQPOLL", rc);
	}
	uint32_t ids[MAX_IDS];
	unsigned n = 0;
	rc = wanted(ids, &n);
	if (rc != 0) {
		return fail("the interface's queues", rc);
	}
	rc = build(ids, n);
	if (rc != 0) {
		return fail("the NAPI list", rc);
	}
	S.on = true;
	struct sched_param sp = {0};
	int pol = S.sqp_tid > 0 ? sched_getscheduler(S.sqp_tid) : -1;
	if (S.sqp_tid > 0) {
		(void)sched_getparam(S.sqp_tid, &sp);
	}
	say(LOG_INFO, "on: %s, %s, thread %d policy %d prio %d, %u housekeeping threads raised to FIFO %d", cfg->ifname,
	    cfg->class_a_only ? "the class A pair only" : "every queue", (int)S.sqp_tid, pol, sp.sched_priority,
	    S.n_hk, HK_PRIO);
	return 0;
}

void rtc_poll_tick(void)
{
	if (!S.on) {
		return;
	}
	if (S.sq_flags != NULL && (__atomic_load_n(S.sq_flags, __ATOMIC_ACQUIRE) & IORING_SQ_NEED_WAKEUP)) {
		(void)syscall(__NR_io_uring_enter, S.ring, 0, 0, IORING_ENTER_SQ_WAKEUP, NULL, 0);
		S.wakeups++;
	}
	if (++S.tick % 10u != 0u) {
		return;
	}
	uint32_t ids[MAX_IDS];
	unsigned n = 0;
	if (wanted(ids, &n) != 0) {
		return;
	}
	if (n == S.n_ids && memcmp(ids, S.ids, n * sizeof ids[0]) == 0) {
		return;
	}
	S.rebuilds++;
	int rc = build(ids, n);
	if (rc != 0) {
		// not polled until a later second builds it (an ifdown/up in progress): the interrupt path meanwhile
		say(LOG_WARNING, "rebuilding the NAPI list: %s; interrupts until it builds", strerror(-rc));
		xsk_set_polled(false);
		S.n_ids = 0;
	}
}
