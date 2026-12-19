// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// listener.c - see listener.h.

#define _GNU_SOURCE
#include "listener.h"

#include <arpa/inet.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/if_packet.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <sched.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "aaf.h"
#include "crf_rx.h"
#include "thread_best_effort.h"
#include "xsk.h"

#define CHECK_NS 10000000               // the datapath block is read every 10 ms
#define REPORT_NS 50000000              // the report, every 50 ms
#define MAX_CHANNELS 64u
#define MAX_FRAMES 64u
#define MAX_STREAM_CHANNELS 8u          // an AAF input's channels at most (its family, Milan v1.2 6.4)
#define BATCH 16u                       // PDUs taken from the socket at once
#define FRAME_BYTES 2048u
#define LOCK_RUNS 8u                    // PDUs in a row on the media clock to lock
#define TICK_NS MEDIA_TICK_NS           // AF_XDP: the ring is drained every 125 us, at phase 0 (playout.h)
#define HOLDOVER_NS 5000000000ll        // the clock source's lock held over at least this long (Milan v1.2 Annex B.1)

enum lstate { L_NONE, L_WAITING, L_RUNNING };

struct state;

// One input.
struct input {
	enum lstate state;
	uint64_t stream_id;
	uint64_t dest_mac;
	unsigned offset;                // its first USB channel, its STREAM_PORT_INPUT's first cluster
	unsigned diag_path;
	unsigned ch_now;                // channels of its current format (datapath.h sinks[].format)
	struct playout_route routes[PLAYOUT_MAX_CHANNELS]; // where its channels play (the input maps' rows)
	unsigned n_routes;
	struct playout_route jack_routes[MILAN_DP_MAP_ROWS]; // and into the jack (listener_cfg jack)
	unsigned n_jack;
	// and into the loopback's line (listener_cfg loop): `out` the line's channel
	struct playout_route loop_routes[LOOPBACK_CLUSTERS];
	unsigned n_loop;
	struct state *owner;            // the thread's state, which knows who feeds the line
	uint8_t last_seq;
	bool have_seq;
	bool last_mr, have_mr;
	bool restart_owed;              // an mr toggle the board's timeline has not been told of (media_track_pdu)
	bool jumping;                   // the last timed PDU was jumped: one interruption, however many
	struct media_track track;       // the media clock its stamps carry (media_clock.h)
	struct media_ref *ref;          // published there for the board's timeline; NULL for none
	int64_t last_rx;
	int64_t next_f;                 // the media clock frame its next PDU lands on
	unsigned on_clock;              // PDUs in a row that landed where expected
	unsigned skipped;               // PDUs of its stream since the last one placed, received and not played
	bool held;                      // the last timed PDU was off the media clock, placed where the stream left off
	bool holding;                   // CLOCK_SOURCE this input, locked: the timeline no longer follows its run
	int64_t holding_from;           // since this gPTP time
	double err_sum;
	unsigned err_n;
	struct milan_obs obs;
	struct milan_media_listener rep;
};

// Who feeds a channel of the loopback's line: a channel of an input, through
// one time it is locked (its count of MEDIA_LOCKED), or nobody
struct loop_source {
	bool fed;
	unsigned input;
	unsigned channel;
	uint64_t lock;
};

struct state {
	unsigned clock_source;          // selection observed with the bindings
	struct input in[MILAN_MEDIA_MAX_AAF];
	struct loop_source loop[LOOPBACK_CLUSTERS];
};

// MEDIA_LOCKED and MEDIA_UNLOCKED, one each for each transition, so that
// MEDIA_LOCKED is MEDIA_UNLOCKED, or one more while locked (Milan v1.2 Table 5.6)
static void set_locked(struct milan_media_listener *r, bool locked)
{
	if (locked && !r->locked) {
		r->media_locked++;
		r->milan.value[MILAN_SI_MEDIA_LOCKED]++;
	} else if (!locked && r->locked) {
		r->media_unlocked++;
		r->milan.value[MILAN_SI_MEDIA_UNLOCKED]++;
	}
	r->locked = locked;
}

// Whether input k's stream is synchronized on the media clock, its
// MEDIA_LOCKED (Milan v1.2 Table 5.6: "whatever where the media clock comes
// from"; IEEE 1722-2016 E.2.1: the device can use the media clock to render
// the stream). The stream plays (L_RUNNING) and its last LOCK_RUNS PDUs landed
// on the board's media clock, each where the last left off. When the media
// clock comes from this input (CLOCK_SOURCE 2 + k), the board's timeline must
// also be locked to this input's current run before the input is first
// synchronized. Once it is, the timeline holding over (tu, or a stamp it does
// not steer by, ends the run) and not yet following the run after it keep the
// lock for HOLDOVER_NS from when the input sees that, as long as the stream
// plays on the media clock (Milan v1.2 4.4.2.3, Annex B.1: at least 5 s
// of holdover, no unlock across a grandmaster change; the CRF input holds its
// lock over tu too). An interruption, an mr toggle and an unbind still unlock
// it at once. The playout's servo to the USB host (playout.h) is not the
// stream's: a USB host that has not settled leaves the input locked.
static bool synchronized(const struct listener *ls, unsigned k, struct input *in, unsigned selected_source)
{
	if (in->state != L_RUNNING || in->on_clock < LOCK_RUNS) {
		return false;
	}
	const struct media_clock *v = &ls->clock;
	// The controller publishes SET_CLOCK_SOURCE before the following BIND_RX.
	// The media thread applies it on its next 100 ms tick. Do not first lock a
	// newly bound stream against the previous source, then count an unlock
	// while its selected reference is still acquiring. Existing locks remain
	// valid on the old timeline until the selection is applied.
	if (v->source != selected_source) {
		return in->rep.locked;
	}
	if (v->source != MEDIA_CLOCK_AAF0 + k) {
		return true;
	}
	if (in->ref != NULL && v->following && v->locked && v->ref_source == v->source && v->run == in->ref->run) {
		in->holding = false;
		return true;
	}
	if (!in->rep.locked || !v->following || v->ref_source != v->source) {
		return false;
	}
	if (!in->holding) {
		in->holding = true;
		in->holding_from = in->last_rx;
	}
	return in->last_rx - in->holding_from < HOLDOVER_NS;
}

// Whether input `in` routes its channel `channel` into the loopback's channel k
static bool loop_routed(const struct input *in, unsigned k, unsigned channel)
{
	for (unsigned r = 0; r < in->n_loop; ++r) {
		if (in->loop_routes[r].out == k && in->loop_routes[r].channel == channel) {
			return true;
		}
	}
	return false;
}

