// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// softfab.c - the soft fabric (see softfab.h) and mbx_hal.h on it.

#define _GNU_SOURCE
#include "softfab.h"

#include <arpa/inet.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/if_packet.h>
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "mbx_hal.h"

#define RX_PER_PUMP 64u         // frames one pump hands to the model at most
#define WAIT_CAP_MS 1000        // the longest sleep, whatever is due

// Every destination the control plane listens on (IEEE 1722.1-2021 Table B.1,
// IEEE 1722-2016 Table B.7, IEEE 802.1Q-2018 Table 8-1 and 11.2.3.1.3), by the
// socket that joins it.
static const uint8_t avtp_groups[][6] = {
	{0x91, 0xE0, 0xF0, 0x01, 0x00, 0x00},   // ADP, ACMP
	{0x91, 0xE0, 0xF0, 0x01, 0x00, 0x01},   // AECP identify notifications
	{0x91, 0xE0, 0xF0, 0x00, 0xFF, 0x00},   // MAAP
};
static const uint8_t mrp_groups[][6] = {
	{0x01, 0x80, 0xC2, 0x00, 0x00, 0x0E},   // MSRP
	{0x01, 0x80, 0xC2, 0x00, 0x00, 0x21},   // MVRP
};

// The prefilters. ATDECC's socket: AVTP (0x22F0) control subtypes (0xF0 and
// up: ADP, AECP, ACMP, MAAP). MRP's: MSRP (0x22EA) and MVRP (0x88F5). Stream
// data never wakes the control plane; the model's own filter is the authority
// on the rest.
static struct sock_filter avtp_prefilter[] = {
	BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 12),
	BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x22F0, 0, 3),
	BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 14),
	BPF_JUMP(BPF_JMP | BPF_JGE | BPF_K, 0xF0, 0, 1),
	BPF_STMT(BPF_RET | BPF_K, 0xFFFF),
	BPF_STMT(BPF_RET | BPF_K, 0),
};
static struct sock_filter mrp_prefilter[] = {
	BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 12),
	BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x22EA, 1, 0),
	BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x88F5, 0, 1),
	BPF_STMT(BPF_RET | BPF_K, 0xFFFF),
	BPF_STMT(BPF_RET | BPF_K, 0),
};

static struct softfab *bound;

static uint64_t mono_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

uint64_t softfab_now_ms(const struct softfab *sf)
{
	return mono_ms() - sf->t0_ms;
}

// ---- mbx_hal.h ---------------------------------------------------------------

// Every frame the model's TX merge sent since the last call, onto the wire.
static void tx_flush(struct softfab *sf)
{
	while (sf->tx_drained != sf->model.tx_sent) {
		const struct mbx_model_tx *f = mbx_model_tx_frame(&sf->model, sf->tx_drained);
		sf->tx_drained++;
		if (f == NULL) {
			sf->stats.tx_lost++;
			continue;
		}
		bool atdecc = f->len >= 15 && f->bytes[12] == 0x22 && f->bytes[13] == 0xf0 &&
			      f->bytes[14] >= 0xfa && f->bytes[14] <= 0xfc;
		if (sf->cfg.control_tx != NULL) {
			sf->cfg.control_tx(sf->cfg.control_ctx, f->bytes, f->len);
		}
		// Local ATDECC has its own USB transport: never also relay the eth0
		// copy. Do not mark MRP/MAAP: their existing priority is independent.
		uint32_t mark = atdecc && sf->cfg.control_tx != NULL ? 0x40000000u : 0u;
		if (mark != sf->tx_mark) {
			if (setsockopt(sf->pkt_fd, SOL_SOCKET, SO_MARK, &mark, sizeof mark) != 0) {
				sf->stats.tx_errors++;
				continue;
			}
			sf->tx_mark = mark;
		}
		// A queued advertisement must not escape on a failed physical link.
		if (!sf->link_up) {
			continue;
		}
		if (send(sf->pkt_fd, f->bytes, f->len, 0) == (ssize_t)f->len) {
			sf->stats.tx_frames++;
		} else {
			sf->stats.tx_errors++;
		}
	}
}

uint32_t mbx_hal_read32(uint32_t byte_offset)
{
	return mbx_model_read(&bound->model, byte_offset);
}

