// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// crf_rx.c - see crf_rx.h.

#define _GNU_SOURCE
#include "thread_best_effort.h"
#include "crf_rx.h"
#include "loop_prefetch.h"

#include <arpa/inet.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/if_packet.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <poll.h>
#include <sched.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/eventfd.h>
#include <unistd.h>

#include "aaf.h"
#include "crf.h"

#define CHECK_NS 10000000               // the datapath block is read every 10 ms
#define REPORT_NS 100000000             // the report is published every 100 ms

enum cstate { C_NONE, C_WAITING, C_RUNNING };

static void live_update(struct crf_rx *x, const struct milan_media_crf *r)
{
	shmblk_begin(&x->live);
	x->live.r = *r;
	if (media_diagnostics)
		x->live.r.milan.sample_ns = milan_mono_ns();
	shmblk_end(&x->live);
}

void crf_rx_report(const struct crf_rx *x, struct milan_media_crf *out)
{
	struct crf_rx_live copy;
	if (shmblk_snapshot(&x->live, &copy, sizeof copy)) {
		*out = copy.r;
	}
}

static bool sink_of(const struct crf_rx *x, struct milan_dp_sink *k)
{
	struct milan_dp dp;
	if (!milan_dp_snapshot(x->cfg.dp, &dp)) {
		return false;
	}
	return milan_dp_sink_view(&dp, x->cfg.sink, x->cfg.self_loop, k);
	return true;
}

// The stream's frames only: its destination, AVTP, a Stream Data subtype
// (under 0x80: CRF, or another, counted as another format), tagged or not.
static int set_filter(int fd, uint64_t mac)
{
	uint32_t hi = (uint32_t)(mac >> 16);
	uint32_t lo = (uint32_t)(mac & 0xFFFFu);
	struct sock_filter f[] = {
		/* 0 */ BPF_STMT(BPF_LD | BPF_W | BPF_ABS, 0),
		/* 1 */ BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, hi, 0, 12),
		/* 2 */ BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 4),
		/* 3 */ BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, lo, 0, 10),
		/* 4 */ BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 12),
		/* 5 */ BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x8100, 0, 4),
		/* 6 */ BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 16),
		/* 7 */ BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x22F0, 0, 6),
		/* 8 */ BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 18),
		/* 9 */ BPF_JUMP(BPF_JMP | BPF_JA, 2, 0, 0),
		/* 10 */ BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x22F0, 0, 3),
		/* 11 */ BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 14),
		/* 12 */ BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, 0x80, 1, 0),
		/* 13 */ BPF_STMT(BPF_RET | BPF_K, 0xFFFF),
		/* 14 */ BPF_STMT(BPF_RET | BPF_K, 0),
	};
	struct sock_fprog prog = {sizeof f / sizeof f[0], f};
	return setsockopt(fd, SOL_SOCKET, SO_ATTACH_FILTER, &prog, sizeof prog);
}

static void membership(int fd, int ifindex, uint64_t mac, bool add)
{
	struct packet_mreq mr = {.mr_ifindex = ifindex, .mr_type = PACKET_MR_MULTICAST, .mr_alen = 6};
	for (int i = 5; i >= 0; --i) {
		mr.mr_address[i] = (uint8_t)mac;
		mac >>= 8;
	}
	(void)setsockopt(fd, SOL_PACKET, add ? PACKET_ADD_MEMBERSHIP : PACKET_DROP_MEMBERSHIP, &mr, sizeof mr);
}

// Multicast operations may wait for RTNL. This ordinary-policy worker owns
// them and the socket filter. A stopped stream retains its bound membership;
// the receive thread keeps draining it but counts no packets until START.
static void *membership_main(void *arg)
{
	struct crf_rx *x = arg;
	uint64_t current = 0;
	thread_make_best_effort("milan-crf-mcast");
	while (!atomic_load(&x->stop)) {
		int fd = atomic_load_explicit(&x->membership_fd, memory_order_acquire);
		struct milan_dp_sink k;
		if (fd >= 0 && sink_of(x, &k)) {
			uint64_t mac = k.bound ? k.dest_mac : 0;
			if (mac != current) {
				if (mac) membership(fd, x->membership_ifindex, mac, true);
				(void)set_filter(fd, mac);
				if (current) membership(fd, x->membership_ifindex, current, false);
				current = mac;
			}
		}
		usleep(10000);
	}
	return NULL;
}