// The loopback's channels whose source has gone: its input no longer locked
// (unlocked, stopped, unbound, or locked anew since: another run of frames),
// or that channel of it no longer routed to the line's (another of the same
// stream in its place included). What the line holds of it is void at
// once (loopback_cut), so its stream falls silent with it and nothing of it
// can come out later. Called where a lock goes (unlock) and a route changes
// (routes), before the change shows (map_seq, the report) and before another
// PDU is taken: the talker's next slot finds the channel cut. Again after
// every batch of PDUs.
static void loop_sources(const struct listener *ls, struct state *st)
{
	if (ls->cfg.loop == NULL) {
		return;
	}
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		struct loop_source *s = &st->loop[k];
		if (!s->fed) {
			continue;
		}
		const struct input *in = &st->in[s->input];
		if (!in->rep.locked || in->rep.media_locked != s->lock || !loop_routed(in, k, s->channel)) {
			loopback_cut(ls->cfg.loop, k);
			s->fed = false;
		}
	}
}

// Input `in` no longer synchronized (MEDIA_UNLOCKED), and what it fed of the
// loopback's line cut at once (loop_sources), not at the next batch
static void unlock(const struct listener *ls, struct input *in)
{
	set_locked(&in->rep, false);
	if (in->owner != NULL) {
		loop_sources(ls, in->owner);
	}
}

// A PDU's frames of a locked input into the loopback's channels its routes
// name, at the frames the playout takes them at. A channel takes one source:
// a new one (another input, another channel of the same one, or the same one
// locked anew) voids what the line held before its first frame.
static void loop_write(const struct listener *ls, struct state *st, struct input *in, int64_t f,
		       const int32_t *samples, unsigned ch, unsigned frames)
{
	const unsigned self = (unsigned)(in - st->in);
	for (unsigned r = 0; r < in->n_loop; ++r) {
		const unsigned k = in->loop_routes[r].out;
		struct loop_source *s = &st->loop[k];
		if (in->loop_routes[r].channel >= ch) {
			continue;
		}
		if (s->fed && s->input != self) {
			continue;               // another input's, until it goes (loop_sources)
		}
		const unsigned channel = in->loop_routes[r].channel;
		if (!s->fed || s->lock != in->rep.media_locked || s->channel != channel) {
			loopback_cut(ls->cfg.loop, k);
			*s = (struct loop_source){true, self, channel, in->rep.media_locked};
		}
		loopback_write(ls->cfg.loop, k, f, &samples[channel], ch, frames);
	}
}

// playback interrupted for a reason other than an unbind (Milan v1.2 Table 5.6)
static void interrupted(struct milan_media_listener *r)
{
	r->stream_interrupted++;
	r->milan.value[MILAN_SI_STREAM_INTERRUPTED]++;
}

static void live_update(struct listener *ls, const struct state *st)
{
	uint64_t stamp = media_diagnostics ? milan_mono_ns() : 0;
	shmblk_begin(&ls->live);
	for (unsigned i = 0; i < ls->cfg.n_streams; ++i) {
		ls->live.l[i] = st->in[i].rep;
		ls->live.l[i].milan.sample_ns = stamp;
	}
	shmblk_end(&ls->live);
}

void listener_report(const struct listener *ls, struct milan_media_listener *out)
{
	struct listener_live copy;
	if (shmblk_snapshot(&ls->live, &copy, sizeof copy)) {
		memcpy(out, copy.l, sizeof copy.l[0] * ls->cfg.n_streams);
	}
}

// nothing played for interrupt_ns: the playback stops, and is placed again
// from the next PDU it can play
static void stop_playback(const struct listener *ls, struct input *in)
{
	interrupted(&in->rep);
	unlock(ls, in);
	in->rep.active = 0;
	in->state = L_WAITING;
	in->have_seq = false;
	in->on_clock = 0;
	in->skipped = 0;
	in->held = false;
	media_track_end(&in->track, in->ref);
}

// The Stream Data AVTPDUs of the destinations in macs[0..n-1] (a subtype under
// 0x80: AAF, or another, counted as another format), tagged (the tag still
// inline) or untagged (the kernel moved it to the packet's metadata); with n 0,
// nothing. The inputs then tell their streams apart by stream ID and
// destination (dispatch).
static int set_filter_macs(int fd, const uint64_t *macs, unsigned n)
{
	struct sock_filter f[9 + 4 * MILAN_MEDIA_MAX_AAF + 2];
	unsigned drop = 9 + 4 * n, accept = drop + 1;
	unsigned k = 0;
	if (n == 0) {
		f[k++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, 0);
		struct sock_fprog prog = {(unsigned short)k, f};
		return setsockopt(fd, SOL_SOCKET, SO_ATTACH_FILTER, &prog, sizeof prog);
	}
	// jump offsets count from the next instruction
	f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 12);                    // 0
	f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0x8100, 0, 4);         // 1
	f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 16);                    // 2
	f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, AAF_ETHERTYPE, 0, (uint8_t)(drop - 4)); // 3
	f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 18);                    // 4
	f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JA, 2, 0, 0);                       // 5
	f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, AAF_ETHERTYPE, 0, (uint8_t)(drop - 7)); // 6
	f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 14);                    // 7
	f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, 0x80, (uint8_t)(drop - 9), 0); // 8
	for (unsigned i = 0; i < n; ++i) {
		unsigned a = 9 + 4 * i;         // this destination's first instruction
		f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, 0);
		f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (uint32_t)(macs[i] >> 16), 0, 2);
		f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 4);
		f[k++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (uint32_t)(macs[i] & 0xFFFFu),
						      (uint8_t)(accept - (a + 4)), 0);
	}
	f[k++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, 0);                              // drop
	f[k++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, 0xFFFF);                         // accept
	struct sock_fprog prog = {(unsigned short)k, f};
	return setsockopt(fd, SOL_SOCKET, SO_ATTACH_FILTER, &prog, sizeof prog);
}