_Static_assert(MBX_N_PUB_SINKS <= 32u, "a bit per sink of the publication block");

// Each sink's BINDING.BOUND as the publication block holds it after a write,
// against the last seen: every edge, in the write that made it, so a loop pass
// that binds, unbinds and binds again shows each one.
static void bound_edges(struct softfab *sf)
{
	const uint32_t *pub = sf->model.pub[0];
	uint32_t now = 0;
	for (unsigned k = 0; k < MBX_N_PUB_SINKS; ++k) {
		uint32_t binding = pub[(MBX_PUB_SINK_BASE + MBX_PUB_SINK_STRIDE * k + MBX_PUB_SINK_REG_BINDING) / 4u];
		now |= ((binding >> MBX_BINDING_BOUND_LSB) & 1u) << k;
	}
	uint32_t moved = now ^ sf->pub_bound;
	sf->pub_bound = now;
	for (unsigned k = 0; moved != 0u && k < MBX_N_PUB_SINKS; ++k) {
		if ((moved >> k) & 1u) {
			moved &= ~(1u << k);
			if (sf->cfg.bound_changed != NULL) {
				sf->cfg.bound_changed(sf->cfg.bound_ctx, k, (now >> k) & 1u);
			}
		}
	}
}

void mbx_hal_write32(uint32_t byte_offset, uint32_t value)
{
	mbx_model_write(&bound->model, byte_offset, value, 0xFu);
	bound_edges(bound);
	tx_flush(bound);
}

void mbx_hal_wait(void)
{
	softfab_pump(bound, true);
}

// ---- inputs ------------------------------------------------------------------

static void advance(struct softfab *sf)
{
	uint32_t target = (uint32_t)softfab_now_ms(sf);
	uint32_t delta = target - sf->model.now_ms;
	if ((int32_t)delta > 0) {
		mbx_model_advance_ms(&sf->model, delta);
	}
}

void softfab_sync_clock(struct softfab *sf)
{
	advance(sf);
}

static void set_link(struct softfab *sf, bool up)
{
	if (up != sf->link_up) {
		sf->link_up = up;
		if (up) {
			sf->link_up_ms = sf->model.now_ms;
		}
		mbx_model_set_link(&sf->model, 0, up);
	}
}

// Up to RX_PER_PUMP frames of one socket into the model; how many.
static unsigned rx_frames(struct softfab *sf, int fd)
{
	uint8_t buf[2048];
	unsigned handed = 0;
	for (unsigned k = 0; k < RX_PER_PUMP; ++k) {
		struct sockaddr_ll from;
		socklen_t flen = sizeof from;
		// Keep ATDECC queued in the socket when its bounded mailbox is full.
		// MRP has its own socket and is still taken first, with its own cap.
		ssize_t n = recvfrom(fd, buf, sizeof buf, fd == sf->pkt_fd ? MSG_PEEK : 0,
				     (struct sockaddr *)&from, &flen);
		if (n > 0 && fd == sf->pkt_fd && from.sll_pkttype != PACKET_OUTGOING &&
		    mbx_model_rx_full(&sf->model, buf, (size_t)n, 0)) {
			break;
		}
		if (fd == sf->pkt_fd) {
			n = recvfrom(fd, buf, sizeof buf, 0, (struct sockaddr *)&from, &flen);
		}
		if (n < 0) {
			break;
		}
		if (from.sll_pkttype == PACKET_OUTGOING || n < ETH_HLEN) {
			continue;
		}
		sf->stats.rx_frames++;
		handed++;
		if (mbx_model_rx(&sf->model, buf, (size_t)n, 0)) {
			sf->stats.rx_admitted++;
		}
	}
	return handed;
}

static void rx_netlink(struct softfab *sf)
{
	uint8_t buf[8192];
	for (;;) {
		ssize_t n = recv(sf->nl_fd, buf, sizeof buf, 0);
		if (n <= 0) {
			return;
		}
		for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, (unsigned)n); h = NLMSG_NEXT(h, n)) {
			if (h->nlmsg_type != RTM_NEWLINK && h->nlmsg_type != RTM_DELLINK) {
				continue;
			}
			const struct ifinfomsg *ifi = NLMSG_DATA(h);
			if (ifi->ifi_index != sf->ifindex) {
				continue;
			}
			set_link(sf, h->nlmsg_type == RTM_NEWLINK && (ifi->ifi_flags & IFF_UP) &&
					     (ifi->ifi_flags & IFF_RUNNING));
		}
	}
}

