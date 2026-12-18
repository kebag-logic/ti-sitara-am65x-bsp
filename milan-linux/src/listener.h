// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// listener.h - the AAF inputs of the USB-to-Milan bridge (issue #12): each
// plays the stream milan-ctrld settled its STREAM_INPUT on (ACMP, BIND_RX)
// into its run of the gadget's playback channels, so the host records them all
// with one capture of the gadget. A stopped input (STOP_STREAMING, or a BIND_RX
// with STREAMING_WAIT) plays and counts nothing until it is started again: it
// discards its stream's PDUs (Milan v1.2 5.3.8.7) and reads MEDIA_UNLOCKED.
//
// One thread and one receive socket serve every input: the socket takes the
// AAF PDUs of the stream destinations the inputs listen to, and each PDU goes
// to every input bound to its stream: several inputs may be bound to one
// stream, and each plays all of it. Input k's frames go to the USB
// channels after those of inputs 0..k-1 (channels[k] of them), through the
// playout (playout.h), at the media clock frame their presentation time
// names.
//
// Per input, with the Milan counters GET_COUNTERS serves (Milan v1.2 Table
// 5.6, media.h):
//
// * FRAMES_RX every PDU of its stream, SEQ_NUM_MISMATCH a sequence gap,
//   MEDIA_RESET a toggle of mr (IEEE 1722-2016 4.4.4.3), TIMESTAMP_UNCERTAIN tu
//   set (4.4.4.7), UNSUPPORTED_FORMAT a PDU in another format than the input's
//   (INT32, 48 kHz, channels[k]; another subtype too), LATE_TIMESTAMP a PDU after its presentation
//   time, EARLY_TIMESTAMP one more than 4 x PTO ahead, which is not played.
// * The stream is placed by its first timed PDU; after that each PDU lands 6
//   frames after the last. A PDU that would land more than a frame away is
//   placed afresh (`jumps`), and the playback is interrupted
//   (STREAM_INTERRUPTED, once for a run of jumps). No PDU for interrupt_ns
//   interrupts it too.
// * MEDIA_LOCKED once its stream is synchronized on the board's media clock,
//   whatever the CLOCK_SOURCE (Milan v1.2 Table 5.6): its last 8 PDUs landed
//   on the media clock, each where the last left off; and when the media clock
//   comes from this input, the timeline is locked to the input's current run
//   (media_clock.h). MEDIA_UNLOCKED once it is not: a jump, at that PDU; an
//   interruption, an mr toggle or an unbind; the timeline holding over or not
//   yet following this input's run. One each for each transition. The
//   playout's servo to the USB host is the host's, not the stream's
//   (playout.h, milan-dp's playout_locked): a host that has not settled leaves
//   the inputs locked.
//
// Every counter of an input is zeroed each time it goes from not bound to
// bound (5.3.8.10: `binds` in the datapath block).

#ifndef MILAN_LISTENER_H
#define MILAN_LISTENER_H

#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>

#include "datapath.h"
#include "gptp_time.h"
#include "media.h"
#include "media_clock.h"
#include "playout.h"
#include "rxsock.h"
#include "shmblk.h"

struct crf_rx_others;                   // crf_rx.h
struct crf_rx;
struct loop;                            // loop.h

// Milan v1.2 4.4.2.1: a Listener buffers received audio for up to 2 ms (the
// maximum presentation time offset) + 125 us + 1 us, its STREAM_INPUT
// buffer_length (5.3.3.4): milan-mediad's default -e for the AAF inputs
#define MILAN_LISTENER_BUFFER_NS 2126000

struct listener_cfg {
	const char *ifname;             // the AVB interface (eth0)
	unsigned n_streams;             // AAF inputs, sinks 0..n_streams-1
	unsigned channels[MILAN_MEDIA_MAX_AAF]; // each input's run of the gadget's channels
	uint32_t pto_ns;                // the talker side's PTO (-o); not the listener's window
	int64_t early_ns;               // EARLY_TIMESTAMP: a PDU stamped more than this ahead (-e)
	int64_t interrupt_ns;           // no PDU for this long: STREAM_INTERRUPTED
	int rt_priority;
	int cpu;
	bool self_loop;                 // -X: input k takes the board's own output k (MAC loopback)
	int xsk_queue;                  // AF_XDP on this RX queue (the AVTP flow), -1 for the packet socket
	struct playout *out;
	// the SK-AM62B-P1's headphone jack (milan-mediad -j), NULL for none: the
	// clusters of STREAM_PORT_INPUT jack_port past its input's run of USB
	// channels, jack_channels of them, play into this second playout's
	// channels 0..jack_channels-1, by the port's dynamic map only: no row, no
	// sound (the model's default map leaves them unmapped)
	struct playout *jack;
	unsigned jack_port;
	unsigned jack_channels;
	struct gptp_time *clk;
	const struct milan_dp *dp;
	// each input's media clock, published for the board's timeline
	// (media_clock.h): n_streams of them; NULL for none
	struct media_ref *refs;
	const struct media_clock *mc;   // the board's media clock; NULL for INTERNAL's
	// where an AAF PDU of the CRF input's stream goes, which the AF_XDP steering
	// brings here (crf_rx.h); NULL for none
	struct crf_rx_others *crf_others;
	// milan-mediad -Z (loop.h): the thread follows this loop's mode; once on, it spins to each tick instead of
	// sleeping, and one recvfrom per tick polls the class A RX NAPI. NULL: never
	struct loop *loop;
	// -Z: the CRF input the thread steps inline (crf_rx.h cfg.loop) while loop->crf_inline holds; NULL for none
	struct crf_rx *crf;
};

struct listener_live {
	struct shmblk_hdr hdr;
	struct milan_media_listener l[MILAN_MEDIA_MAX_AAF];
};

struct listener_filter;

struct listener {
	struct listener_cfg cfg;
	pthread_t thread;
	struct listener_filter *filter; // housekeeping worker owns socket reconfiguration
	struct xsk *xs;                 // the receive thread's AF_XDP socket, NULL for none: closed by listener_stop
	atomic_bool stop;
	struct rxsock_state rx;         // the receive socket's setup
	atomic_uint map_seq;            // the datapath block's map_seq the inputs route by
	struct listener_live live;
	struct media_clock clock;       // the listener thread's view of the board's media clock
};

int listener_start(struct listener *ls, const struct listener_cfg *cfg);
void listener_stop(struct listener *ls);
void listener_report(const struct listener *ls, struct milan_media_listener *out);

#endif // MILAN_LISTENER_H