// The lock on the stream's media clock (MEDIA_LOCKED), and the end of the
// board's reference to it when it ends (media_clock.h)
static void set_locked(struct crf_rx *x, struct milan_media_crf *r, bool locked)
{
	if (!locked && x->cfg.ref != NULL) {
		media_ref_unlock(x->cfg.ref);
	}
	if (locked && !r->locked) {
		r->media_locked++;
		r->milan.value[MILAN_SI_MEDIA_LOCKED]++;
	} else if (!locked && r->locked) {
		r->media_unlocked++;
		r->milan.value[MILAN_SI_MEDIA_UNLOCKED]++;
	}
	r->locked = locked;
}

// The media clock the stream carries, as its timestamps lay it out.
struct grid {
	bool have;                      // a last stamp to step from
	uint8_t seq;                    // its PDU's sequence_num
	uint64_t ts;                    // the last timestamp of that PDU
	unsigned steps;                 // steps on the grid in a row
	uint64_t run_ts;                // the first stamp of the current run, and
	uint64_t run_events;            // the events since it, at the nominal step
};

// no Milan PDU of the stream processed for interrupt_ns (Milan v1.2 Table 5.6
// STREAM_INTERRUPTED): unlocked, and waiting for the next to start the grid over
static void interrupt(struct crf_rx *x, struct milan_media_crf *r, enum cstate *state, bool *have_seq,
		      struct grid *g)
{
	// The binding poll precedes the receive wait. Revalidate at expiry:
	// UNBIND_RX/STOP_STREAMING is not packet loss on a receiving stream.
	struct milan_dp_sink k;
	if (!sink_of(x, &k) || !milan_dp_sink_receives(&k) ||
	    k.stream_id != r->stream_id || k.binds != r->milan.binds) {
		return;
	}
	r->stream_interrupted++;
	r->milan.value[MILAN_SI_STREAM_INTERRUPTED]++;
	set_locked(x, r, false);
	r->active = 0;
	*state = C_WAITING;
	*have_seq = false;
	g->have = false;
	live_update(x, r);
}

// A Stream Data AVTPDU of the stream in a subtype other than CRF, arrived at
// gPTP time `at`: received (FRAMES_RX), its sequence_num read, which every
// stream header has, and in a format other than the input's (Milan v1.2 Table
// 5.6, UNSUPPORTED_FORMAT), so it goes no further. It has no CRF stamp: its
// events are placed by its arrival. last_rx: the last Milan PDU processed.
static void other_pdu(struct crf_rx *x, struct milan_media_crf *r, struct milan_obs *obs, enum cstate *state,
		      bool *have_seq, uint8_t *last_seq, int64_t last_rx, struct grid *g, uint8_t seq, int64_t at)
{
	r->pdus++;
	milan_count_pdu(&r->milan, MILAN_SI_FRAMES_RX);
	if (*have_seq && seq != (uint8_t)(*last_seq + 1u)) {
		r->seq_mismatch++;
		media_diag_note(x->cfg.sink, MEDIA_RX_SEQ_GAP, 1);
		milan_obs_note(obs, &r->milan, MILAN_SI_SEQ_NUM_MISMATCH, at);
	}
	*last_seq = seq;
	*have_seq = true;
	r->unsupported_format++;
	milan_obs_note(obs, &r->milan, MILAN_SI_UNSUPPORTED_FORMAT, at);
	if (*state == C_RUNNING && at - last_rx > x->cfg.interrupt_ns) {
		interrupt(x, r, state, have_seq, g);
	}
}

void crf_rx_post_other(struct crf_rx_others *o, uint64_t stream_id, uint64_t dest_mac, uint8_t seq, int64_t at)
{
	uint64_t bound = atomic_load_explicit(&o->stream_id, memory_order_acquire);
	if (bound == 0u || stream_id != bound || dest_mac != atomic_load_explicit(&o->dest_mac, memory_order_relaxed)) {
		return;
	}
	unsigned h = atomic_load_explicit(&o->head, memory_order_relaxed);
	if (h - atomic_load_explicit(&o->tail, memory_order_acquire) >= CRF_RX_OTHERS) {
		atomic_fetch_add_explicit(&o->dropped, 1, memory_order_relaxed);
		return;                 // a flood of them: counted as far as the slots go
	}
	o->e[h % CRF_RX_OTHERS].stream_id = stream_id;
	o->e[h % CRF_RX_OTHERS].at = at;
	o->e[h % CRF_RX_OTHERS].seq = seq;
	o->e[h % CRF_RX_OTHERS].len = 0;
	o->e[h % CRF_RX_OTHERS].generation = atomic_load_explicit(&o->generation, memory_order_acquire);
	atomic_store_explicit(&o->head, h + 1u, memory_order_release);
}