// flexptpd rewrites its block every 50 ms and counts each rewrite in `updates`.
// A block whose count has not moved for this long, or that could not be read
// for this long (absent, another layout, its writer stuck mid-copy with `seq`
// odd), belongs to a flexptpd that is gone. A new one makes a new block under
// the same name, so the mapping is dropped and made again at the next poll.
#define GPTP_STALE_MS 2000u

// `later` read after `earlier` from a counter that wraps at 2^32: it went back
static bool went_back(uint32_t earlier, uint32_t later)
{
	return (int32_t)(later - earlier) < 0;
}

// GPTP_GM_CHANGED (Milan v1.2 Table 5.1, "Number of gPTP GM changes, since
// boot"), from each read of flexptpd's status that names a grandmaster: the
// first read of a block, and each read showing that it moved (`live`).
//
// flexptpd counts each change of grandmaster as it selects (gm_changes), so a
// change that came and went between two polls counts too. The changes counted
// since the last read are its count minus the last one read, wrapping at 2^32;
// a count that does not move while the grandmaster does (a publisher that does
// not count) is one. A new flexptpd (`new_publisher`: its block's updates, or
// its count, went back) counts from its own start. Its first selection is a
// change only from another grandmaster: the one it names, if it has made only
// one, or else this clock's own vector, which flexptpd starts with (its port is
// not asCapable yet). Changes read from a block not yet seen to move are owed, and
// counted at the first read that shows it live: a gone flexptpd's block is not
// evidence of anything.
//
// The first grandmaster since boot replaces none. Until then, this clock named
// by a port that is down, not asCapable or listening only stands in: it is the
// grandmaster once the port is MASTER (IEEE 802.1AS-2011 10.3.12). So boot
// counts none, whichever clock is grandmaster.
//
// Limits, from what one read every 100 ms can see. In each case the count is off
// from then until milan-ctrld restarts or the board reboots; each later change
// still counts 1.
// - The board MASTER for less than a poll as the first grandmaster since boot,
//   then a better one: it looks like an ordinary boot beside that one, 1 too few.
// - A restart of flexptpd together with changes inside one poll: fewer.
// - milan-ctrld started beside the block of a stopped flexptpd, read once before
//   it expires, then flexptpd restarted in its place: the new start counts, 2 too
//   many.
// - A first read at a count of exactly 0 (wrapped, after 2^32 changes) is taken
//   as a new flexptpd at its start: changes before the next read, 1 too few.
// - A new block under the same name read only once its update count and change
//   count have passed the old block's: the changes it made meanwhile, inside the
//   old block's 2 s expiry, are not seen (own clock then the grandmaster: 2 too
//   few).
// - A flexptpd whose first selection is not its own clock (priority1 255 or
//   slave-only; the board runs 248), restarted with 2 or more changes before the
//   first read: 1 too many.
static void count_gm_changes(struct softfab *sf, const struct gptp_status *st, bool new_publisher, bool live)
{
	uint64_t gm = gptp_status_grandmaster(st);
	if (gm == 0u) {
		return;                 // none named, not even this clock: a new block not written yet
	}
	if (!sf->gm_read || new_publisher) {
		// counting starts here: at this count, or a new flexptpd's from its start
		sf->gm_read_changes = sf->gm_read ? 0u : st->gm_changes;
		sf->gm_from_start = sf->gm_read_changes == 0u;
		if (!sf->gm_read) {
			sf->gm_read_id = gm;
		}
	}
	uint32_t n = st->gm_changes - sf->gm_read_changes;
	if (n > 0u && sf->gm_from_start) {
		uint64_t first = n == 1u ? gm : st->own_identity;
		n = n - 1u + (first != sf->gm_read_id ? 1u : 0u);
		sf->gm_from_start = false;
	} else if (n == 0u && gm != sf->gm_read_id) {
		n = 1u;
	}
	sf->gm_read = true;
	sf->gm_read_id = gm;
	sf->gm_read_changes = st->gm_changes;

	if (!sf->gm_elected) {
		if (n > 0u) {
			sf->gm_elected = true;  // the first change out of this clock standing in
			n--;
		} else {
			sf->gm_elected = gm != st->own_identity || st->port_state == GPTP_PORT_MASTER;
		}
	}
	sf->gm_owed += n;
	if (live) {
		sf->gm_changes += sf->gm_owed;
		sf->gm_owed = 0u;
	}
}