// rxsock_open's: closed until an input listens
static int set_filter(int fd, uint64_t mac)
{
	return set_filter_macs(fd, &mac, mac != 0 ? 1u : 0u);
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

// Kernel multicast updates take RTNL; installing a socket filter may allocate
// and compile BPF. Neither belongs in the shared audio receive thread. This
// worker inherits the creator's housekeeping affinity and runs best effort,
// as milan-crf-mcast does for the CRF input: it carries no control frame,
// only a binding's membership and filter (docs/traffic-priority.md).
// A snapshot always contains every still-listening destination, so applying
// an older snapshot can delay only an input whose binding is changing.
struct listener_filter {
	pthread_t thread;
	int wake;
	atomic_int fd;
	int ifindex;
	atomic_bool stop;
	atomic_uint seq;
	atomic_ullong macs[MILAN_MEDIA_MAX_AAF];
};

static bool has_mac(const uint64_t *macs, unsigned n, uint64_t mac)
{
	for (unsigned i = 0; i < n; i++) {
		if (macs[i] == mac) return true;
	}
	return false;
}

static void *filter_main(void *arg)
{
	struct listener_filter *f = arg;
	uint64_t old[MILAN_MEDIA_MAX_AAF];
	unsigned nold = 0;
	thread_make_best_effort("milan-rx-filter");
	for (;;) {
		eventfd_t value;
		if (eventfd_read(f->wake, &value) != 0) {
			if (errno == EINTR) continue;
			return NULL;
		}
		if (atomic_load(&f->stop)) return NULL;
		uint64_t macs[MILAN_MEDIA_MAX_AAF];
		unsigned n, seq;
		for (;;) {
			seq = atomic_load(&f->seq);
			if (seq & 1u) continue;
			n = 0;
			for (unsigned i = 0; i < MILAN_MEDIA_MAX_AAF; i++) {
				uint64_t mac = atomic_load(&f->macs[i]);
				if (mac && !has_mac(macs, n, mac)) macs[n++] = mac;
			}
			if (seq == atomic_load(&f->seq)) break;
		}
		int fd = atomic_load(&f->fd);
		if (fd < 0) continue;
		for (unsigned i = 0; i < n; i++) {
			if (!has_mac(old, nold, macs[i])) membership(fd, f->ifindex, macs[i], true);
		}
		(void)set_filter_macs(fd, macs, n);
		for (unsigned i = 0; i < nold; i++) {
			if (!has_mac(macs, n, old[i])) membership(fd, f->ifindex, old[i], false);
		}
		memcpy(old, macs, n * sizeof *macs);
		nold = n;
	}
}

static int filter_start(struct listener *ls)
{
	struct listener_filter *f = calloc(1, sizeof *f);
	if (f == NULL) return ENOMEM;
	atomic_init(&f->fd, -1);
	f->wake = eventfd(0, EFD_CLOEXEC);
	if (f->wake < 0) {
		int rc = errno;
		free(f);
		return rc;
	}
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, 64u * 1024u);
	pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
	pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
	struct sched_param sp = {.sched_priority = 0};
	pthread_attr_setschedparam(&attr, &sp);
	int rc = pthread_create(&f->thread, &attr, filter_main, f);
	pthread_attr_destroy(&attr);
	if (rc != 0) {
		close(f->wake);
		free(f);
		return rc;
	}
	ls->filter = f;
	return 0;
}

static void filter_stop(struct listener *ls)
{
	struct listener_filter *f = ls->filter;
	atomic_store(&f->stop, true);
	(void)eventfd_write(f->wake, 1);
	pthread_join(f->thread, NULL);
	int fd = atomic_load(&f->fd);
	if (fd >= 0) close(fd);
	close(f->wake);
	free(f);
	ls->filter = NULL;
}

static void filter_post(struct listener *ls, const struct state *st)
{
	struct listener_filter *f = ls->filter;
	atomic_fetch_add(&f->seq, 1);
	for (unsigned i = 0; i < MILAN_MEDIA_MAX_AAF; i++) {
		atomic_store(&f->macs[i], i < ls->cfg.n_streams && st->in[i].state != L_NONE
		             ? st->in[i].dest_mac : 0);
	}
	atomic_fetch_add(&f->seq, 1);
	(void)eventfd_write(f->wake, 1);
}

// An input listens (+1) or no longer does (-1): the playout runs while any
// does, and the jack's with it, so that a row mapped to the jack plays at once
static void want(const struct listener_cfg *c, int delta)
{
	playout_want(c->out, delta);
	if (c->jack != NULL) {
		playout_want(c->jack, delta);
	}
}

// The ring's PDUs up to gPTP time t are written, into the jack's playout too
// (playout_drained); 0: the receive no longer drains a ring
static void drained(const struct listener_cfg *c, int64_t t)
{
	playout_drained(c->out, t);
	if (c->jack != NULL) {
		playout_drained(c->jack, t);
	}
}

// One more route of input i: its channel `channel` plays into USB channel `out`
static void add_route(struct input *in, unsigned channel, unsigned out)
{
	if (in->n_routes < PLAYOUT_MAX_CHANNELS) {
		in->routes[in->n_routes++] = (struct playout_route){(uint8_t)channel, (uint8_t)out};
	}
}