// One producer (the shared AAF/CRF listener), one consumer (crf-rx).
// Copy before returning the XSK buffer to UMEM. Preserve the arrival time
// and the whole PDU: the CRF parser, counters and clock servo remain shared
// with the packet socket path. Never reduce a CRF PDU to "other format".
void crf_rx_post_frame(struct crf_rx_others *o, const uint8_t *frame, size_t len, int64_t at)
{
	// Do not require sv or a valid CRF format here: the original CRF parser
	// must see malformed PDUs too, for its Milan counters.
	unsigned generation = atomic_load_explicit(&o->generation, memory_order_acquire);
	size_t eth = len >= 18 && frame[12] == 0x81 && frame[13] == 0 ? 18 : 14;
	if (len > CRF_RX_FRAME_BYTES || len < eth + 12 ||
	    frame[eth - 2] != 0x22 || frame[eth - 1] != 0xf0 || (frame[eth] & 0x80))
		return;
	struct avtp_stream_hdr pdu = {.seq = frame[eth + 2]};
	for (unsigned j = 0; j < 8; j++) pdu.stream_id = (pdu.stream_id << 8) | frame[eth + 4 + j];
	uint64_t dest = 0;
	for (unsigned i = 0; i < 6; i++) dest = (dest << 8) | frame[i];
	if (pdu.stream_id != atomic_load_explicit(&o->stream_id, memory_order_acquire) ||
	    pdu.stream_id == 0 || dest != atomic_load_explicit(&o->dest_mac, memory_order_relaxed))
		return;
	unsigned h = atomic_load_explicit(&o->head, memory_order_relaxed);
	if (h - atomic_load_explicit(&o->tail, memory_order_acquire) >= CRF_RX_OTHERS) {
		atomic_fetch_add_explicit(&o->dropped, 1, memory_order_relaxed);
		return;
	}
	unsigned i = h % CRF_RX_OTHERS;
	o->e[i].stream_id = pdu.stream_id;
	o->e[i].seq = pdu.seq;
	o->e[i].at = at;
	o->e[i].len = (unsigned)len;
	o->e[i].generation = generation;
	memcpy(o->e[i].frame, frame, len);
	atomic_store_explicit(&o->head, h + 1u, memory_order_release);
	// the listener's own loop takes it inline (crf_rx_step): no thread to wake
	if (o->wake && !atomic_load_explicit(&o->inline_rx, memory_order_relaxed)) {
		uint64_t one = 1;
		while (write(o->wake - 1, &one, sizeof one) < 0 && errno == EINTR) {
			// Retry an interrupted notification; EAGAIN is already readable.
		}
	}
}

// A point of the media clock the stream carries, for the board's timeline
// (media_clock.h): `events` CRF events, of CRF_MILAN_INTERVAL samples each,
// after the run's first stamp; a new run where the grid starts over
static void ref_point(const struct crf_rx_cfg *c, bool new_run, bool locked, uint64_t ts, uint64_t events)
{
	if (c->ref != NULL) {
		media_ref_point(c->ref, new_run, locked, (int64_t)ts, events * CRF_MILAN_INTERVAL);
	}
}

// The receive path's state from one step to the next: crf_rx_main's, or the
// listener's loop's when it steps the input inline (crf_rx_step).
struct crf_run {
	bool open;                      // the receive socket is open
	struct milan_media_crf rep;
	struct milan_obs obs;
	int fd;
	uint64_t step_ns;               // the Milan format's nominal step between two stamps
	enum cstate state;
	uint64_t cur_stream, cur_mac;
	bool have_seq, have_mr, last_mr;
	uint8_t last_seq;
	struct grid g;
	int64_t last_rx, next_check, next_report;
	uint8_t frame[2048];
};