// Freshness. The status is live (gptp_seen) only while `updates` is seen to
// move: the first read of a block, a block mapped again, or a block that
// replaced the old one under its name, is not yet evidence of a live
// publisher, since a gone flexptpd leaves its last block behind. Only a change
// of `updates` against the last value read makes the status live, and only
// that keeps it live. Expiry clears what the far side reports from the status
// (asCapable, the link delay, the path) until flexptpd is seen to run again;
// CLOCK_DOMAIN's lock does not follow it (aecp_far_poll). The grandmaster the
// control plane announces is left as it was, so a publisher's stall or
// restart is not a grandmaster change.
static void poll_gptp(struct softfab *sf)
{
	if (!sf->gptp_open) {
		return;
	}

	uint64_t now = softfab_now_ms(sf);
	if (now < sf->gptp_next_ms) {
		return;
	}
	sf->gptp_next_ms = now + sf->cfg.gptp_poll_ms;

	// flexptpd not running yet is not an error: the next poll looks again
	struct gptp_status st;
	bool read = gptp_shm_read(&sf->gptp, &st);
	bool moved = false;
	if (read) {
		sf->stats.gptp_reads++;
		moved = sf->gptp_counted && st.updates != sf->gptp_updates;
		if (!sf->gptp_counted || moved) {
			bool new_publisher = went_back(sf->gptp_updates, st.updates) ||
					     went_back(sf->gm_read_changes, st.gm_changes);
			count_gm_changes(sf, &st, sf->gm_read && new_publisher, moved);
			sf->gptp_counted = true;
			sf->gptp_updates = st.updates;
			sf->gptp_fresh_ms = now;
		}
	}
	if (!moved) {
		if (now - sf->gptp_fresh_ms > GPTP_STALE_MS) {
			if (sf->gptp_seen) {
				sf->stats.gptp_expiries++;
			}
			sf->gptp_seen = false;
			sf->as_capable = false;
			// map it again at the next poll, in case a new flexptpd made a new block;
			// the changes read there are owed until it is seen live
			gptp_shm_close(&sf->gptp);
			sf->gptp_counted = false;
			sf->gptp_fresh_ms = now;
		} else if (read && sf->gptp_seen) {
			sf->gptp_last = st;     // unchanged since the last update, and still within its life
		}
		return;
	}

	sf->gptp_last = st;
	sf->gptp_seen = true;
	sf->as_capable = st.as_capable;

	uint64_t gm = gptp_status_grandmaster(&st);

	if (!sf->gm_known || gm != sf->gm_id || st.domain != sf->gm_domain) {
		sf->gm_known = true;
		sf->gm_id = gm;
		sf->gm_domain = st.domain;
		mbx_model_gm_change(&sf->model, 0, gm, st.domain);
	}
}

// Milliseconds until the model next needs time to pass: its earliest armed
// timer, its next TICK, the next gPTP poll; 0 while it has work posted.
static int wait_ms(struct softfab *sf)
{
	const struct mbx_model *m = &sf->model;
	if (mbx_model_irq(m)) {
		return 0;
	}
	int64_t wait = WAIT_CAP_MS;
	for (unsigned s = 0; s < MBX_N_TIMERS; ++s) {
		if (m->timers[s].armed) {
			int32_t d = (int32_t)(m->timers[s].deadline_ms - m->now_ms);
			wait = d < wait ? d : wait;
		}
	}
	if (m->tick_ctl != 0u) {
		int64_t d = (int64_t)MBX_TICK_MS - m->tick_div;
		wait = d < wait ? d : wait;
	}
	if (sf->gptp_open) {
		int64_t d = (int64_t)sf->gptp_next_ms - (int64_t)softfab_now_ms(sf);
		wait = d < wait ? d : wait;
	}
	// a record held for want of a token is committed at its channel's next refill: wake for it,
	// not for whatever else comes next
	int32_t held = mbx_model_held_due_ms(m);
	if (held >= 0 && held < wait) {
		wait = held;
	}
	return wait < 0 ? 0 : (int)wait;
}