// Each input's current format and where its channels play, as milan-ctrld
// publishes them: the format's channel count (the run's while none is
// published), and for a row {s, j, c, 0} of STREAM_PORT_INPUT p, channel j of
// input s into USB channel offset(p) + c, the clusters of port p being input
// p's run of USB channels (Milan v1.2 5.3.10.1). Any port's row may name any
// input, and a stream channel may play into several USB channels; a USB channel
// no row names stays silent. Until milan-ctrld publishes a map, each input
// plays into its own run, as the model's default map does. With the jack
// (listener_cfg jack), a row of its port naming cluster c past the run plays
// into the jack's channel c - channels[port] instead; the default map has no
// such row. With the loopback (listener_cfg loop), a row of any port naming
// one of the port's last LOOPBACK_CLUSTERS clusters, past its run, plays into
// the loopback's line instead: the port's count of clusters is the datapath
// block's (milan_dp_map clusters), so the jack's clusters before them keep
// their offsets. A line channel takes the first row that names it, in port
// order: milan-ctrld refuses a second port's (milan_ctrld.c loop_in_free). A
// row outside these layouts is dropped: AECP checked each one against the
// model.
static void routes(struct listener *ls, struct state *st, const struct milan_dp *dp)
{
	const struct listener_cfg *c = &ls->cfg;
	const unsigned n = c->n_streams < MILAN_MEDIA_MAX_AAF ? c->n_streams : MILAN_MEDIA_MAX_AAF;
	for (unsigned i = 0; i < n; ++i) {
		struct input *in = &st->in[i];
		in->diag_path = i;
		uint64_t fmt = i < dp->n_sinks && i < MILAN_DP_MAX_SINKS ? dp->sinks[i].format : 0u;
		unsigned ch = (unsigned)(fmt >> 22) & 0x3FFu;
		in->ch_now = (fmt >> 56) == 0x02u && ch >= 1u && ch <= 8u ? ch : c->channels[i];
		in->n_routes = 0;
		in->n_jack = 0;
		in->n_loop = 0;
		for (unsigned j = 0; dp->n_ports == 0u && j < in->ch_now && j < c->channels[i]; ++j) {
			add_route(in, j, in->offset + j);
		}
	}
	for (unsigned p = 0; p < dp->n_ports && p < MILAN_DP_MAX_PORTS && p < n; ++p) {
		const struct milan_dp_map *m = &dp->input_maps[p];
		// the loopback's clusters of this port, its last ones; none (past every
		// cluster) on a model whose port has only its run
		const unsigned loop_first = c->loop != NULL && m->clusters >= c->channels[p] + LOOPBACK_CLUSTERS
						    ? m->clusters - LOOPBACK_CLUSTERS : UINT16_MAX + 1u;
		for (unsigned r = 0; r < m->count && r < MILAN_DP_MAP_ROWS; ++r) {
			const struct milan_dp_mapping *x = &m->rows[r];
			if (x->stream >= n || x->channel >= MAX_STREAM_CHANNELS || x->cluster_channel != 0u) {
				continue;
			}
			if (x->cluster < c->channels[p]) {
				add_route(&st->in[x->stream], x->channel, st->in[p].offset + x->cluster);
			} else if (x->cluster >= loop_first && x->cluster < loop_first + LOOPBACK_CLUSTERS) {
				// the loopback's: below, by the rule the talker gates by too
			} else if (c->jack != NULL && p == c->jack_port && x->cluster - c->channels[p] < c->jack_channels) {
				struct input *to = &st->in[x->stream];
				if (to->n_jack < MILAN_DP_MAP_ROWS) {
					to->jack_routes[to->n_jack++] = (struct playout_route){
						(uint8_t)x->channel, (uint8_t)(x->cluster - c->channels[p])};
				}
			}
		}
	}
	unsigned sel[LOOPBACK_CLUSTERS] = {LOOPBACK_NONE, LOOPBACK_NONE};
	if (c->loop != NULL) {
		loopback_select(dp, n, c->channels, sel);
		for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
			if (sel[k] != LOOPBACK_NONE) {
				struct input *to = &st->in[LOOPBACK_SEL_STREAM(sel[k])];
				to->loop_routes[to->n_loop++] =
					(struct playout_route){(uint8_t)LOOPBACK_SEL_CHANNEL(sel[k]), (uint8_t)k};
			}
		}
	}
	// a loopback channel whose route this change removed or moved is cut
	// before the talker may read it under the new selection (loopback.h) and
	// before milan-ctrld sees the change applied (map_seq)
	loop_sources(ls, st);
	if (c->loop != NULL) {
		loopback_applied(c->loop, sel);
	}
	atomic_store(&ls->map_seq, dp->map_seq);
}

// Each input against the datapath block: a binding made since its counters
// were zeroed starts them again (Milan v1.2 5.3.8.10), from a stream started
// afresh; a stream that moved, went away or was stopped stops it. Return
// the changed inputs as a mask: only their queued PDUs predate the binding.
static unsigned follow(struct listener *ls, struct state *st)
{
	const struct listener_cfg *c = &ls->cfg;
	struct milan_dp dp;
	if (!milan_dp_snapshot(c->dp, &dp)) {
		return false;
	}
	st->clock_source = dp.clock_source;
	routes(ls, st, &dp);
	unsigned changed = 0;
	for (unsigned i = 0; i < c->n_streams && i < MILAN_MEDIA_MAX_AAF; ++i) {
		struct input *in = &st->in[i];
		struct milan_dp_sink view;
		bool read = milan_dp_sink_view(&dp, i, c->self_loop, &view);
		const struct milan_dp_sink *k = read ? &view : NULL;
		bool listening = read && milan_dp_sink_receives(k);
		bool rebound = read && k->binds != in->rep.milan.binds;
		if (!rebound && listening == (in->state != L_NONE) &&
		    (!listening || (k->stream_id == in->stream_id && k->dest_mac == in->dest_mac))) {
			continue;
		}
		if (in->state != L_NONE) {
			unlock(ls, in);
			in->rep.active = 0;
			want(c, -1);
			media_track_end(&in->track, in->ref);
		}
		if (rebound) {
			milan_counters_zero(&in->rep.milan, &in->obs, 0, MILAN_OBS_CLASS_A_NS);
			in->rep.milan.binds = k->binds;
		}
		playout_diag_bind(c->out, i);
		in->state = L_NONE;
		in->stream_id = 0;
		in->dest_mac = 0;
		if (listening) {
			in->stream_id = k->stream_id;
			in->dest_mac = k->dest_mac;
			in->rep.stream_id = k->stream_id;
			in->state = L_WAITING;
			in->have_seq = false;
			in->have_mr = false;
			in->restart_owed = false;
			in->on_clock = 0;
			in->skipped = 0;
			in->held = false;
			in->holding = false;
			want(c, +1);
		}
		changed |= 1u << i;
	}
	return changed;
}