// The receive socket, and the counters it makes valid. False when there is no
// receive path: nothing counts the input, so none of its counters is valid;
// they are once it receives (rxsock.h)
static bool run_open(struct crf_rx *x)
{
	struct crf_run *r = x->run;
	const struct crf_rx_cfg *c = &x->cfg;
	memset(&r->rep, 0, sizeof r->rep);
	r->rep.margin_min_ns = INT32_MAX;
	milan_counters_zero(&r->rep.milan, &r->obs, 0, MILAN_OBS_CLASS_A_NS);
	int ifindex = 0;
	r->fd = rxsock_open(&x->rx, c->ifname, set_filter, &ifindex);
	if (r->fd < 0) {
		live_update(x, &r->rep);
		return false;
	}
	x->membership_ifindex = ifindex;
	atomic_store_explicit(&x->membership_fd, r->fd, memory_order_release);
	r->rep.milan.valid = MILAN_SI_VALID;    // this path counts all ten (media.h)
	live_update(x, &r->rep);
	int one = 1;
	(void)setsockopt(r->fd, SOL_PACKET, PACKET_IGNORE_OUTGOING, &one, sizeof one);
	// timestamp_interval events at base_frequency (pull 0), in ns
	r->step_ns = (uint64_t)CRF_MILAN_INTERVAL * 1000000000u / CRF_MILAN_BASE_FREQUENCY;
	r->state = C_NONE;
	r->open = true;
	return true;
}