void softfab_pump(struct softfab *sf, bool block)
{
	struct epoll_event ev[4];
	int n = epoll_wait(sf->ep_fd, ev, 4, block ? wait_ms(sf) : 0);
	advance(sf);
	bool mrp = false, avtp = false, link = false;
	for (int k = 0; k < n; ++k) {
		mrp |= ev[k].data.fd == sf->mrp_fd;
		avtp |= ev[k].data.fd == sf->pkt_fd;
		link |= ev[k].data.fd == sf->nl_fd;
	}
	// The traffic order (docs/traffic-priority.md): MRP before ATDECC,
	// whatever order epoll reported them in. The model's rings and the
	// firmware's own pass decide what is served first from there.
	if (mrp) {
		sf->stats.rx_mrp_frames += rx_frames(sf, sf->mrp_fd);
	}
	if (avtp) {
		(void)rx_frames(sf, sf->pkt_fd);
	}
	if (link) {
		rx_netlink(sf);
	}
	poll_gptp(sf);
	tx_flush(sf);
}

// ---- setup -------------------------------------------------------------------

// One packet socket on the interface: its prefilter, its groups. *fd is set
// as soon as it is open, so softfab_close closes it whatever fails after.
static int open_packet(struct softfab *sf, int *fd, struct sock_filter *filter, unsigned short len,
		       const uint8_t (*groups)[6], unsigned n_groups)
{
	*fd = socket(AF_PACKET, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, htons(ETH_P_ALL));
	if (*fd < 0) {
		return -errno;
	}
	struct sock_fprog prog = {len, filter};
	int one = 1;
	if (setsockopt(*fd, SOL_SOCKET, SO_ATTACH_FILTER, &prog, sizeof prog) != 0) {
		return -errno;
	}
	// our own transmissions would come back as PACKET_OUTGOING; the kernel
	// can drop them before they are queued (Linux 4.20)
	(void)setsockopt(*fd, SOL_PACKET, PACKET_IGNORE_OUTGOING, &one, sizeof one);
	struct sockaddr_ll sll = {
		.sll_family = AF_PACKET, .sll_protocol = htons(ETH_P_ALL), .sll_ifindex = sf->ifindex,
	};
	if (bind(*fd, (struct sockaddr *)&sll, sizeof sll) != 0) {
		return -errno;
	}
	for (unsigned g = 0; g < n_groups; ++g) {
		struct packet_mreq mr = {.mr_ifindex = sf->ifindex, .mr_type = PACKET_MR_MULTICAST, .mr_alen = 6};
		memcpy(mr.mr_address, groups[g], 6);
		if (setsockopt(*fd, SOL_PACKET, PACKET_ADD_MEMBERSHIP, &mr, sizeof mr) != 0) {
			return -errno;
		}
	}
	// what arrived between socket() and the filter, from any interface
	uint8_t junk[2048];
	while (recv(*fd, junk, sizeof junk, 0) > 0) {
	}
	return 0;
}

static int open_netlink(struct softfab *sf)
{
	sf->nl_fd = socket(AF_NETLINK, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, NETLINK_ROUTE);
	if (sf->nl_fd < 0) {
		return -errno;
	}
	struct sockaddr_nl snl = {.nl_family = AF_NETLINK, .nl_groups = RTMGRP_LINK};
	return bind(sf->nl_fd, (struct sockaddr *)&snl, sizeof snl) == 0 ? 0 : -errno;
}