// One PDU of input `in`'s stream, received at gPTP time `now`.
static void pdu_in(struct listener *ls, struct input *in, const struct aaf_pdu *pdu, int64_t now)
{
	const struct listener_cfg *c = &ls->cfg;
	struct media_trace_record trace;
	if (media_diagnostics)
		trace = (struct media_trace_record){.word = {pdu->stream_id, pdu->seq, pdu->avtp_timestamp,
		(uint64_t)now, (uint64_t)in->next_f, (uint64_t)atomic_load_explicit(&c->out->next, memory_order_relaxed),
		MEDIA_TRACE_WAIT, pdu->tv | (pdu->tu << 1) | (pdu->mr << 2), 0, in->rep.milan.binds}};
	struct milan_media_listener *rep = &in->rep;
	// every PDU of the stream is received, whatever its format, and counted
	// (FRAMES_RX: media.h), and its header read: sequence, mr, tu, timestamp
	milan_count_pdu(&rep->milan, MILAN_SI_FRAMES_RX);
	// the presentation time: the 64-bit gPTP time nearest the 32-bit stamp,
	// judged only when tv says the stamp is valid (4.4.4.5). It also places this
	// PDU's events in their class interval (media.h): a stream's PDUs are a class
	// interval apart on their stamps, however the receive batches them
	int64_t t_pres = now + (int32_t)(pdu->avtp_timestamp - (uint32_t)now);
	int64_t at = pdu->tv ? t_pres : now;
	unsigned gap = 0;               // PDUs lost before this one
	if (in->have_seq && pdu->seq != (uint8_t)(in->last_seq + 1u)) {
		rep->seq_mismatch++;
		media_diag_note(in->diag_path, MEDIA_RX_SEQ_GAP, 1);
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_SEQ_NUM_MISMATCH, at);
		gap = (uint8_t)(pdu->seq - in->last_seq - 1u);
	}
	in->last_seq = pdu->seq;
	in->have_seq = true;
	// IEEE 1722-2016 4.4.4.3: a toggle of mr is a media clock restart
	bool restart = in->have_mr && pdu->mr != in->last_mr;
	in->last_mr = pdu->mr;
	in->have_mr = true;
	if (restart) {
		rep->media_restarts++;
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_MEDIA_RESET, at);
		// the stream is placed again, as after an interruption (4.4.4.3: the
		// Listener adjusts quickly to the new clock), at once: also when this
		// PDU is not played (too early, another format), which would otherwise
		// take the toggle with it. The board's timeline hears of the restart
		// with the first stamp it can follow (restart_owed)
		in->restart_owed = true;
		if (in->state == L_RUNNING) {
			unlock(ls, in);
			in->state = L_WAITING;
			in->on_clock = 0;
		}
	}
	if (pdu->tu) {
		rep->timestamp_uncertain++;
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_TIMESTAMP_UNCERTAIN, at);
	}
	// now is when the receive drained the PDU, up to a tick after its arrival:
	// a stamp a little past here is not LATE_TIMESTAMP by itself, its frames
	// may still be played in time (below)
	int64_t margin = t_pres - now;
	bool early = pdu->tv && margin > (c->early_ns > 0 ? c->early_ns : 4 * (int64_t)c->pto_ns);
	if (early) {
		rep->early_timestamp++;
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_EARLY_TIMESTAMP, at);
	}
	// the input's current format (Milan v1.2 Table 5.6, UNSUPPORTED_FORMAT: a
	// PDU in any other is counted, not played): PCM INT32 at 48 kHz, its
	// channels. Stream channel j plays on the input's j-th USB channel; a format
	// with more channels than the run leaves those past it unmapped, one with
	// fewer leaves the rest of the run silent.
	unsigned ch = in->ch_now;
	size_t frames = pdu->data_len / (4u * ch);
	if (pdu->format != AAF_FORMAT_INT_32BIT || pdu->nsr != AAF_NSR_48KHZ || pdu->channels != ch ||
	    pdu->data_len % (4u * ch) != 0u || frames == 0u || frames > MAX_FRAMES) {
		rep->unsupported_format++;
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_UNSUPPORTED_FORMAT, at);
		// its frames are silence, as a lost PDU's; nothing to play for
		// interrupt_ns, though PDUs of another format arrive, interrupts it
		in->skipped++;
		if (in->state == L_RUNNING && now - in->last_rx > c->interrupt_ns) {
			stop_playback(ls, in);
		}
		if (media_diagnostics) {
			trace.word[6] = MEDIA_TRACE_FORMAT;
			media_trace_note(in->diag_path, &trace);
		}
		return;
	}
	if (early) {
		// too far in the future to process (Milan v1.2 Table 5.6): not played,
		// its frames silent as a lost PDU's, so a run of them interrupts the
		// playback as a gap would
		in->skipped++;
		if (in->state == L_RUNNING && now - in->last_rx > c->interrupt_ns) {
			stop_playback(ls, in);
		}
		if (media_diagnostics) {
			trace.word[6] = MEDIA_TRACE_EARLY;
			media_trace_note(in->diag_path, &trace);
		}
		return;
	}
	rep->frames_rx++;
	in->last_rx = now;
	if (media_diagnostics && pdu->tv) {
		rep->margin_min_ns = margin < rep->margin_min_ns ? (int32_t)margin : rep->margin_min_ns;
	}
	// a stamp to place and steer by: valid (tv), and not marked uncertain (tu,
	// it may not be gPTP time); otherwise the PDU follows the last one
	bool timed = pdu->tv && !pdu->tu;
	// the media clock the stream carries, for the board's timeline: each
	// timed stamp the stream is placed by (below); one it cannot steer by
	// ends the run
	if (!timed) {
		media_track_end(&in->track, in->ref);
	}
	if (!timed && in->state == L_WAITING) {
		if (media_diagnostics)
			media_trace_note(in->diag_path, &trace);
		return;                 // nothing to place the stream's first frame by
	}
	int64_t f = timed ? media_clock_frame_at(&ls->clock, t_pres) : in->next_f;
	// the PDUs between the last one placed and this one: lost on the way
	// (SEQ_NUM_MISMATCH), or received and not played (another format, too
	// early); their frames are silence, and the stream is still on the clock
	int64_t missed = (int64_t)gap + (int64_t)in->skipped;
	in->skipped = 0;
	bool held = false;
	bool late = false;              // LATE_TIMESTAMP (below)
	if (in->state == L_WAITING) {
		in->state = L_RUNNING;
		in->jumping = false;
		rep->active = 1;
		rep->margin_min_ns = INT32_MAX;
		rep->align_min_ns = INT32_MAX;
		rep->align_max_ns = INT32_MIN;
		in->on_clock = 0;
	} else if (f - in->next_f >= -1 && f - in->next_f <= 1) {
		// on the media clock: held exactly where the last PDU left off
		f = in->next_f;
		in->jumping = false;
		if (in->on_clock < LOCK_RUNS) {
			in->on_clock++;
		}
	} else if (missed > 0 && f - (in->next_f + missed * (int64_t)frames) >= -1 &&
		   f - (in->next_f + missed * (int64_t)frames) <= 1) {
		// after the PDUs missed, where they leave off
		f = in->next_f + missed * (int64_t)frames;
		in->jumping = false;
	} else if (!in->held && in->on_clock >= LOCK_RUNS) {
		// one PDU off the media clock by more than a frame, after a run on it:
		// one stamp late or early, not the stream moved. It is placed where the
		// stream leaves off, as a PDU without a stamp to steer by is, and the
		// board's timeline does not follow it; a second in a row is a jump.
		// Played there, it is still late if its own presentation time is
		// past (Milan v1.2 Table 5.6; IEEE 1722-2016 E.2.10): on the gPTP
		// clock, and at the playout, which already took the frame its stamp
		// names or will no longer take it (playout_write_record). The
		// playout alone would be wrong for a tick after gPTP time steps
		// back: it still stands at the old time, so a stamp a few us ahead
		// would look passed. An idle playout is judged below
		late = margin < 0 &&
		       atomic_load_explicit(&c->out->running, memory_order_acquire) &&
		       f < atomic_load_explicit(&c->out->next, memory_order_acquire) +
				   (int64_t)playout_guard(&c->out->cfg);
		f = in->next_f + missed * (int64_t)frames;
		held = true;
	} else {
		// off the media clock by more than a frame: placed afresh, the playback
		// interrupted once for the PDUs in a row that need it, and no longer
		// synchronized on the media clock (MEDIA_UNLOCKED), at once: the next
		// report may come after it is on the clock again
		rep->jumps++;
		if (!in->jumping) {
			interrupted(rep);
		}
		unlock(ls, in);
		in->jumping = true;
		in->on_clock = 0;
	}
	in->held = held;
	in->next_f = f + (int64_t)frames;
	if (timed && !held) {
		media_track_pdu(&in->track, in->ref, in->restart_owed, pdu->seq, t_pres, (unsigned)frames);
		in->restart_owed = false;
		// the input's share of the presentation error: where its first frame
		// lands against its own stamp, plus the playout's
		if (media_diagnostics) {
			int64_t err = media_clock_time_of(&ls->clock, f) - t_pres + atomic_load(&c->out->err_ns);
			in->err_sum += (double)err;
			in->err_n++;
			rep->align_min_ns = err < rep->align_min_ns ? (int32_t)err : rep->align_min_ns;
			rep->align_max_ns = err > rep->align_max_ns ? (int32_t)err : rep->align_max_ns;
		}
	}
	int32_t samples[MAX_FRAMES * MAX_CHANNELS];
	aaf_samples_to_host(samples, pdu->data, frames * ch);
	long w = playout_write_record(c->out, in->diag_path, f, in->routes, in->n_routes, ch, samples, (unsigned)frames, media_diagnostics ? &trace : NULL);
	if (c->jack != NULL && in->n_jack > 0) {
		// the jack keeps its own counts (milan-mediad logs them): the input's are the USB host's
		(void)playout_write_routed(c->jack, f, in->jack_routes, in->n_jack, ch, samples, (unsigned)frames);
	}
	if (c->loop != NULL && in->n_loop > 0 && rep->locked) {
		loop_write(ls, in->owner, in, f, samples, ch, (unsigned)frames);
	}
	if (w < 0) {
		// the playout is idle, between two placements (its back-off after the
		// USB host stopped taking frames), and has no position to judge by.
		// Running, it waits at most PLAYOUT_HOLD_MAX_NS for the receive's
		// drain: a stamp further past is late whatever the USB host does
		late |= timed && margin < -PLAYOUT_HOLD_MAX_NS;
	} else if ((size_t)w < frames) {
		// the playout had already taken them: the input lost those frames
		rep->underruns += frames - (size_t)w;
		// Stamped less far ahead than the playout's own lead (playout_lead_ns:
		// the guard), or already past: its presentation time is past at the
		// USB host, the Presentation Time Reference Plane the stamp names
		// (IEEE 1722-2016 4.3.3), and those frames could not be presented.
		// Counted as LATE_TIMESTAMP (Milan v1.2 Table 5.6; IEEE 1722-2016
		// E.2.10: it cannot be utilized, its timestamp in the past), so a PTO
		// below this listener's floor shows to a controller instead of a
		// locked input playing silence (PTO401). Early PDUs never get here;
		// frames lost with a stamp far enough ahead (the stream re-placed
		// after a jump, an interruption) are the listener's, not the stamp's
		late |= pdu->tv && margin < playout_lead_ns(&c->out->cfg);
	}
	if (late) {
		// once for the PDU, however it was found late
		rep->late_timestamp++;
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_LATE_TIMESTAMP, at);
	}
}

