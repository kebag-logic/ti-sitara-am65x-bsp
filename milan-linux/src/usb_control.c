// SPDX-License-Identifier: Apache-2.0
// the bridge's own ATDECC on USB, independent of the media port's carrier.
#define _GNU_SOURCE
#include "usb_control.h"
#include "thread_best_effort.h"
#include <arpa/inet.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/if_packet.h>
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <unistd.h>

static bool send_usb(void *ctx, unsigned interface, const uint8_t *frame, size_t len)
{
	struct usb_control *u = ctx;
	(void)interface;
	if (!u->up || u->fd < 0) {
		return false;
	}
	if (send(u->fd, frame, len, 0) == (ssize_t)len) {
		return true;
	}
	u->tx_errors++;
	return false;
}

static void local_tx(void *ctx, const uint8_t *frame, size_t len)
{
	// ADP has its own instance here. No MAAP, gPTP, MRP or stream traffic.
	if (len >= 15 && frame[12] == 0x22 && frame[13] == 0xf0 &&
	    (frame[14] == 0xfb || frame[14] == 0xfc)) {
		(void)send_usb(ctx, 0, frame, len);
	}
}

static void timer_start(void *ctx, unsigned interface, uint32_t delay)
{
	struct usb_control *u = ctx;
	(void)interface;
	u->armed = true;
	u->deadline = softfab_now_ms(u->fab) + delay;
}

static void timer_stop(void *ctx, unsigned interface)
{
	(void)interface;
	((struct usb_control *)ctx)->armed = false;
}

static bool link_up(void *ctx, unsigned interface)
{
	(void)interface;
	return ((struct usb_control *)ctx)->up;
}

static void gptp(void *ctx, unsigned interface, uint64_t *gm, uint8_t *domain)
{
	struct usb_control *u = ctx;
	(void)interface;
	*gm = u->fab->gm_id;
	*domain = u->fab->gm_domain;
}

static uint32_t seed(void *ctx)
{
	struct usb_control *u = ctx;
	return (uint32_t)softfab_now_ms(u->fab) ^ (uint32_t)u->adp.entity->entity_id ^ 0x555342u;
}

static void disconnect(struct usb_control *u)
{
	u->up = false;
	adp_link_change(&u->adp, false);
	if (u->fd >= 0) {
		epoll_ctl(u->fab->ep_fd, EPOLL_CTL_DEL, u->fd, NULL);
		close(u->fd);
	}
	u->fd = -1;
	u->ifindex = 0;
}

static int link_socket(void)
{
	int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_ROUTE);
	if (fd < 0) return -1;
	struct sockaddr_nl local = {.nl_family = AF_NETLINK};
	struct timeval wait = {.tv_sec = 1};
	if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &wait, sizeof wait) != 0 ||
	    bind(fd, (struct sockaddr *)&local, sizeof local) != 0) {
		close(fd);
		return -1;
	}
	return fd;
}

