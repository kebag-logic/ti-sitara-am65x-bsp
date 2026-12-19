// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// talker.h - the talker of the USB-to-Milan bridge (issues #10 and #11): the
// AAF outputs, fed from the UAC2 gadget's capture PCM, and the CRF output.
//
// One thread runs every output on the board's media clock (media_clock.h),
// not on the USB host's: the slot of frames f to f + 5 is at gPTP time t =
// time_of(f). At each slot the thread takes 6 frames of every USB channel from
// the gadget, and sends one AAF PDU for each output that has a destination,
// stamped t + its PTO. At each 96th frame (Milan v1.2 7.3.2) it also sends the
// CRF PDU, its one timestamp that frame's t + its PTO.
//
// On CLOCK_SOURCE INTERNAL, frame f is at f x 1e9 / 48 000 ns, so the slots
// are on the absolute 125 us grid and the bridge's sample clock has the same
// phase as any other entity that derives its media clock from gPTP this way:
// the timestamps step by exactly 125 000 ns and 2 000 000 ns, whatever the
// host does. Following a media clock input, they step by six and 96 of that
// input's samples, and the level servo brings the USB host's rate to it. A
// media clock restart, a new epoch of the timeline, toggles mr in every
// stream from that slot on, and MEDIA_RESET counts it (Milan v1.2 Table 5.4).
//
// What each output carries is its STREAM_PORT_OUTPUT dynamic maps' (datapath.h
// output_maps; Milan v1.2 5.3.9.1): channel j of output s carries USB channel
// offset(p) + c for a row {s, j, c, 0} of port p, the clusters of port p being
// output p's run of USB channels (output 0 the first channels[0], output 1 the
// next channels[1], ...). A channel no row names carries silence. The talker
// reads the maps every 10 ms and sends by a new map from the next slot on, the
// streams running on: their sequence numbers, timestamps and mr carry on, and
// only the channels whose source changed change. Until milan-ctrld publishes a
// map, each output carries its own run.
//
// A port's map may also name clusters past its run (talker_tap below): the
// SK-AM62B-P1's microphone, then the USB loopback's two (loopback.h). Their
// descriptor offsets are fixed by the model, whatever runs: on the SK, Jack In
// is cluster 8 and the loopback 9 and 10, microphone or none. The tap channels
// in the talker's buffer are packed by the taps present, in the model's order,
// so a cluster is not found by subtracting the run: with no microphone the
// loopback's cluster 9 reads the buffer's channel 0, and cluster 8, which no tap
// feeds, is silent. Each tap's place among the clusters is its from_end
// (talker_tap below). The default map names none of them.
//
// With a loopback (talker_loopback below), the host's frames also go back to
// the host: the slots run while the host sends, whether or not an output
// streams, and each slot's frames are handed to the loopback as they are taken.
//
// Each output's PTO is the one a controller set (SET_STREAM_INFO, the datapath
// block's pto_ns), else pto_ns here (Milan v1.2 5.3.7.6: 2 ms on the board). A
// new PTO starts its stream over; it only comes while the output is stopped,
// since AECP refuses SET_STREAM_INFO on a streaming one (STREAM_IS_RUNNING).
//
// After a discontinuity of gPTP time, every PDU carries tu until gPTP has
// been stable for a hold (IEEE 1722-2016 4.4.4.7, which Milan v1.2 4.3.5.2
// makes a "shall"): 0.25 s after a clean handover from one grandmaster to
// another in the datapath block (Milan v1.2 Annex B.1.1); 2 s after any other
// grandmaster change (one found, one lost, or any while flexptpd's block
// cannot be read), a step the time model detects or a step of the PHC
// flexptpd counts. With no grandmaster tu clears after the 2 s, as before.
// Each change the talker's thread reads counts, also while no output streams
// if the USB loopback keeps the thread running (-u): a link loss that makes
// this system its own grandmaster, then finds the other again, holds tu 2 s
// from the return. A thread stopped with its outputs sees no change
// meanwhile: under the grandmaster they stopped with they start again with no
// tu; first started under a steady one, none either, as before.
// TIMESTAMP_UNCERTAIN
// counts those intervals. flexptpd's count is read at every slot
// (gptp_time.h), so the PDUs of the slot a step comes in carry tu, before the
// time model has measured the step.
//
// Once the time model has taken a step that flexptpd counted, forward or back
// and whatever its size, the slots start over in place on the new time. The
// stream counters and the sequence numbers run on. INTERNAL is gPTP time's own
// 125 us grid, so the media clock restarts: every output, the CRF output too,
// toggles mr once and counts MEDIA_RESET with the first PDU sent so (IEEE
// 1722-2016 4.4.4.3). A step that no count tells of (no flexptpd, no PHC) does
// the same if it is large: back by more than 1 ms, ahead by more than 50 ms.
// A slew moves gPTP time by less, and restarts nothing.
// A restart less than eight PDUs after a toggle waits for the output's ninth.
//
// Each slot's PDUs are sent lead_ns before its slot time (125 us on the board,
// one class A interval): the thread wakes then, never sooner, and a wake up to
// lead_ns late still sends them by the slot's time. Their presentation time is
// the time they are sent for, lead_ns before the slot, plus fixed_delay_ns
// plus the PTO. The time sent for is the talker's estimate of when a PDU
// crosses its ingress. A PDU leaves later, by the wake's latency, the slot's
// build and the shaper, which spreads a slot's PDUs over most of the class
// interval; Milan v1.2 5.3.7.6 adds a fixed delay of 0 to 125 us for that. A
// Listener takes a PDU presented no sooner than it arrives and at most the PTO
// plus 126 us after (IEEE 1722-2016 4.3.3, 4.4.4.5; Milan v1.2 4.3.5.2,
// 4.4.2.1). One that never leaves before its time keeps to the second at any
// fixed delay up to 125 us, and one that leaves up to the PTO plus the fixed
// delay after its time to the first. With the board's lead and fixed delay
// both 125 us, the presentation time is the slot's time plus the PTO. A PDU
// that leaves more than late_ns after its slot time is late.
//
// A wake later than a slot owes the slots it missed, and they go out paced:
// on a schedule of one slot per 125 us less the pace, so each stream leaves
// about as a credit-based shaper of its own would send it (IEEE
// 802.1Q-2018 34.6.1, one frame per class A interval, 35.2.2.8.4). That shaper
// lets a frame go early by the credit it holds at most, hiCredit / idleSlope =
// maxInterferenceSize / portTransmitRate (Annex L): the pace is that, a
// 1522-octet frame's time on the link (talker_pace_ns), 12.176 us at 1 Gb/s.
// The pace spaces the talker's sends at its pacing check, before the kernel's
// path; what the kernel and the driver add after that is theirs. At the check,
// each gap is at least the spacing less 20 us, and ten slots span at least
// nine spacings less 1 us: at 1 Gb/s at most 9 PDUs of a stream in any 1 ms.
// The schedule forgives a wait up to 20 us late; the window can delay later
// slots and slow recovery (pace.h). The class's own
// shaper (cbs_qdisc.h) does not do this: it shapes the class's aggregate, at
// the sum of its reservations, and a burst of one stream fits under it.
//
// The servo (servo.h) steers the host, through the gadget's feedback, until
// the buffer holds level_target frames at each slot's wake. That level is the
// bridge's share of the latency: a frame waits about level_target / 48 000 s
// between its USB packet and its PDU (48 frames = 1 ms), and lead_ns more
// before its slot time.
//
//   PRIMING  after a start or a pause: silence goes out, nothing is read,
//            until the buffer holds level_target frames
//   RUNNING  6 frames a slot; the servo runs. A slot with fewer than 6 frames
//            waiting goes out with silence (an underrun); frames past
//            level_max are dropped (an overrun)
//   IDLE     the host sent nothing for 10 ms: silence, pitch back to nominal,
//            and PRIMING again on the first frame
//
// An output streams while milan-ctrld publishes a MAAP destination for its
// source (the datapath block), and, when SRP runs, while it holds a licence.