// One PDU, from the listener's handoff or the socket, or none: true when one
// was taken. `block`: wait up to 5 ms for one (crf_rx_main); else only what
// is there now (crf_rx_step).
static bool run_step(struct crf_rx *x, bool block)
{
	struct crf_run *r = x->run;
	const struct crf_rx_cfg *c = &x->cfg;
	bool worked = false;
	int64_t now = gptp_now(c->clk);
	bool publish = false;
	// a deadline more than a period ahead was set on a time base that has
	// moved back since (a gPTP step): it is due now
	if (now >= r->next_check || r->next_check - now > CHECK_NS) {
		r->next_check = now + CHECK_NS;
		struct milan_dp_sink k;
		bool read = sink_of(x, &k);
		bool listening = read && milan_dp_sink_receives(&k);
		bool rebound = read && k.binds != r->rep.milan.binds;
		if (rebound || !listening || k.stream_id != r->cur_stream || k.dest_mac != r->cur_mac) {
			if (r->state != C_NONE) {
				set_locked(x, &r->rep, false);
				r->rep.active = 0;
			}
			if (rebound) {
				milan_counters_zero(&r->rep.milan, &r->obs, 0, MILAN_OBS_CLASS_A_NS);
				r->rep.milan.binds = k.binds;
			}
			r->state = C_NONE;
			r->cur_stream = r->cur_mac = 0;
			if (c->others != NULL) {
				atomic_store_explicit(&c->others->stream_id, 0u, memory_order_release);
				atomic_fetch_add_explicit(&c->others->generation, 1, memory_order_acq_rel);
				atomic_store_explicit(&c->others->tail, atomic_load_explicit(&c->others->head, memory_order_acquire), memory_order_release);
			}
			// what the socket holds from before is not this binding's to count
			while (recv(r->fd, r->frame, sizeof r->frame, MSG_DONTWAIT) > 0) {
			}
			if (listening) {
				r->cur_stream = k.stream_id;
				r->cur_mac = k.dest_mac;

				if (c->others != NULL) {
					atomic_store_explicit(&c->others->dest_mac, r->cur_mac, memory_order_relaxed);
					atomic_store_explicit(&c->others->stream_id, r->cur_stream, memory_order_release);
				}
				r->rep.stream_id = k.stream_id;
				r->state = C_WAITING;
				r->have_seq = r->have_mr = false;
				r->g.have = false;
			}
			publish = true;
		}
	}
	bool report = now >= r->next_report || r->next_report - now > REPORT_NS;
	if (report) {
		milan_obs_close(&r->obs, &r->rep.milan, -1);   // the last class interval with an event (media.h)
	}
	if (publish || report) {
		live_update(x, &r->rep);
	}
	if (report) {
		// the interval figures start over for the next report
		r->next_report = now + REPORT_NS;
		r->rep.step_err_max_ns = 0;
		r->rep.margin_min_ns = INT32_MAX;
	}

	struct crf_rx_others *o = c->others;
	unsigned t = o ? atomic_load_explicit(&o->tail, memory_order_relaxed) : 0;
	unsigned h = o ? atomic_load_explicit(&o->head, memory_order_acquire) : 0;
	ssize_t n;
	if (t != h) {
		worked = true;
		unsigned i = t % CRF_RX_OTHERS;
		if (o->e[i].generation != atomic_load_explicit(&o->generation, memory_order_acquire)) {
			atomic_store_explicit(&o->tail, t + 1, memory_order_release);
			return worked;
		}
		now = o->e[i].at;
		n = o->e[i].len;
		if (n) memcpy(r->frame, o->e[i].frame, (size_t)n);
		else if (r->state != C_NONE && o->e[i].stream_id == r->cur_stream)
			other_pdu(x, &r->rep, &r->obs, &r->state, &r->have_seq, &r->last_seq, r->last_rx, &r->g,
				  o->e[i].seq, now);
		atomic_store_explicit(&o->tail, t + 1, memory_order_release);
		if (!n) return worked;
	} else {
		if (block) {
			// Sleep until either receive path has work; a socket timeout alone
			// would delay redirected CRF by up to 5 ms (past its 2 ms PTO).
			struct pollfd pf[] = {{r->fd, POLLIN, 0}, {o && o->wake ? o->wake - 1 : -1, POLLIN, 0}};
			(void)poll(pf, 2, 5);
			if (pf[1].revents & POLLIN) {
				uint64_t count;
				while (read(pf[1].fd, &count, sizeof count) < 0 && errno == EINTR) {
					// Drain the notification before checking the handoff again.
				}
				return true;
			}
		}
		// inline (crf_rx_step): what the socket holds now, no wait
		n = recv(r->fd, r->frame, sizeof r->frame, MSG_DONTWAIT);
		now = gptp_now(c->clk);
		worked = n > 0;
	}
	// The worker's filter may still name the previous destination. Check
	// it here too, before parsing/counting a rebound stream with the same ID.
	uint64_t destination = 0;
	if (n >= 6) for (unsigned j = 0; j < 6; ++j) destination = (destination << 8) | r->frame[j];
	bool receiving = r->state != C_NONE && destination == r->cur_mac;
	struct crf_pdu pdu;
	bool parsed = n > 0 && receiving && crf_parse(r->frame, (size_t)n, &pdu);
	bool ours = parsed && pdu.stream_id == r->cur_stream;
	// a Stream Data AVTPDU of the stream in a subtype other than CRF (other_pdu)
	struct avtp_stream_hdr other;
	if (n > 0 && receiving && !parsed && avtp_stream_peek(r->frame, (size_t)n, &other) &&
	    other.stream_id == r->cur_stream) {
		other_pdu(x, &r->rep, &r->obs, &r->state, &r->have_seq, &r->last_seq, r->last_rx, &r->g, other.seq, now);
		return worked;
	}
	if (!ours || !crf_is_milan(&pdu)) {
		// no Milan PDU of the stream for interrupt_ns, PDUs of another format
		// arriving or none: a timeout can race PDUs that came while this thread
		// waited to run, and with any waiting the stream was not interrupted
		uint8_t peek;
		bool pending = n <= 0 && (recv(r->fd, &peek, 1, MSG_PEEK | MSG_DONTWAIT) > 0 ||
			(o && atomic_load_explicit(&o->head, memory_order_acquire) !=
			      atomic_load_explicit(&o->tail, memory_order_relaxed)));
		if (r->state == C_RUNNING && !pending && now - r->last_rx > c->interrupt_ns) {
			interrupt(x, &r->rep, &r->state, &r->have_seq, &r->g);
		}
		if (!ours) {
			return worked;
		}
	}
	if (media_diagnostics) {
		struct media_trace_record trace = {.word = {pdu.stream_id, pdu.seq, pdu.timestamps[0],
			(uint64_t)now, 0, 0, MEDIA_TRACE_CRF, 1 | (pdu.tu << 1) | (pdu.mr << 2),
			0, r->rep.milan.binds}};
		media_trace_note(c->sink, &trace);
	}
	// received, whatever is in it; then its header, as the AAF listener reads one
	r->rep.pdus++;
	milan_count_pdu(&r->rep.milan, MILAN_SI_FRAMES_RX);
	// its events' class interval, placed by its own first stamp (media.h)
	int64_t at = (int64_t)pdu.timestamps[0];
	bool skipped = r->have_seq && pdu.seq != (uint8_t)(r->last_seq + 1u);
	if (skipped) {
		r->rep.seq_mismatch++;
		media_diag_note(c->sink, MEDIA_RX_SEQ_GAP, 1);
		milan_obs_note(&r->obs, &r->rep.milan, MILAN_SI_SEQ_NUM_MISMATCH, at);
	}
	r->last_seq = pdu.seq;
	r->have_seq = true;
	bool restart = r->have_mr && pdu.mr != r->last_mr;
	r->last_mr = pdu.mr;
	r->have_mr = true;
	if (restart) {
		r->rep.media_restarts++;
		milan_obs_note(&r->obs, &r->rep.milan, MILAN_SI_MEDIA_RESET, at);
	}
	if (pdu.tu) {
		r->rep.timestamp_uncertain++;
		milan_obs_note(&r->obs, &r->rep.milan, MILAN_SI_TIMESTAMP_UNCERTAIN, at);
	}
	if (!crf_is_milan(&pdu)) {
		r->rep.unsupported_format++;
		milan_obs_note(&r->obs, &r->rep.milan, MILAN_SI_UNSUPPORTED_FORMAT, at);
		return worked;
	}
	// each timestamp, a presentation time (crf_rx.h)
	int64_t margin = (int64_t)(pdu.timestamps[0] - (uint64_t)now);
	if (margin < 0) {
		r->rep.late_timestamp++;
		milan_obs_note(&r->obs, &r->rep.milan, MILAN_SI_LATE_TIMESTAMP, at);
	} else if (margin > c->early_ns) {
		// too far in the future to process: counted, and not laid on the grid,
		// so a run of them interrupts the stream as a gap would, judged on
		// each one, not only when a receive times out
		r->rep.early_timestamp++;
		milan_obs_note(&r->obs, &r->rep.milan, MILAN_SI_EARLY_TIMESTAMP, at);
		if (r->state == C_RUNNING && now - r->last_rx > c->interrupt_ns) {
			interrupt(x, &r->rep, &r->state, &r->have_seq, &r->g);
		}
		return worked;
	}
	if (media_diagnostics) {
		int32_t m32 = margin < INT32_MIN ? INT32_MIN : margin > INT32_MAX ? INT32_MAX : (int32_t)margin;
		r->rep.margin_min_ns = m32 < r->rep.margin_min_ns ? m32 : r->rep.margin_min_ns;
	}
	r->last_rx = now;
	r->state = C_RUNNING;
	r->rep.active = 1;

	// the grid: a restart or an uncertain stamp starts it over
	if (restart) {
		set_locked(x, &r->rep, false);
		r->g.have = false;
	}
	uint64_t ts = pdu.timestamps[0];
	if (pdu.tu || !r->g.have) {
		r->g = (struct grid){.have = !pdu.tu, .seq = pdu.seq, .ts = ts, .run_ts = ts};
		if (r->g.have) {
			ref_point(c, true, false, ts, 0);
		}
		return worked;
	}
	uint8_t dseq = (uint8_t)(pdu.seq - r->g.seq);
	int64_t err = (int64_t)(ts - r->g.ts) - (int64_t)(dseq * r->step_ns);
	int64_t abs_err = err < 0 ? -err : err;
	if (media_diagnostics) {
		r->rep.step_err_max_ns = abs_err > r->rep.step_err_max_ns ? (int32_t)(abs_err > INT32_MAX ? INT32_MAX : abs_err)
								 : r->rep.step_err_max_ns;
	}
	if (dseq == 0u || abs_err > CRF_RX_STEP_TOL_NS) {
		// off the grid: the clock this stream carries is not the one it was
		r->rep.grid_breaks++;
		set_locked(x, &r->rep, false);
		r->g = (struct grid){.have = true, .seq = pdu.seq, .ts = ts, .run_ts = ts};
		ref_point(c, true, false, ts, 0);
		return worked;
	}
	r->g.seq = pdu.seq;
	r->g.ts = ts;
	r->g.steps++;
	r->g.run_events += dseq;
	if (r->g.steps >= CRF_RX_LOCK_STEPS && !r->rep.locked) {
		set_locked(x, &r->rep, true);
	}
	ref_point(c, false, r->rep.locked, ts, r->g.run_events);
	if (r->g.run_events > 0u) {
		double nominal = (double)r->g.run_events * (double)r->step_ns;
		r->rep.rate_ppb = (int64_t)(((double)(ts - r->g.run_ts) / nominal - 1.0) * 1e9);
	}
	return worked;
}

