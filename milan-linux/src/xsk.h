// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// xsk.h - AF_XDP sockets for the media plane's streams, without libbpf.
//
// Strict priority: talker on TX queue 3 (the class A channel); shared class-A
// listener: RX flow 2. Zero-copy RX is enabled only on flow 2 (zc_rx_flows=4);
// the TX3 socket must not take RX3's reserved traffic, and the driver lets
// AF_XDP transmit on the class A channel only (ethcap 0027). The XDP program redirects AVTP
// Stream Data (<0x80), including AAF and CRF, only on the selected RX flow.
// The listener demuxes CRF to crf-rx. Other queues and control subtypes pass
// to the stack. Packet-socket fallback remains available.
// The program is attached by a BPF link and detached when the socket closes,
// or when the process dies.
//
// The umems are in 2 MiB pages when the kernel has them reserved (hugepages=
// on the "ethcap" label), else in 4 KiB pages.

#ifndef MILAN_XSK_H
#define MILAN_XSK_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define XSK_CHUNK 2048u                 // a TX frame's room in the umem (RX: 4 KiB)

struct xsk;

// A TX socket on queue `qid` of `ifname`. NULL with errno, and the step that
// failed in *step.
struct xsk *xsk_tx_open(const char *ifname, unsigned qid, const char **step);
// Post n frames (copied into the umem) and kick once; the frames posted, which
// is fewer when the ring or the umem is full.
unsigned xsk_tx_send(struct xsk *x, const uint8_t *const *frames, const size_t *lens, unsigned n);

// An RX socket on queue `qid` of `ifname` with the steering program attached.
struct xsk *xsk_rx_open(const char *ifname, unsigned qid, const char **step);
// Up to `max` received frames: their data and lengths, valid until
// xsk_rx_release(). 0 when none waits.
unsigned xsk_rx_peek(struct xsk *x, const uint8_t **frames, size_t *lens, unsigned max);
// Give the frames xsk_rx_peek() returned back to the kernel.
void xsk_rx_release(struct xsk *x, unsigned n);
// Frames the kernel dropped: its ring or fill ring was full (XDP_STATISTICS).
uint64_t xsk_rx_drops(const struct xsk *x);

// rtc_poll.h: while a polling loop serves the sockets' queues, no kick (sendto, recvfrom) is made on a
// zero-copy socket; the loop takes the descriptors on its next pass. A kick would wake a NAPI thread.
void xsk_set_polled(bool polled);

// Busy mode, milan-mediad -Z (rtc_poll.h "socket" mode): the socket's own calls poll the NAPI of its RX queue,
// in the calling thread (SO_PREFER_BUSY_POLL 1, SO_BUSY_POLL 1, SO_BUSY_POLL_BUDGET 64; net/xdp/xsk.c, sendmsg and
// recvmsg). It replaces xsk_set_polled() for this socket: xsk_tx_send() then makes exactly one sendto per call,
// xsk_rx_release() none. Returns the NAPI id the socket polls (SO_INCOMING_NAPI_ID, set by the bind), or 0 with
// errno, the socket then left as it was. `on` false clears the mode; 0.
unsigned xsk_set_busy(struct xsk *x, bool on);
// The NAPI id the socket's queue has (SO_INCOMING_NAPI_ID), 0 for none or on error.
unsigned xsk_napi_id(const struct xsk *x);
// Busy mode, a slot with no PDU: the completions taken back, and one sendto, the poll.
void xsk_tx_poll(struct xsk *x);
// Busy mode: one recvfrom(MSG_DONTWAIT), the poll that receives into the ring and refills from the fill ring.
void xsk_rx_poll(struct xsk *x);

struct pf_set;
// milan-mediad -Z, the prefetch (loop_prefetch.h): what the next xsk_tx_send() of n frames of lens[] will touch. The
// TX ring's producer and consumer and its next n descriptors, the completion ring's and its next entries, and the
// umem chunks the send will copy into, as it will pick them (the completions it reaps, the last first, then the free
// stack's top): chunks the device has given back, which it no longer reads.
void xsk_tx_lines(const struct xsk *x, const size_t *lens, unsigned n, struct pf_set *s);
// The same for the next receive of up to n frames: the RX ring's consumer and producer and its next n descriptors,
// the fill ring's producer and the n entries the release will write, and of the frames the RX ring's producer has
// already handed over (acquire), the first `head` bytes. No frame the device may still write is touched.
void xsk_rx_lines(const struct xsk *x, unsigned n, size_t head, struct pf_set *s);

bool xsk_zero_copy(const struct xsk *x);
bool xsk_huge_pages(const struct xsk *x);
void xsk_close(struct xsk *x);

#endif // MILAN_XSK_H