#ifndef MILAN_TALKER_H
#define MILAN_TALKER_H

#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "audio_src.h"
#include "datapath.h"
#include "gptp_time.h"
#include "media.h"
#include "media_clock.h"
#include "shmblk.h"

// Clusters past a STREAM_PORT_OUTPUT's run: sources of the talker's slots
// besides the USB channels. Read once a slot while the talker runs, on the
// talker's thread, so read() never waits; a tap is read after the slot's
// frames went to the loopback.
struct talker_tap {
	unsigned channels;
	// Where its clusters are. 0: right after the taps before it (the first
	// tap's right after the run). n: its first cluster is the port's n-th from
	// the last, the port's count as milan-ctrld publishes it (datapath.h
	// milan_dp_out_map clusters), so the model numbers it whatever taps come
	// before: a cluster between them that no tap feeds (Jack In with no
	// capture) is silent, and a model without room for it gives it none.
	unsigned from_end;
	// Frames of media clock frames f .. f + frames - 1, `channels` wide,
	// interleaved; silence where it has none.
	void (*read)(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames);
	// The talker starts its slots again (after none of its outputs streamed).
	void (*restart)(struct talker_tap *t);
	// Set by the talker before each read(): how many frames late its slot is
	// at that read, and whether slots were skipped before this one. A tap with
	// a source on its own clock (the microphone) holds more frames by that
	// much: they are not an excess (talker.c, as for the USB channels).
	long late;
	bool skipped;
};
#define TALKER_MAX_TAPS 2u
#define TALKER_MAX_TAP_CHANNELS 4u

