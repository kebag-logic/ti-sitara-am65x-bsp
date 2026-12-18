// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// crf_rx.h - the CRF Media Clock Input's receive path (STREAM_INPUT 1, Milan
// v1.2 7.2.2): it receives the CRF stream milan-ctrld settled the sink on,
// while the input is started (Milan v1.2 5.3.8.7), tracks the media clock the
// stream carries, and counts it. It publishes that
// clock as a reference (media_clock.h): the board's media clock follows it
// while CLOCK_SOURCE is 1, the CRF input.
//
// A PDU of the bound stream is received (FRAMES_RX) whatever is in it. Its
// header is read as the AAF listener reads its own: a non-sequential
// sequence_num, a toggled mr (a media clock restart, IEEE 1722-2016 10.4.3), a
// set tu (10.4.5). A PDU in another format than the Milan CRF format the input
// runs (crf.h, Milan v1.2 Table 7.1) is UNSUPPORTED_FORMAT and goes no
// further; so is a Stream Data AVTPDU of the stream in another subtype, of
// which only the sequence_num is read (aaf.h, avtp_stream_peek), whether it
// comes on this path's socket or through the AAF listener (crf_rx_others). Each timestamp of a Milan PDU is a presentation time (10.4.13.1,
// 10.7: the talker's time plus the Max Transit Time): in the past on arrival it
// is LATE_TIMESTAMP, and still a point of the media clock (10.6: late stamps
// can recreate it); more than early_ns ahead it is EARLY_TIMESTAMP, too far in
// the future to process, and goes no further.
//
// "Synchronized on the media clock" (MEDIA_LOCKED, Milan v1.2 Table 5.6,
// whose definition is left to the implementation) is, here: the last
// LOCK_STEPS timestamps, PDU to PDU, each stepped by the nominal interval
// (timestamp_interval / base_frequency, 2 ms) times the sequence numbers
// between them, within STEP_TOL_NS. A step off that grid, a media clock
// restart, or no Milan PDU for interrupt_ns (STREAM_INTERRUPTED) ends the
// lock (MEDIA_UNLOCKED). While tu is set the steps are not judged, since the
// stamps may jump (10.4.5; 10.7, note 2): the grid is taken up again from the
// next stamp.
//
// The counters are zeroed each time the sink goes from not bound to bound
// (Milan v1.2 5.3.8.10).

#ifndef MILAN_CRF_RX_H
#define MILAN_CRF_RX_H

#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>

#include "datapath.h"
#include "gptp_time.h"
#include "media.h"
#include "media_clock.h"
#include "rxsock.h"
#include "shmblk.h"

#define CRF_RX_LOCK_STEPS 25u           // 50 ms of 2 ms steps on the grid
#define CRF_RX_STEP_TOL_NS 1000         // a step's tolerance: 500 ppm of 2 ms

// SPSC handoff from the listener's shared class-A XSK flow to crf-rx.
// Full frames are copied before UMEM release, retaining arrival time and
// binding generation. Packet-socket fallback is received directly by crf-rx
// and must never also be posted here. Caller owns the storage; start creates
// its eventfd before the producer starts, stop follows listener_stop.
#define CRF_RX_OTHERS 512u
#define CRF_RX_FRAME_BYTES 2048u
struct crf_rx_others {
	_Atomic uint64_t stream_id;     // the CRF input's bound stream, 0 for none
	_Atomic uint64_t dest_mac;      // its destination, set before stream_id
	atomic_uint head;               // the listener's
	atomic_uint tail;               // this path's
	atomic_uint dropped;
	atomic_uint generation;         // changes on every binding transition
	atomic_bool inline_rx;          // the listener's loop steps the input itself (crf_rx_step): no wake
	int wake;                      // eventfd + 1, zero for callers without a receiver
	struct {
		uint64_t stream_id;
		int64_t at;             // its arrival, gPTP time
		uint8_t seq;
		unsigned len;
		unsigned generation;
		uint8_t frame[CRF_RX_FRAME_BYTES];
	} e[CRF_RX_OTHERS];
};

void crf_rx_post_other(struct crf_rx_others *o, uint64_t stream_id, uint64_t dest_mac, uint8_t seq, int64_t at);
void crf_rx_post_frame(struct crf_rx_others *o, const uint8_t *frame, size_t len, int64_t at);

struct crf_rx_cfg {
	const char *ifname;             // the AVB interface (eth0)
	unsigned sink;                  // the STREAM_INPUT (the CRF input, after the AAF inputs)
	bool self_loop;                 // -X: the board's own CRF output, back through the MAC loopback
	int64_t early_ns;               // a stamp further ahead than this is EARLY_TIMESTAMP
	int64_t interrupt_ns;           // no Milan PDU for this long: STREAM_INTERRUPTED
	int rt_priority;
	int cpu;
	struct gptp_time *clk;
	const struct milan_dp *dp;
	struct media_ref *ref;          // the media clock it carries, for the board's timeline; NULL for none
	struct crf_rx_others *others;   // its PDUs the AAF listener receives; NULL for none
	bool loop;                      // milan-mediad -Z: no thread of its own, the listener's loop steps it
};

struct crf_rx_live {
	struct shmblk_hdr hdr;
	struct milan_media_crf r;
};

struct crf_run;

struct crf_rx {
	struct crf_rx_cfg cfg;
	pthread_t thread;
	bool threaded;                  // its receive thread runs (not cfg.loop, or crf_rx_spawn)
	struct crf_run *run;            // the receive path's state (crf_rx.c)
	pthread_t membership_thread;
	atomic_int membership_fd;
	int membership_ifindex;
	atomic_bool stop;
	struct rxsock_state rx;         // its receive socket's setup
	struct crf_rx_live live;
};

int crf_rx_start(struct crf_rx *x, const struct crf_rx_cfg *cfg);
// cfg.loop: what has come in now, taken without waiting, at most CRF_RX_STEP_MAX PDUs: called by the listener's
// loop, the input's only caller then. The same state machine as the thread's, minus its poll() and eventfd.
#define CRF_RX_STEP_MAX 16u
void crf_rx_step(struct crf_rx *x);
struct pf_set;
// The loop's prefetch (loop_prefetch.h): the receive path's state crf_rx_step() works on, not its frame buffer.
void crf_rx_lines(const struct crf_rx *x, struct pf_set *s);
// cfg.loop whose loop did not start (milan-mediad -Z, a start-up check failed): the input's own thread, as without
// -Z. The listener must have stopped stepping it first. 0, or an errno.
int crf_rx_spawn(struct crf_rx *x);
void crf_rx_stop(struct crf_rx *x);
void crf_rx_report(const struct crf_rx *x, struct milan_media_crf *out);

#endif // MILAN_CRF_RX_H