static void report_interval(struct listener *ls, struct state *st)
{
	const struct listener_cfg *c = &ls->cfg;
	struct milan_media_playout po;
	playout_report(c->out, &po);
	for (unsigned i = 0; i < c->n_streams; ++i) {
		struct input *in = &st->in[i];
		struct milan_media_listener *rep = &in->rep;
		if (in->err_n > 0) {
			rep->align_avg_ns = (int32_t)(in->err_sum / in->err_n);
		}
		rep->pitch = po.pitch;
		rep->in_flight_ns = po.in_flight_ns;
		set_locked(rep, synchronized(ls, i, in, st->clock_source));
		in->err_sum = 0;
		in->err_n = 0;
	}
	// an input this report shows unlocked no longer feeds the loopback
	loop_sources(ls, st);
	live_update(ls, st);
	for (unsigned i = 0; i < c->n_streams; ++i) {
		struct milan_media_listener *rep = &st->in[i].rep;
		rep->align_min_ns = INT32_MAX;
		rep->align_max_ns = INT32_MIN;
		rep->margin_min_ns = INT32_MAX;
	}
}

// One PDU of input `in`'s stream in a subtype other than AAF, received at gPTP
// time `now`: received (FRAMES_RX), its sequence_num read, which every stream
// header has, and in a format other than the input's (Milan v1.2 Table 5.6,
// UNSUPPORTED_FORMAT), so nothing of it is played. It has no AAF stamp: its
// events are placed by its arrival.
static void pdu_other(struct listener *ls, struct input *in, uint8_t seq, int64_t now)
{
	struct milan_media_listener *rep = &in->rep;
	milan_count_pdu(&rep->milan, MILAN_SI_FRAMES_RX);
	if (in->have_seq && seq != (uint8_t)(in->last_seq + 1u)) {
		rep->seq_mismatch++;
		media_diag_note(in->diag_path, MEDIA_RX_SEQ_GAP, 1);
		milan_obs_note(&in->obs, &rep->milan, MILAN_SI_SEQ_NUM_MISMATCH, now);
	}
	in->last_seq = seq;
	in->have_seq = true;
	rep->unsupported_format++;
	milan_obs_note(&in->obs, &rep->milan, MILAN_SI_UNSUPPORTED_FORMAT, now);
	// its frames are silence, as a lost PDU's; nothing to play for
	// interrupt_ns, though PDUs of another format arrive, interrupts it
	in->skipped++;
	if (in->state == L_RUNNING && now - in->last_rx > ls->cfg.interrupt_ns) {
		stop_playback(ls, in);
	}
}