// Where the host's frames go besides the outputs, on the talker's thread, so
// write() never waits. usb holds frames f .. f + frames - 1 of the media
// clock, usb_channels wide, interleaved; NULL for a slot that took none (the
// host sends nothing, or the talker primes).
struct talker_loopback {
	void (*write)(struct talker_loopback *l, int64_t f, const int32_t *usb, unsigned frames, unsigned usb_channels);
};

struct talker_cfg {
	const char *ifname;             // where the PDUs go: the AVB interface, eth0
	int priority;                   // SO_PRIORITY, the class A traffic class, and the PCP (3)
	unsigned n_streams;             // AAF outputs, sources 0..n_streams-1
	unsigned channels[MILAN_MEDIA_MAX_AAF]; // each output's run of USB channels
	unsigned usb_channels;          // the gadget's capture channels, at least their sum
	bool crf;                       // send the CRF output, source n_streams
	unsigned frames_per_pdu;        // 6: class A at 48 kHz
	uint32_t pto_ns;                // the outputs' default presentation time offset
	uint32_t fixed_delay_ns;        // added to every PDU's presentation time with its PTO (-F, 0 to 125 us)
	unsigned level_target;          // frames
	unsigned level_max;             // frames
	int64_t late_ns;                // a PDU sent later than this after its slot is late
	int64_t lead_ns;                // each slot's PDUs are sent this long before its slot time (-w)
	int64_t pace_ns;                // no slot's PDUs leave sooner than SLOT_NS - this after the last
	                                // slot's: talker_pace_ns() of the link's rate, or -G (0: off)
	int rt_priority;                // SCHED_FIFO of the talker thread
	int cpu;                        // its CPU, -1 for any
	uint64_t src_mac;               // -X: the frames' source MAC instead of the entity's (0: the entity's)
	int xsk_queue;                  // AF_XDP on this TX queue (the class A channel), -1 for the packet socket
	void (*say)(int level, const char *fmt, ...); // where a failed AF_XDP open is logged, NULL for nowhere
	struct audio_src *src;
	struct gptp_time *clk;
	const struct milan_dp *dp;
	const struct media_clock *mc;   // the board's media clock (media_clock.h); NULL for INTERNAL's
	// the clusters past STREAM_PORT_OUTPUT tap_port's run, at most
	// TALKER_MAX_TAP_CHANNELS channels in all; none when n_taps is 0
	struct talker_tap *taps[TALKER_MAX_TAPS];
	unsigned n_taps;
	unsigned tap_port;
	// the last clusters of port tap_port the model gives an end-anchored tap
	// (the loopback's two), reserved whether or not that tap runs: no tap
	// placed after the run ever takes them
	unsigned tap_end_reserved;
	struct talker_loopback *loopback; // NULL for none
};

// What the talker thread reports, under a sequence counter of its own.
struct talker_live {
	struct shmblk_hdr hdr;
	struct milan_media_talker t[MILAN_MEDIA_MAX_AAF];
	struct milan_media_crf_tx x;
	uint32_t crf_pto_ns;            // the CRF output's PTO
	uint32_t map_seq;               // the datapath block's map_seq of the routes in use
};

// What the talker knows of gPTP's stability (talker.c uncertain): the
// grandmaster, the time model's step count and flexptpd's count of the PHC's
// steps it last saw, and until when its PDUs carry tu, in CLOCK_MONOTONIC ns
struct talker_uncertainty {
	bool seen;
	uint64_t gm_id;
	uint32_t steps;
	uint32_t phc_steps;
	int64_t until_ns;
};
struct talker {
	struct talker_cfg cfg;
	pthread_t thread;
	atomic_bool stop;
	struct talker_live live;
	struct talker_uncertainty uncertainty;  // the talker thread's own
	struct media_clock clock;       // the talker thread's view of the board's media clock
	atomic_int_least64_t pace_ns;   // the pace in force: cfg's, then talker_set_pace()'s
};

// Start the talker thread. 0, or an errno.
int talker_start(struct talker *tk, const struct talker_cfg *cfg);
void talker_stop(struct talker *tk);
// A consistent copy of what the talker reports, into the media block: its
// n_streams outputs, the CRF output and its PTO, and the map_seq it sends by.
void talker_report(const struct talker *tk, struct milan_media *m);
// The pace on a link of link_bps (talker.h above): a MAX_FRAME_OCTETS frame's
// time on it, in ns, rounded down; 0 for no rate.
int64_t talker_pace_ns(uint64_t link_bps);
// A new pace from the next slot on: the link's rate changed.
void talker_set_pace(struct talker *tk, int64_t pace_ns);

#endif // MILAN_TALKER_H