static int if_info(struct softfab *sf, bool *running)
{
	struct ifreq ifr;
	memset(&ifr, 0, sizeof ifr);
	if (strlen(sf->cfg.ifname) >= sizeof ifr.ifr_name) {
		return -ENAMETOOLONG;
	}
	strcpy(ifr.ifr_name, sf->cfg.ifname);
	int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (fd < 0) {
		return -errno;
	}
	int err = 0;
	if (ioctl(fd, SIOCGIFINDEX, &ifr) != 0) {
		err = -errno;
	} else {
		sf->ifindex = ifr.ifr_ifindex;
		if (ioctl(fd, SIOCGIFHWADDR, &ifr) != 0) {
			err = -errno;
		} else {
			memcpy(sf->mac, ifr.ifr_hwaddr.sa_data, 6);
			if (ioctl(fd, SIOCGIFFLAGS, &ifr) != 0) {
				err = -errno;
			} else {
				*running = (ifr.ifr_flags & IFF_UP) && (ifr.ifr_flags & IFF_RUNNING);
			}
		}
	}
	close(fd);
	return err;
}

static int watch(struct softfab *sf, int fd)
{
	struct epoll_event ev = {.events = EPOLLIN, .data.fd = fd};
	return epoll_ctl(sf->ep_fd, EPOLL_CTL_ADD, fd, &ev) == 0 ? 0 : -errno;
}

int softfab_open(struct softfab *sf, const struct softfab_config *cfg)
{
	memset(sf, 0, sizeof *sf);
	sf->cfg = *cfg;
	sf->pkt_fd = sf->mrp_fd = sf->nl_fd = sf->ep_fd = -1;
	mbx_model_reset(&sf->model);
	// the RTL's AECP bucket (16 tokens, one per 5 ms) is sized to the FPGA's service budget; this
	// control plane answers in a fraction of a ms, and a controller keeps up to 10 commands in flight
	// one ms apart (la_avdecc): it takes its own
	if (cfg->aecp_burst != 0u) {
		mbx_model_set_rate(&sf->model, MBX_CH_AECP, cfg->aecp_burst, cfg->aecp_refill_ms);
	}
	sf->t0_ms = mono_ms();
	bound = sf;

	bool running = false;
	int err = if_info(sf, &running);
	const char *what = "interface";
	if (err == 0) {
		what = "netlink";
		err = open_netlink(sf);
	}
	if (err == 0) {
		what = "AF_PACKET (MRP)";
		err = open_packet(sf, &sf->mrp_fd, mrp_prefilter, sizeof mrp_prefilter / sizeof mrp_prefilter[0],
				  mrp_groups, sizeof mrp_groups / sizeof mrp_groups[0]);
	}
	if (err == 0) {
		what = "AF_PACKET (ATDECC)";
		err = open_packet(sf, &sf->pkt_fd, avtp_prefilter, sizeof avtp_prefilter / sizeof avtp_prefilter[0],
				  avtp_groups, sizeof avtp_groups / sizeof avtp_groups[0]);
	}
	if (err == 0) {
		what = "epoll";
		sf->ep_fd = epoll_create1(EPOLL_CLOEXEC);
		err = sf->ep_fd < 0 ? -errno : 0;
	}
	if (err == 0) {
		err = watch(sf, sf->mrp_fd);
	}
	if (err == 0) {
		err = watch(sf, sf->pkt_fd);
	}
	if (err == 0) {
		err = watch(sf, sf->nl_fd);
	}
	if (err == 0 && cfg->gptp_shm != NULL) {
		what = "flexptpd status block name";
		err = gptp_shm_open(&sf->gptp, cfg->gptp_shm);
		sf->gptp_open = err == 0;
	}
	if (err != 0) {
		fprintf(stderr, "softfab: %s on %s: %s\n", what, cfg->ifname, strerror(-err));
		softfab_close(sf);
		return err;
	}
	set_link(sf, running);
	return 0;
}

void softfab_close(struct softfab *sf)
{
	if (sf->gptp_open) {
		gptp_shm_close(&sf->gptp);
		sf->gptp_open = false;
	}
	if (sf->ep_fd >= 0) {
		close(sf->ep_fd);
	}
	if (sf->pkt_fd >= 0) {
		close(sf->pkt_fd);
	}
	if (sf->mrp_fd >= 0) {
		close(sf->mrp_fd);
	}
	if (sf->nl_fd >= 0) {
		close(sf->nl_fd);
	}
	sf->ep_fd = sf->pkt_fd = sf->mrp_fd = sf->nl_fd = -1;
}