// The frame's destination MAC address
static uint64_t frame_dest(const uint8_t *frame)
{
	uint64_t mac = 0;
	for (unsigned i = 0; i < 6; ++i) {
		mac = mac << 8 | frame[i];
	}
	return mac;
}

// One received frame, to every input whose stream it carries: its binding's
// stream ID and destination. Each STREAM_INPUT is a stream sink of its own
// (IEEE 1722.1-2021 8.1, 8.2.1.12), so several may be bound to one stream, and
// each receives every PDU of it. The packet socket's filter takes the bound
// destinations only; the AF_XDP steering takes every AAF PDU on its queue,
// whatever its destination, so a second talker of the same stream ID to
// another destination (a misconfigured network, IEEE 1722-2016 4.4.4.2) is
// told apart here, on both paths.
static void dispatch_kept(struct listener *ls, struct state *st, const uint8_t *frame, size_t len,
                          int64_t now, bool from_xsk, unsigned excluded)
{
	if (from_xsk && ls->cfg.crf_others != NULL)
		crf_rx_post_frame(ls->cfg.crf_others, frame, len, now);
	struct aaf_pdu pdu;
	if (aaf_parse(frame, len, &pdu)) {
		uint64_t dest = frame_dest(frame);
		for (unsigned i = 0; i < ls->cfg.n_streams; ++i) {
			struct input *in = &st->in[i];
			if (!(excluded & (1u << i)) && in->state != L_NONE && pdu.stream_id == in->stream_id && dest == in->dest_mac) {
				pdu_in(ls, in, &pdu, now);
			}
		}

		return;
	}
	struct avtp_stream_hdr h;
	if (!avtp_stream_peek(frame, len, &h)) {
		return;
	}
	uint64_t dest = frame_dest(frame);
	for (unsigned i = 0; i < ls->cfg.n_streams; ++i) {
		struct input *in = &st->in[i];
		if (!(excluded & (1u << i)) && in->state != L_NONE && h.stream_id == in->stream_id && dest == in->dest_mac) {
			pdu_other(ls, in, h.seq, now);
		}
	}
}

static void dispatch(struct listener *ls, struct state *st, const uint8_t *frame, size_t len, int64_t now, bool from_xsk)
{
	dispatch_kept(ls, st, frame, len, now, from_xsk, 0);
}

// A binding update does not own the shared receive queues. Keep every PDU
// for unchanged inputs, including fanout inputs with the same destination
// and stream ID. Only changed inputs must exclude pre-binding PDUs from
// their new counters and timeline. CRF still crosses the XSK handoff once.
static void binding_backlog(struct listener *ls, struct state *st, int fd, struct xsk *xs,
                            int64_t now, unsigned changed)
{
	uint8_t frame[FRAME_BYTES];
	ssize_t got;
	while ((got = recv(fd, frame, sizeof frame, MSG_DONTWAIT)) > 0) {
		dispatch_kept(ls, st, frame, (size_t)got, now, false, changed);
	}
	if (xs != NULL) {
		const uint8_t *f[64];
		size_t l[64];
		unsigned n;
		while ((n = xsk_rx_peek(xs, f, l, 64)) > 0) {
			for (unsigned j = 0; j < n; j++) {
				dispatch_kept(ls, st, f[j], l[j], now, true, changed);
			}
			xsk_rx_release(xs, n);
		}
	}
}

static void interruptions(struct listener *ls, struct state *st, int64_t now)
{
	for (unsigned i = 0; i < ls->cfg.n_streams; ++i) {
		struct input *in = &st->in[i];
		if (in->state == L_RUNNING && now - in->last_rx > ls->cfg.interrupt_ns) {
			stop_playback(ls, in);
		}
	}
}