static void query_link(struct usb_control *u)
{
	// SIOCGIFINDEX/SIOCGIFFLAGS by name can synchronously request a kernel
	// module when usb0 is absent. That optional port must not stall Ethernet
	// AECP/ACMP service. RTM_GETLINK by IFLA_IFNAME resolves the name without
	// the device-autoload path, even on removal. The worker keeps one rtnetlink
	// socket for its lifetime, so observing usb0 does not change the daemon's
	// descriptor count every period.
	if (u->link_fd < 0 && (u->link_fd = link_socket()) < 0) return;
	union {
		struct nlmsghdr h;
		uint8_t bytes[NLMSG_SPACE(sizeof(struct ifinfomsg)) + RTA_SPACE(IFNAMSIZ) + RTA_SPACE(sizeof(uint32_t))];
	} req;
	memset(&req, 0, sizeof req);
	uint32_t seq = ++u->link_seq;
	req.h = (struct nlmsghdr){.nlmsg_len = NLMSG_LENGTH(sizeof(struct ifinfomsg)),
		.nlmsg_type = RTM_GETLINK, .nlmsg_flags = NLM_F_REQUEST, .nlmsg_seq = seq};
	((struct ifinfomsg *)NLMSG_DATA(&req.h))->ifi_family = AF_UNSPEC;
	struct rtattr *a = (struct rtattr *)(req.bytes + NLMSG_ALIGN(req.h.nlmsg_len));
	a->rta_type = IFLA_IFNAME;
	a->rta_len = RTA_LENGTH(sizeof "usb0");
	memcpy(RTA_DATA(a), "usb0", sizeof "usb0");
	req.h.nlmsg_len = NLMSG_ALIGN(req.h.nlmsg_len) + RTA_ALIGN(a->rta_len);
	a = (struct rtattr *)(req.bytes + req.h.nlmsg_len);
	a->rta_type = IFLA_EXT_MASK;
	a->rta_len = RTA_LENGTH(sizeof(uint32_t));
	*(uint32_t *)RTA_DATA(a) = RTEXT_FILTER_SKIP_STATS;
	req.h.nlmsg_len += RTA_ALIGN(a->rta_len);
	struct sockaddr_nl kernel = {.nl_family = AF_NETLINK};
	if (sendto(u->link_fd, &req, req.h.nlmsg_len, 0, (struct sockaddr *)&kernel, sizeof kernel) < 0) return;
	uint8_t buf[16384] __attribute__((aligned(NLMSG_ALIGNTO)));
	for (;;) {
		struct iovec iov = {buf, sizeof buf};
		struct msghdr msg = {.msg_name = &kernel, .msg_namelen = sizeof kernel, .msg_iov = &iov, .msg_iovlen = 1};
		ssize_t got = recvmsg(u->link_fd, &msg, 0);
		if (got < 0 && errno == EINTR) continue;
		if (got <= 0 || (msg.msg_flags & MSG_TRUNC)) return; // keep the last observation
		int len = (int)got;
		for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, len); h = NLMSG_NEXT(h, len)) {
			if (h->nlmsg_seq != seq) continue; // a reply to an abandoned request
			if (h->nlmsg_type == RTM_NEWLINK && h->nlmsg_len >= NLMSG_LENGTH(sizeof(struct ifinfomsg))) {
				const struct ifinfomsg *i = NLMSG_DATA(h);
				atomic_store(&u->link_state, ((uint64_t)i->ifi_flags << 32) | (uint32_t)i->ifi_index);
				return;
			}
			if (h->nlmsg_type == NLMSG_ERROR && h->nlmsg_len >= NLMSG_LENGTH(sizeof(struct nlmsgerr))) {
				if (((const struct nlmsgerr *)NLMSG_DATA(h))->error == -ENODEV) {
					atomic_store(&u->link_state, 0); // usb0 is absent
				}
				return;
			}
		}
	}
}

static void *link_main(void *arg)
{
	struct usb_control *u = arg;
	thread_make_best_effort("milan-usb-link");
	while (!atomic_load(&u->link_stop)) {
		// Even a rtnetlink dump can wait for network configuration. Never
		// make the active AECP/ACMP loop wait for this observation.
		query_link(u);
		usleep(250000);
	}
	thread_end_mark(&u->link_end);
	return NULL;
}

static void refresh(struct usb_control *u)
{
	uint64_t state = atomic_load(&u->link_state);
	int index = (int)(uint32_t)state;
	unsigned flags = (unsigned)(state >> 32);
	if (index != u->ifindex) {
		disconnect(u);
	}
	if (index == 0) {
		return;
	}
	if (u->fd < 0) {
		int fd = socket(AF_PACKET, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, htons(ETH_P_ALL));
		if (fd < 0) {
			return;
		}
		// Exact allowlist, including ingress: never inject media-plane traffic
		// from the controller transport into the firmware's Ethernet model.
		struct sock_filter filter[] = {
			BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 12),
			BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x22f0, 0, 5),
			BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 14),
			BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0xfa, 2, 0),
			BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0xfb, 1, 0),
			BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0xfc, 0, 1),
			BPF_STMT(BPF_RET | BPF_K, 2048),
			BPF_STMT(BPF_RET | BPF_K, 0),
		};
		struct sock_fprog prog = {sizeof filter / sizeof filter[0], filter};
		struct sockaddr_ll addr = {.sll_family = AF_PACKET, .sll_protocol = htons(ETH_P_ALL), .sll_ifindex = index};
		struct packet_mreq membership = {.mr_ifindex = index, .mr_type = PACKET_MR_PROMISC};
		int one = 1, priority = 6;
		uint32_t mark = 0x40000000u;
		struct epoll_event ev = {.events = EPOLLIN, .data.fd = fd};
		if (setsockopt(fd, SOL_SOCKET, SO_ATTACH_FILTER, &prog, sizeof prog) != 0 ||
		    setsockopt(fd, SOL_PACKET, PACKET_IGNORE_OUTGOING, &one, sizeof one) != 0 ||
		    setsockopt(fd, SOL_PACKET, PACKET_ADD_MEMBERSHIP, &membership, sizeof membership) != 0 ||
		    setsockopt(fd, SOL_SOCKET, SO_MARK, &mark, sizeof mark) != 0 ||
		    setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &priority, sizeof priority) != 0 ||
		    bind(fd, (struct sockaddr *)&addr, sizeof addr) != 0 ||
		    epoll_ctl(u->fab->ep_fd, EPOLL_CTL_ADD, fd, &ev) != 0) {
			close(fd);
			return;
		}
		u->fd = fd;
		u->ifindex = index;
	}
	bool up = (flags & IFF_UP) && (flags & IFF_RUNNING);
	u->up = up;
	adp_link_change(&u->adp, up);
}

