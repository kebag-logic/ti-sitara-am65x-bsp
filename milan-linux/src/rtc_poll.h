// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// rtc_poll.h - run-to-completion polling of the AVB interface (mediad -Y,
// avb.env AVB_RTC_POLL_CPU; off by default). A prototype.
//
// One core polls every NAPI of the interface, RX flows and TX channels, in one
// loop, with the interface's interrupts held off while it does. What runs the
// loop is the kernel's: an io_uring SQPOLL thread pinned to the core, with a
// static NAPI list (IORING_REGISTER_NAPI, IO_URING_NAPI_TRACKING_STATIC,
// prefer_busy_poll). Each pass it polls every NAPI in list order, BUSY_POLL_BUDGET
// (8) packets each, so the list order is the priority: the class A flow first,
// then the queues of the lower classes by their TX channel's priority, then the
// RX flows no TX channel pairs with. No ring entries are submitted.
//
// - The driver's "combined-napi" private flag (am65-cpsw, ethcap 0040) has each
//   RX flow's NAPI serve the TX channel paired with it (the module parameter
//   combined_napi_flows), so one poll serves a queue's RX flow and TX channel.
//   Kernel-owned traffic (gPTP, MRP/MSRP, ATDECC, MAAP, best effort) stays on its
//   sockets; only its NAPIs are polled from the core. Without the flag the TX
//   channels' NAPIs are polled on their own.
// - Interrupts: each polled NAPI gets defer_hard_irqs 2 and gro_flush_timeout
//   200 us (NETDEV_CMD_NAPI_SET). A busy poll then leaves the interrupt masked and
//   arms the NAPI's timer, which each later pass pushes back: no interrupt and no
//   NAPI thread wake while the loop runs. If the loop stops for 200 us (stopped,
//   or preempted that long), the timer wakes the NAPI's thread, which polls on the
//   timer and then goes back to interrupts: the fallback is the normal path. The
//   core's own short preemptions (rcuc, ktimers: about 10 per second) stay under
//   it, so that they do not hand every queue to its thread on another core.
// - The loop sits at SCHED_FIFO 2, below everything else real-time on the core.
//   The core's rcuc, ktimers and irq_work threads go to FIFO 3 (the NAPI timer
//   expires in ktimers), and the polled NAPIs' threads leave the core, so that the
//   fallback runs elsewhere.
// - The core takes no pinned fair task. The fair server (the deadline server
//   that runs fair tasks starved by real-time ones, 50 ms per 1 s) would run it
//   and stop the loop for 50 ms each second. It cannot be narrowed below a tick
//   either: its runtime is charged at the tick (1 ms), and 20 us per 1 ms gave
//   1.2 ms holes every 50 ms. Short fair work (a kworker) only waits.
// - The XSK sockets' kicks (sendto, recvfrom on NEED_WAKEUP) are left out while
//   the loop polls their queues (xsk_set_polled): a kick would wake a NAPI thread.
//
// Start, then a tick every 100 ms from the main loop (it re-reads the NAPI IDs
// every second: an XSK bind or an ifdown/up renumbers them, and the list is then
// built again), and stop. Everything changed is put back at stop, and on a start
// that fails, which leaves the interrupt path as it was.

#ifndef MILAN_RTC_POLL_H
#define MILAN_RTC_POLL_H

#include <stdbool.h>
#include <stdint.h>

#define RTC_POLL_MAX_Q 16

struct rtc_poll_cfg {
	const char *ifname;
	int cpu;                // the polling core
	int hk_cpu;             // where the polled NAPIs' threads go (0)
	int xsk_tx, xsk_rx;     // the class A TX channel and RX flow (-x)
	bool class_a_only;      // poll the class A queue pair only
	void (*log)(int level, const char *fmt, ...);
};

// The interface's queues as the kernel names them (NETDEV_CMD_QUEUE_GET), by
// queue index; 0 for a queue with no NAPI ID.
struct rtc_poll_queues {
	unsigned n_rx, n_tx;
	uint32_t rx[RTC_POLL_MAX_Q], tx[RTC_POLL_MAX_Q];
};

// The NAPI IDs to poll, in order, into ids[] (at most max); their count.
// flow_of_tx[t]: the RX flow whose NAPI serves TX channel t, -1 for none (its
// own NAPI then). TX channels are taken from the highest (the class A channel
// under strict priority) down; each brings its serving flow, or its own NAPI;
// the RX flows left follow, from the highest down. class_a_only: the class A
// channel's and flow's NAPIs only. Duplicates and 0 IDs are left out.
unsigned rtc_poll_order(const struct rtc_poll_queues *q, const int *flow_of_tx, int xsk_tx, int xsk_rx,
			bool class_a_only, uint32_t *ids, unsigned max);

int rtc_poll_start(const struct rtc_poll_cfg *cfg);
void rtc_poll_tick(void);
void rtc_poll_stop(void);

#endif // MILAN_RTC_POLL_H