static void *listener_main(void *arg)
{
	struct listener *ls = arg;
	const struct listener_cfg *c = &ls->cfg;
	static struct state st;
	memset(&st, 0, sizeof st);
	for (unsigned i = 0, off = 0; i < c->n_streams; ++i) {
		st.in[i].offset = off;
		st.in[i].ch_now = c->channels[i];
		st.in[i].ref = c->refs != NULL ? &c->refs[i] : NULL;
		st.in[i].owner = &st;
		for (unsigned j = 0; j < c->channels[i]; ++j) {
			add_route(&st.in[i], j, off + j);
		}
		off += c->channels[i];
		st.in[i].rep.pitch = 1000000;
		milan_counters_zero(&st.in[i].rep.milan, &st.in[i].obs, 0, MILAN_OBS_CLASS_A_NS);
	}
	(void)pthread_setname_np(pthread_self(), "milan-listener");

	// none valid until it receives: a failed setup leaves them so (rxsock.h)
	int ifindex = 0;
	int fd = rxsock_open(&ls->rx, c->ifname, set_filter, &ifindex);
	if (fd < 0) {
		live_update(ls, &st);
		return NULL;
	}
	ls->filter->ifindex = ifindex;
	atomic_store(&ls->filter->fd, fd);
	for (unsigned i = 0; i < c->n_streams; ++i) {
		st.in[i].rep.milan.valid = MILAN_SI_VALID;  // this thread counts all ten (media.h)
	}
	live_update(ls, &st);
	int one = 1;
	(void)setsockopt(fd, SOL_PACKET, PACKET_IGNORE_OUTGOING, &one, sizeof one);
	// room for half a second of PDUs, should the thread be held off its core
	int rcvbuf = 4 << 20;
	(void)setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &rcvbuf, sizeof rcvbuf);
	// AF_XDP on the AVTP flow's queue when the kernel has it. Its steering
	// program takes AAF and CRF Stream Data there; the packet socket holds the
	// destinations' multicast memberships and receives what the program passes:
	// their PDUs in other subtypes, and AAF on another queue
	struct xsk *xs = NULL;
	if (c->xsk_queue >= 0) {
		const char *step = "";
		xs = xsk_rx_open(c->ifname, (unsigned)c->xsk_queue, &step);
		for (unsigned i = 0; i < c->n_streams; ++i) {
			st.in[i].rep.transport = xs == NULL ? MILAN_TRANSPORT_PACKET
					       : xsk_zero_copy(xs) ? MILAN_TRANSPORT_XDP_ZERO_COPY : MILAN_TRANSPORT_XDP_COPY;
			st.in[i].rep.huge = xs != NULL && xsk_huge_pages(xs);
		}
		live_update(ls, &st);
	}
	struct timespec tick;
	media_tick_align(&tick, 0);

	static uint8_t frame[BATCH][FRAME_BYTES];
	struct mmsghdr msgs[BATCH];
	struct iovec iov[BATCH];
	int64_t next_check = 0, next_report = 0;

	while (!atomic_load(&ls->stop)) {
		int64_t now = gptp_now(c->clk);
		// what the last iteration unlocked, stopped or routed away from the
		// loopback no longer feeds it
		loop_sources(ls, &st);
		// a deadline more than a period ahead was set on a time base that has
		// moved back since (a gPTP step): it is due now
		if (now >= next_check || next_check - now > CHECK_NS) {
			next_check = now + CHECK_NS;
			unsigned changed = follow(ls, &st);
			if (changed) {
				filter_post(ls, &st);
				binding_backlog(ls, &st, fd, xs, now, changed);
				live_update(ls, &st);
			}
		}
		if (now >= next_report || next_report - now > REPORT_NS) {
			next_report = now + REPORT_NS;
			if (xs != NULL) {
				uint64_t drops = xsk_rx_drops(xs);
				for (unsigned i = 0; i < c->n_streams; ++i) {
					st.in[i].rep.xsk_drops = drops;
				}
			}
			// the last class interval with an event, counted now; the next PDU's
			// events close the others (media.h)
			for (unsigned i = 0; i < c->n_streams; ++i) {
				milan_obs_close(&st.in[i].obs, &st.in[i].rep.milan, -1);
			}
			report_interval(ls, &st);
		}

		if (c->mc != NULL) {
			media_clock_read(c->mc, &ls->clock);
		}
		if (xs != NULL) {
			// the ring, every 125 us: a wake for every slot's PDUs, not one per PDU
			tick.tv_nsec += TICK_NS;
			if (tick.tv_nsec >= 1000000000) {
				tick.tv_nsec -= 1000000000;
				tick.tv_sec++;
			}
			clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &tick, NULL);
			struct timespec m;
			clock_gettime(CLOCK_MONOTONIC, &m);
			if (ts_ns(&m) - ts_ns(&tick) > 10 * (int64_t)TICK_NS) {
				media_tick_align(&tick, 0);
			}
			// every PDU in the ring now is written below: the playout waits
			// for them (playout_drained)
			int64_t drain = gptp_now(c->clk);
			// what the steering program passed (a PDU of an input's stream in
			// another subtype), before the ring: it came before the ring's next
			// PDUs of that stream, and the sequence is judged in that order
			ssize_t got;
			while ((got = recv(fd, frame[0], FRAME_BYTES, MSG_DONTWAIT)) > 0) {
				dispatch(ls, &st, frame[0], (size_t)got, gptp_now(c->clk), false);
			}
			const uint8_t *f[64];
			size_t l[64];
			unsigned n;
			do {
				n = xsk_rx_peek(xs, f, l, 64);
				now = gptp_now(c->clk);
				for (unsigned j = 0; j < n; ++j) {
					dispatch(ls, &st, f[j], l[j], now, true);
				}
				xsk_rx_release(xs, n);
			} while (n == 64);
			drained(c, drain);
			interruptions(ls, &st, now);
			continue;
		}

		for (unsigned j = 0; j < BATCH; ++j) {
			iov[j] = (struct iovec){frame[j], FRAME_BYTES};
			memset(&msgs[j], 0, sizeof msgs[j]);
			msgs[j].msg_hdr.msg_iov = &iov[j];
			msgs[j].msg_hdr.msg_iovlen = 1;
		}
		int got = recvmmsg(fd, msgs, BATCH, MSG_WAITFORONE, NULL);
		now = gptp_now(c->clk);
		if (got <= 0) {
			// a timeout can race PDUs that came while this thread waited to run;
			// with any waiting, no stream was interrupted
			uint8_t peek;
			bool pending = recv(fd, &peek, 1, MSG_PEEK | MSG_DONTWAIT) > 0;
			for (unsigned i = 0; i < c->n_streams && !pending; ++i) {
				struct input *in = &st.in[i];
				if (in->state == L_RUNNING && now - in->last_rx > c->interrupt_ns) {
					stop_playback(ls, in);
				}
			}
			continue;
		}
		for (int j = 0; j < got; ++j) {
			dispatch(ls, &st, frame[j], msgs[j].msg_len, now, false);
		}
		// a stream that stopped while others run is interrupted as on a timeout
		interruptions(ls, &st, now);
	}
	for (unsigned i = 0; i < c->n_streams; ++i) {
		if (st.in[i].state != L_NONE) {
			want(c, -1);
		}
	}
	drained(c, 0);
	xsk_close(xs);
	return NULL;
}

int listener_start(struct listener *ls, const struct listener_cfg *cfg)
{
	memset(ls, 0, sizeof *ls);
	ls->cfg = *cfg;
	media_clock_init(&ls->clock);
	if (cfg->n_streams > MILAN_MEDIA_MAX_AAF) {
		return EINVAL;
	}
	unsigned sum = 0;
	for (unsigned i = 0; i < cfg->n_streams; ++i) {
		if (cfg->channels[i] == 0 || cfg->channels[i] > MAX_CHANNELS) {
			return EINVAL;
		}
		sum += cfg->channels[i];
	}
	if (sum > cfg->out->cfg.channels) {
		return EINVAL;
	}
	int rc = filter_start(ls);
	if (rc != 0) return rc;
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, 256u * 1024u);
	if (cfg->rt_priority > 0) {
		struct sched_param sp = {.sched_priority = cfg->rt_priority};
		pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
		pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
		pthread_attr_setschedparam(&attr, &sp);
	}
	if (cfg->cpu >= 0) {
		cpu_set_t set;
		CPU_ZERO(&set);
		CPU_SET(cfg->cpu, &set);
		pthread_attr_setaffinity_np(&attr, sizeof set, &set);
	}
	rc = pthread_create(&ls->thread, &attr, listener_main, ls);
	pthread_attr_destroy(&attr);
	if (rc != 0) filter_stop(ls);
	return rc;
}

void listener_stop(struct listener *ls)
{
	atomic_store(&ls->stop, true);
	pthread_join(ls->thread, NULL);
	filter_stop(ls);
}