int usb_control_open(struct usb_control *u, struct softfab *sf, const struct adp_entity *entity)
{
	memset(u, 0, sizeof *u);
	u->fab = sf;
	u->fd = -1;
	u->link_fd = link_socket();
	u->ports = (struct adp_ports){.ctx = u, .send = send_usb, .timer_start = timer_start,
		.timer_stop = timer_stop, .gptp = gptp, .link_up = link_up, .seed = seed};
	adp_init(&u->adp, entity, &u->ports, 0, 0);
	// The initial snapshot is taken before the daemon starts servicing its
	// control loop. Subsequent observations belong to the helper exclusively.
	query_link(u);
	refresh(u);
	int rc = thread_end_init(&u->link_end);
	if (rc) {
		disconnect(u);
		if (u->link_fd >= 0) close(u->link_fd);
		u->link_fd = -1;
		return rc;
	}
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
	pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
	struct sched_param sp = {.sched_priority = 0};
	pthread_attr_setschedparam(&attr, &sp);
	rc = pthread_create(&u->link_thread, &attr, link_main, u);
	pthread_attr_destroy(&attr);
	if (rc) {
		pthread_cond_destroy(&u->link_end.cv);
		pthread_mutex_destroy(&u->link_end.mu);
		disconnect(u);
		if (u->link_fd >= 0) close(u->link_fd);
		u->link_fd = -1;
		return rc;
	}
	u->link_started = true;
	// Called only after the entity's AECP/ACMP release (Milan v1.2 5.6.1).
	adp_set_enable(&u->adp, true);
	sf->cfg.control_tx = local_tx;
	sf->cfg.control_ctx = u;
	return 0;
}

void usb_control_pump(struct usb_control *u)
{
	uint64_t now = softfab_now_ms(u->fab);
	if (now >= u->refresh) {
		u->refresh = now + 250;
		refresh(u);
	}
	if (u->gm != u->fab->gm_id || u->domain != u->fab->gm_domain) {
		u->gm = u->fab->gm_id;
		u->domain = u->fab->gm_domain;
		adp_gm_change(&u->adp);
	}
	if (u->armed && now >= u->deadline) {
		u->armed = false;
		adp_timer_expired(&u->adp);
	}
	if (u->up) {
		(void)adp_poll(&u->adp);
	}
	for (unsigned n = 0; u->fd >= 0 && n < 64; ++n) {
		uint8_t frame[2048];
		ssize_t len = recv(u->fd, frame, sizeof frame, MSG_PEEK);
		if (len >= 15 && frame[14] != 0xfa &&
		    mbx_model_rx_full(&u->fab->model, frame, (size_t)len, 0)) {
			break; // leave it in the bounded socket queue; serve firmware first
		}
		len = recv(u->fd, frame, sizeof frame, 0);
		if (len < 15) {
			break;
		}
		if (frame[14] == 0xfa) {
			adp_rx(&u->adp, frame, (size_t)len);
		} else {
			(void)mbx_model_rx(&u->fab->model, frame, (size_t)len, 0);
		}
	}
}

void usb_control_stop(struct usb_control *u)
{
	atomic_store(&u->link_stop, true);
}

int usb_control_close_within(struct usb_control *u, unsigned budget_ms)
{
	int rc = 0;
	if (u->link_started) {
		atomic_store(&u->link_stop, true);
		u->link_started = false;
		rc = thread_join_within(u->link_thread, &u->link_end, budget_ms);
	}
	if (rc == 0 && u->link_fd >= 0) close(u->link_fd); // else still the worker's
	u->link_fd = -1;
	adp_set_enable(&u->adp, false);
	disconnect(u);
	u->fab->cfg.control_tx = NULL;
	u->fab->cfg.control_ctx = NULL;
	return rc;
}

void usb_control_close(struct usb_control *u)
{
	(void)usb_control_close_within(u, THREAD_END_FOREVER);
}
