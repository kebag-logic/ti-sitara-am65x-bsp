// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cbs_qdisc.h - the class A credit-based shaper's idle slope, set through
// the Linux cbs qdisc.
//
// SRP admits each declared Talker's bandwidth, and the firmware publishes
// their sum as the idle slope of the class A credit-based shaper
// (IEEE 802.1Q-2018 34.3 and 8.6.8.2, Milan v1.2 4.3.3.2). On the board,
// avb-shaper.sh puts a cbs qdisc on class A's TX queue, offloaded to the
// CPSW's per-priority shaper (the kernel's ethcap patch 0011). milan-ctrld -Q
// names that qdisc by its parent class. cbs_qdisc_set() then changes its idle
// slope each time the published one changes, as "tc qdisc change ... cbs"
// does (RTM_NEWQDISC). The offload flag stays the qdisc's own, read when it is
// opened, so a test's software cbs is driven the same way.
//
// Tested by tests/run-netns-shaper.sh.

#ifndef MILAN_CBS_QDISC_H
#define MILAN_CBS_QDISC_H

#include <stdbool.h>
#include <stdint.h>

// No frame is longer than a VLAN-tagged maximum-size frame, 1522 octets: the
// largest that can be on the link when a class A frame is due, IEEE 802.1Q-2018
// Annex L's maxInterferenceSize, for the class's shaper here and for each
// stream's in the talker (talker_pace_ns)
#define MAX_FRAME_OCTETS 1522

struct cbs_qdisc {
	int fd;             // the NETLINK_ROUTE socket, -1 when closed
	int ifindex;
	uint32_t parent;    // the class the cbs qdisc hangs off, a tc handle
	uint8_t offload;    // the qdisc's own offload flag
	uint32_t idle_bps;  // its idle slope when opened, b/s
	uint32_t seq;       // the last request's sequence number
};

// "MAJ:MIN" in tc's notation (hex) as a handle, e.g. "100:2" = 0x01000002.
// Returns false if the text is not one.
bool cbs_qdisc_parse_parent(const char *text, uint32_t *parent);

// Opens rtnetlink and finds the cbs qdisc whose parent is `parent` on
// `ifname`, with its offload flag and idle slope. Returns 0, or a negative
// errno: -ENODEV for no such interface, -ENOENT for no cbs qdisc there.
int cbs_qdisc_open(struct cbs_qdisc *q, const char *ifname, uint32_t parent);

// Sets the idle slope to idle_bps on a link of link_bps, with the send slope
// and credits 802.1Q-2018 Annex L derives from it. Returns 0, or the
// kernel's negative errno.
int cbs_qdisc_set(struct cbs_qdisc *q, uint32_t idle_bps, uint32_t link_bps);

void cbs_qdisc_close(struct cbs_qdisc *q);

#endif