static void *crf_rx_main(void *arg)
{
	struct crf_rx *x = arg;
	(void)pthread_setname_np(pthread_self(), "milan-crf-rx");
	if (!x->run->open && !run_open(x)) {
		return NULL;
	}
	while (!atomic_load(&x->stop)) {
		(void)run_step(x, true);
	}
	return NULL;
}

void crf_rx_lines(const struct crf_rx *x, struct pf_set *s)
{
	if (x == NULL) {
		return;
	}
	pf_add(s, x, sizeof x->cfg, false);
	if (x->run != NULL) {
		pf_add(s, x->run, offsetof(struct crf_run, frame), true);
	}
}

void crf_rx_step(struct crf_rx *x)
{
	if (x->run == NULL || !x->run->open) {
		return;
	}
	// a burst is at most the handoff's and the socket's few PDUs of a slot
	for (unsigned i = 0; i < CRF_RX_STEP_MAX && run_step(x, false); ++i) {
	}
}

int crf_rx_start(struct crf_rx *x, const struct crf_rx_cfg *cfg)
{
	memset(x, 0, sizeof *x);
	x->cfg = *cfg;
	atomic_init(&x->membership_fd, -1);
	x->run = calloc(1, sizeof *x->run);
	if (x->run == NULL) return ENOMEM;
	x->run->fd = -1;
	if (cfg->others && !cfg->others->wake) {
		int fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
		if (fd < 0) return errno;
		cfg->others->wake = fd + 1;
	}
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, 256u * 1024u);
	// Start on the creator's housekeeping affinity, explicitly outside RT.
	pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
	pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
	struct sched_param housekeeping = {.sched_priority = 0};
	pthread_attr_setschedparam(&attr, &housekeeping);
	int helper_rc = pthread_create(&x->membership_thread, &attr, membership_main, x);
	if (helper_rc) {
		pthread_attr_destroy(&attr);
		if (cfg->others && cfg->others->wake) {
			close(cfg->others->wake - 1);
			cfg->others->wake = 0;
		}
		return helper_rc;
	}
	pthread_attr_destroy(&attr);
	int rc = 0;
	if (cfg->loop) {
		// milan-mediad -Z: the listener's loop steps the input (crf_rx_step), from its socket opened here;
		// crf_rx_spawn() gives it its thread back if the loop does not start
		if (cfg->others) atomic_store(&cfg->others->inline_rx, true);
		(void)run_open(x);
	} else {
		rc = crf_rx_spawn(x);
	}
	if (rc) {
		atomic_store(&x->stop, true);
		pthread_join(x->membership_thread, NULL);
	}
	if (rc && cfg->others && cfg->others->wake) {
		close(cfg->others->wake - 1);
		cfg->others->wake = 0;
	}
	return rc;
}

