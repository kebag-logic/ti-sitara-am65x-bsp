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
#include <stddef.h>
#include <stdint.h>

#define RTC_POLL_MAX_Q 16

struct loop;                    // loop.h

struct rtc_poll_cfg {
	const char *ifname;
	int cpu;                // the polling core
	int hk_cpu;             // where the polled NAPIs' threads go (0)
	int xsk_tx, xsk_rx;     // the class A TX channel and RX flow (-x)
	bool class_a_only;      // poll the class A queue pair only
	void (*log)(int level, const char *fmt, ...);
	// "socket" mode (milan-mediad -Z, loop.h): no poller thread and no io_uring. The talker and the listener loop
	// poll their own AF_XDP sockets (busy mode, xsk.h): the talker's queue xsk_tx through RX flow xsk_tx's NAPI,
	// which the combined-napi map has serve TX channel xsk_tx too (combined_napi_flows -1,-1,-1,3 for queue 3),
	// the listener's through RX flow xsk_rx's. Both NAPIs get defer_hard_irqs 2 and RTC_POLL_SOCKET_HOLDOFF_NS,
	// their threads go to hk_cpu (the fallback, counted), the talker's read back against the listener's priority
	// (rtc_poll_fallback_prio; avb-irq.sh napi places it), and rcuc, ktimers and irq_work of both loop CPUs one above the
	// loops. The map and the flag go in before the sockets bind (rtc_poll_socket_prepare); start reads them back,
	// checks the sockets' NAPI ids against their RX queues', and that no other thread of the process may run on a
	// loop CPU; any check failing undoes everything, the map and the flag too (the caller then runs without the
	// loops). `cpu` is unused.
	bool sockets;
	int tx_cpu, rx_cpu;     // the talker's and the listener's loop CPUs
	int loop_prio;          // the loops' highest SCHED_FIFO priority
	struct loop *loops[2];  // the talker's and the listener's, published (loop.h)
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

// The map combined_napi_flows of socket mode: TX channel xsk_tx served by RX flow xsk_tx's NAPI, the others by
// their own, n entries ("-1,-1,-1,3,-1,-1,-1,-1" for queue 3 of 8), into buf; false if it does not fit.
bool rtc_poll_socket_map(int xsk_tx, unsigned n, char *buf, size_t len);

// Socket mode, before the sockets bind. The driver gives a NAPI a new id each time it switches it off and on
// (netif_napi_add keeps no id across napi_disable/napi_enable, net/core/dev.c), and an AF_XDP socket keeps the id
// its queue's RX NAPI had when it bound (net/xdp/xsk.c, xsk_bind). Setting the combined-napi flag switches the
// paired NAPIs off and on, so the map and the flag go in first; the binds follow (the listener's zero-copy bind
// restarts the RX channel and renumbers every RX flow, so the talker binds after it, milan_mediad.c). What is
// changed is put back by rtc_poll_stop. 0, or a negative errno (logged, everything put back).
int rtc_poll_socket_prepare(const char *ifname, int xsk_tx, void (*log)(int level, const char *fmt, ...));
// The step for the map now and the flag's state: the driver reads the map only when the flag is set or the port
// opens, so a flag already on with another map would leave that map in force (refused).
enum rtc_poll_prep { RTC_POLL_PREP_NONE, RTC_POLL_PREP_FLAG, RTC_POLL_PREP_MAP_FLAG, RTC_POLL_PREP_REFUSE };
enum rtc_poll_prep rtc_poll_prepare_step(const char *map_now, bool flag_on, const char *want);

// Socket mode's hold-off, each loop socket's NAPI's gro_flush_timeout. With SO_PREFER_BUSY_POLL and
// defer_hard_irqs, every busy poll the loop makes (its sendto, its recvfrom) ends with the interrupt still masked
// and the NAPI's timer armed for this long (busy_poll_stop, napi_complete_done, net/core/dev.c); the next busy
// poll pushes it back. It bounds the longest gap between two of a loop's busy polls before napi_watchdog hands
// the queue to the NAPI's thread, so the hand-over after a real stop; it adds nothing while the loop runs.
// irq_suspend_timeout is epoll's alone and stays 0. 200 us left the talker (one send per 125 us) 75 us: a tick
// on its core with ktimers' softirqs (FIFO above the loops, 20-70 us) passed it, and the queue went to the
// thread for 1-18 ms (arm L trace, 12-18). 2 ms holds through that many times over.
#define RTC_POLL_SOCKET_HOLDOFF_NS 2000000u

// Socket mode: the SCHED_FIFO priority the talker socket's NAPI thread, the fallback on hk_cpu, should have, from
// its policy and priority and the listener socket's NAPI thread's. The listener's priority when that one is
// real-time (avb-irq.sh napi gives RX flow AVB_NAPI_RX_FLOW AVB_NAPI_PRIO, 68); otherwise loop_prio - 2, where
// avb.env puts AVB_NAPI_PRIO under the listener loop (at least 1). 0 when the thread already is real-time there
// or above. Read back only, a warning when not 0: avb-irq.sh napi places the thread (AVB_LOOPS), the one owner of
// every NAPI thread's place.
int rtc_poll_fallback_prio(int policy, int prio, int listener_policy, int listener_prio, int loop_prio);

int rtc_poll_start(const struct rtc_poll_cfg *cfg);
// Every 100 ms. Socket mode: every 10 s, each loop's work per slot (p50, p99.9, max) and passes, its involuntary
// switches (preemptions) and its NAPI thread's voluntary ones (the fallback's runs), its passes over
// AVB_LOOP_SLOW_US, 100 and 150 us with its core's cycles per us, its spin's prefetches made and skipped
// (loop_prefetch.h) and the system calls it made but its socket's, and each slow pass recorded since as a line of
// PROF_FILE (loop_prof.h); once when a loop stops making passes, and once when its socket's NAPI id no longer is its
// queue's; once how each loop's PMU counters were opened, and whether it prefetches.
void rtc_poll_tick(void);
void rtc_poll_stop(void);

#endif // MILAN_RTC_POLL_H