int crf_rx_spawn(struct crf_rx *x)
{
	const struct crf_rx_cfg *cfg = &x->cfg;
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, 256u * 1024u);
	pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
	if (cfg->rt_priority > 0) {
		struct sched_param sp = {.sched_priority = cfg->rt_priority};
		pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
		pthread_attr_setschedparam(&attr, &sp);
	} else {
		struct sched_param housekeeping = {.sched_priority = 0};
		pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
		pthread_attr_setschedparam(&attr, &housekeeping);
	}
	if (cfg->cpu >= 0) {
		cpu_set_t set;
		CPU_ZERO(&set);
		CPU_SET(cfg->cpu, &set);
		pthread_attr_setaffinity_np(&attr, sizeof set, &set);
	}
	if (cfg->others) atomic_store(&cfg->others->inline_rx, false);
	int rc = pthread_create(&x->thread, &attr, crf_rx_main, x);
	pthread_attr_destroy(&attr);
	x->threaded = rc == 0;
	return rc;
}

void crf_rx_stop(struct crf_rx *x)
{
	atomic_store(&x->stop, true);
	if (x->threaded) pthread_join(x->thread, NULL);
	pthread_join(x->membership_thread, NULL);
	int fd = atomic_load(&x->membership_fd);
	if (fd >= 0) close(fd);
	if (x->cfg.others && x->cfg.others->wake) {
		close(x->cfg.others->wake - 1);
		x->cfg.others->wake = 0;
	}
	free(x->run);
	x->run = NULL;
}
