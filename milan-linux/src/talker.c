// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// talker.c - see talker.h.

#define _GNU_SOURCE
#include "talker.h"
#include "loop.h"

#include <arpa/inet.h>
#include <errno.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <sched.h>
#include <stdio.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

#include "aaf.h"
#include "audio_ring.h"
#include "cbs_qdisc.h"
#include "crf.h"
#include "loop_prefetch.h"
#include "pace.h"
#include "servo.h"
#include "talker_fifo.h"
#include "xsk.h"

// a pass's phases in milan-mediad -Z (loop_prof.h): the counter read, the source's frames and the taps, the PDUs,
// the pace, the send (to the sendto's return), the counting
static const char *const TALKER_PHASES[PROF_PHASES] = {"pmu", "ring", "build", "pace", "send", "count"};

#define SLOT_NS 125000                  // one PDU every 125 us: 6 frames at 48 kHz
#define SERVO_SLOTS 400u                // a servo update every 50 ms
#define DP_SLOTS 80u                    // the datapath block is read every 10 ms, and at its updates
#define IDLE_SLOTS 80u                  // 10 ms without a frame: the host stopped
#define PRIME_WAIT_NS 20000000          // a start waits this long for the first frames
#define RESTART_LATE_NS 50000000        // no stream active: this far behind its slots, skip to the current one
#define RESTART_EARLY_NS 50000000       // this far ahead too: the time base jumped back
#define SKIP_MARGIN_NS 125000          // a late slot is sent if it can arrive this long before its presentation time
#define STEP_NS RESTART_LATE_NS         // gPTP time ran this far ahead of the monotonic clock between wakes: it stepped forward
#define MAX_CHANNELS 64u
#define MAX_FRAMES 64u
#define MAX_PDUS (MILAN_MEDIA_MAX_AAF + 1u)
#define FRAME_BYTES 1600u
#define MAX_STREAM_CHANNELS 8u          // an AAF output's channels at most (the model's formats)
#define UNCERTAIN_HOLD_NS 2000000000LL  // tu stays set this long after a discontinuity of gPTP time
#define GM_CHANGE_HOLD_NS 250000000LL   // or this long after a clean grandmaster handover (Milan v1.2 Annex B.1.1)
#define UNMAPPED (-1)                   // a route: no USB channel feeds this stream channel, it carries silence

// One output as the datapath block describes it.
struct stream {
	bool valid;                     // it has a destination
	uint64_t stream_id;
	uint64_t dest_mac;
	uint16_t vlan_tci;
	uint32_t pto_ns;                // its presentation time offset (Milan v1.2 5.3.7.6)
};

// Which USB channel each AAF output's channel carries: route[i][j] for channel j
// of output i, or UNMAPPED. A tap's channel k is usb_channels + k.
typedef int8_t routes_t[MILAN_MEDIA_MAX_AAF][MAX_STREAM_CHANNELS];

// An output while it streams.
struct out {
	struct stream s;
	bool active;
	uint8_t seq;
	bool mr_owed;                   // the media clock restarted: MEDIA_RESET is noted with the next PDU
	struct milan_obs obs;
};

// The talker thread's view of the board's media clock (media_clock.h), from
// the timeline where there is one
static void timeline(struct talker *tk)
{
	if (tk->cfg.mc != NULL) {
		media_clock_read(tk->cfg.mc, &tk->clock);
	}
}

static void mac_bytes(uint8_t out[6], uint64_t mac)
{
	for (int i = 5; i >= 0; --i) {
		out[i] = (uint8_t)mac;
		mac >>= 8;
	}
}

// What milan-ctrld publishes for sources 0..n-1, from a snapshot of the datapath block.
static void streams_of(const struct talker *tk, const struct milan_dp *dp, struct stream *s, unsigned n)
{
	for (unsigned i = 0; i < n; ++i) {
		memset(&s[i], 0, sizeof s[i]);
		s[i].pto_ns = tk->cfg.pto_ns;
		if (i >= dp->n_sources || i >= MILAN_DP_MAX_SOURCES) {
			continue;
		}
		const struct milan_dp_source *src = &dp->sources[i];
		// a controller's offset (SET_STREAM_INFO), else this talker's default
		if (src->pto_set) {
			s[i].pto_ns = src->pto_ns;
		}
		// a destination from MAAP, and with SRP a licence: a Listener registered
		// and the reservation made (IEEE 802.1Q 35.2.4; Milan v1.2 4.3.3)
		if (!src->dest_mac_valid || (dp->srp && !src->licensed)) {
			continue;
		}
		s[i].valid = true;
		s[i].stream_id = src->stream_id;
		s[i].dest_mac = src->dest_mac;
		// tagged here, not by a VLAN device, so the frame leaves exactly as built
		s[i].vlan_tci = (uint16_t)(((unsigned)tk->cfg.priority & 7u) << 13 | (src->vlan_id & 0x0FFFu));
	}
}

// Each output channel's USB channel, from the STREAM_PORT_OUTPUTs' dynamic maps (datapath.h output_maps):
// a row {s, j, c, 0} of port p sends USB channel offset[p] + c in channel j of output s, the clusters of port p
// being the USB channels of output p's run (offset[p] its first). A channel no row names carries silence. Before
// milan-ctrld publishes any output map, each output carries its own run, as the model's default map does.
static unsigned tap_channels(const struct talker_cfg *c)
{
	unsigned n = 0;
	for (unsigned i = 0; i < c->n_taps; ++i) {
		n += c->taps[i]->channels;
	}
	return n;
}

// The source of cluster `cluster` of port p: a USB channel of the port's run,
// or past the run of the taps' port, a tap's channel, where the tap's clusters
// are (talker_tap from_end); UNMAPPED for neither. The taps' channels follow
// the USB channels in the slot's samples, in list order (read_taps).
static int cluster_source(const struct talker_cfg *c, const struct milan_dp *dp, unsigned p, const unsigned *offset,
			  unsigned cluster)
{
	if (cluster < c->channels[p]) {
		return (int)(offset[p] + cluster);
	}
	if (p != c->tap_port) {
		return UNMAPPED;
	}
	const unsigned clusters = dp->output_maps[p].clusters;
	// The clusters the end-anchored taps own are theirs on every model, active
	// or not (tap_end_reserved, also without the loopback's -u): a tap placed
	// after the run (the microphone) gets a cluster only before them. On the
	// PocketBeagle 2 model, whose port has the run and the loopback's two alone,
	// a microphone so has none: the loopback's offsets never carry it, whatever
	// -j gives.
	unsigned reserved = c->tap_end_reserved;
	for (unsigned i = 0; i < c->n_taps; ++i) {
		if (c->taps[i]->from_end > reserved) {
			reserved = c->taps[i]->from_end;
		}
	}
	const unsigned front_end = clusters >= reserved ? clusters - reserved : 0u;
	unsigned first = c->channels[p];
	for (unsigned i = 0, at = 0; i < c->n_taps; at += c->taps[i]->channels, ++i) {
		const struct talker_tap *t = c->taps[i];
		if (t->from_end != 0u) {
			if (clusters < first + t->from_end) {
				continue;       // the model has no room for it past the clusters before
			}
			first = clusters - t->from_end;
		} else if (clusters != 0u && first + t->channels > front_end) {
			continue;               // the model has no cluster of its own for it: it takes none
		}
		if (cluster >= first && cluster < first + t->channels) {
			return (int)(c->usb_channels + at + cluster - first);
		}
		first += t->channels;
	}
	return UNMAPPED;
}

static void routes_of(const struct talker_cfg *c, const struct milan_dp *dp, const unsigned *offset, routes_t route)
{
	memset(route, UNMAPPED, sizeof(routes_t));
	if (dp->n_output_ports == 0u) {
		for (unsigned i = 0; i < c->n_streams; ++i) {
			for (unsigned j = 0; j < c->channels[i]; ++j) {
				route[i][j] = (int8_t)(offset[i] + j);
			}
		}
		return;
	}
	for (unsigned p = 0; p < dp->n_output_ports && p < MILAN_DP_MAX_PORTS && p < c->n_streams; ++p) {
		const struct milan_dp_out_map *m = &dp->output_maps[p];
		for (unsigned r = 0; r < m->count && r < MILAN_DP_OUT_MAP_ROWS; ++r) {
			const struct milan_dp_mapping *x = &m->rows[r];
			// AECP checked each row against the model (aecp_maps.c); one outside this run's layout is dropped
			int from = cluster_source(c, dp, p, offset, x->cluster);
			if (x->stream < c->n_streams && x->channel < c->channels[x->stream] && from != UNMAPPED &&
			    x->cluster_channel == 0u) {
				route[x->stream][x->channel] = (int8_t)from;
			}
		}
	}
}

// The hold a change of the grandmaster the datapath block names starts. A
// clean handover, from one grandmaster to another, GM_CHANGE_HOLD_NS; any
// other change, UNCERTAIN_HOLD_NS: to or from none, which milan-ctrld names as
// 0 before it has read flexptpd and as this system's own identity after
// (gptp_status_grandmaster), and any change while flexptpd's block cannot be
// read to tell the two apart.
static int64_t gm_change_hold(uint64_t from, uint64_t to, uint64_t own)
{
	bool clean = own != 0u && from != 0u && to != 0u && from != own && to != own;
	return clean ? GM_CHANGE_HOLD_NS : UNCERTAIN_HOLD_NS;
}

// Whether the PDUs carry tu (IEEE 1722-2016 4.4.4.7; Milan v1.2 4.3.5.2): from a
// discontinuity of gPTP time until it has been stable for a hold. A step of the
// time model, whose count the calibrating thread writes (read relaxed: a late
// read delays tu by one datapath read), or of the PHC flexptpd counts
// (phc_stepped, at every slot): UNCERTAIN_HOLD_NS, the time base moved. A
// change of the grandmaster: gm_change_hold(), for each change the thread
// reads. It reads the block while it runs: while its outputs stream, and with
// none while the USB loopback's hook keeps it running (-u, as on the board).
// So a link loss that makes this system its own grandmaster and finds the
// other again holds tu 2 s from the return, outputs started within it
// included. A thread stopped with its outputs sees no change meanwhile: under
// the grandmaster they stopped with they start again with no tu. The first
// read only records the grandmaster, so outputs first started under a steady
// one carry none either.
static bool uncertain(struct talker *tk, const struct milan_dp *dp)
{
	struct talker_uncertainty *u = &tk->uncertainty;
	uint32_t steps = __atomic_load_n(&tk->cfg.clk->steps, __ATOMIC_RELAXED);
	int64_t mono = milan_mono_ns();
	if (!u->seen) {
		u->phc_steps = gptp_phc_steps(tk->cfg.clk);
	}
	int64_t hold = 0;
	if (u->seen && steps != u->steps) {
		hold = UNCERTAIN_HOLD_NS;
	} else if (u->seen && dp->gm_id != u->gm_id) {
		hold = gm_change_hold(u->gm_id, dp->gm_id, gptp_own_identity(tk->cfg.clk));
	}
	// a grandmaster change does not cut short the hold of a step
	if (hold != 0 && mono + hold > u->until_ns) {
		u->until_ns = mono + hold;
	}
	u->seen = true;
	u->gm_id = dp->gm_id;
	u->steps = steps;
	return mono < u->until_ns;
}

// A step of the PHC since the last slot, as flexptpd counts it at the moment
// it makes it (gptp_time.h): tu from this slot's PDUs on, and for
// UNCERTAIN_HOLD_NS after. The time model, and the presentation times with
// it, take the step at the calibrating thread's next measurement, which it
// makes at its next tick (milan_mediad.c); until then the PDUs say their
// times are uncertain (IEEE 1722-2016 4.4.4.7). One relaxed load a slot.
static bool phc_stepped(struct talker *tk)
{
	struct talker_uncertainty *u = &tk->uncertainty;
	uint32_t steps = gptp_phc_steps(tk->cfg.clk);
	if (steps == u->phc_steps) {
		return false;
	}
	u->phc_steps = steps;
	u->until_ns = milan_mono_ns() + UNCERTAIN_HOLD_NS;
	return true;
}

// A changed presentation time offset starts the stream over: a streaming output refuses SET_STREAM_INFO
// (Milan v1.2 5.4.2.9), so under SRP the offset only changes between two runs
static bool same(const struct stream *a, const struct stream *b)
{
	return a->valid == b->valid && a->stream_id == b->stream_id && a->dest_mac == b->dest_mac &&
	       a->vlan_tci == b->vlan_tci && a->pto_ns == b->pto_ns;
}

// One sample of a slot's frame f: a USB channel's, a tap's, or silence.
static int32_t sample_of(int route, const int32_t *usb, const int32_t *tap, unsigned f, unsigned usb_channels,
			 unsigned tap_width)
{
	if (route == UNMAPPED) {
		return 0;
	}
	if ((unsigned)route < usb_channels) {
		return usb[f * usb_channels + (unsigned)route];
	}
	return tap[f * tap_width + (unsigned)route - usb_channels];
}

// One output's samples for a slot, by its routes, from the USB frames and the taps'
static void route_samples(int32_t *samples, const int32_t *usb, const int32_t *tap, unsigned frames,
			  unsigned usb_channels, unsigned tap_width, const int8_t *route, unsigned channels)
{
	/* A full stream usually selects eight adjacent USB channels. */
	if (channels == 8 && route[0] >= 0 && (unsigned)route[0] + 8 <= usb_channels) {
		unsigned j = 1;
		while (j < 8 && route[j] == route[0] + (int)j)
			++j;
		if (j == 8) {
			for (unsigned f = 0; f < frames; ++f)
				memcpy(samples + f * 8, usb + f * usb_channels + route[0], 8 * sizeof(*usb));
			return;
		}
	}

	for (unsigned f = 0; f < frames; ++f) {
		for (unsigned j = 0; j < channels; ++j) {
			samples[f * channels + j] = sample_of(route[j], usb, tap, f, usb_channels, tap_width);
		}
	}
}

// Every tap's frames of the slot from frame f, side by side in one frame of tap_width.
static void read_taps(const struct talker_cfg *c, int64_t f, int32_t *tap, unsigned frames, unsigned tap_width)
{
	int32_t one[MAX_FRAMES * TALKER_MAX_TAP_CHANNELS];
	for (unsigned i = 0, at = 0; i < c->n_taps; at += c->taps[i]->channels, ++i) {
		const unsigned ch = c->taps[i]->channels;
		c->taps[i]->read(c->taps[i], f, one, frames);
		for (unsigned k = 0; k < frames; ++k) {
			memcpy(&tap[k * tap_width + at], &one[k * ch], sizeof(int32_t) * ch);
		}
	}
}

static int open_socket(const struct talker_cfg *cfg)
{
	int fd = socket(AF_PACKET, SOCK_RAW | SOCK_CLOEXEC, 0);
	if (fd < 0) {
		return -errno;
	}
	// protocol 0: this socket sends and never receives
	struct sockaddr_ll sll = {.sll_family = AF_PACKET, .sll_ifindex = (int)if_nametoindex(cfg->ifname)};
	if (sll.sll_ifindex == 0 || bind(fd, (struct sockaddr *)&sll, sizeof sll) != 0 ||
	    setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &cfg->priority, sizeof cfg->priority) != 0) {
		int err = -errno;
		close(fd);
		return err ? err : -ENODEV;
	}
	return fd;
}

// The report: one entry per AAF output and the CRF output, the CRF output's
// offset, and the map_seq of the output maps the routes come from.
struct report {
	struct milan_media_talker t[MILAN_MEDIA_MAX_AAF];
	struct milan_media_crf_tx x;
	uint32_t crf_pto_ns;
	uint32_t map_seq;
};

static void live_update(struct talker *tk, const struct report *r)
{
	shmblk_begin(&tk->live);
	memcpy(tk->live.t, r->t, sizeof r->t);
	tk->live.x = r->x;
	if (media_diagnostics) {
		uint64_t stamp = milan_mono_ns();
		for (unsigned i = 0; i < tk->cfg.n_streams; ++i)
			tk->live.t[i].milan.sample_ns = stamp;
		tk->live.x.milan.sample_ns = stamp;
	}
	tk->live.crf_pto_ns = r->crf_pto_ns;
	tk->live.map_seq = r->map_seq;
	shmblk_end(&tk->live);
}

void talker_report(const struct talker *tk, struct milan_media *m)
{
	struct talker_live copy;
	if (shmblk_snapshot(&tk->live, &copy, sizeof copy)) {
		memcpy(m->talker, copy.t, sizeof copy.t[0] * tk->cfg.n_streams);
		m->crf_tx = copy.x;
		m->crf_tx_pto_ns = copy.crf_pto_ns;
		m->talker_map_seq = copy.map_seq;
	}
}

// What the report says of the outputs' offsets and routes, from the datapath block's latest copy
static void report_settings(struct report *rep, const struct stream *now, unsigned n, uint32_t map_seq)
{
	for (unsigned i = 0; i < n; ++i) {
		rep->t[i].pto_ns = now[i].pto_ns;
	}
	rep->crf_pto_ns = now[n].pto_ns;
	rep->map_seq = map_seq;
}

// Read and drop `frames` frames.
static void discard(struct audio_src *src, long frames)
{
	int32_t scratch[MAX_FRAMES * MAX_CHANNELS];
	while (frames > 0) {
		long n = frames > (long)MAX_FRAMES ? (long)MAX_FRAMES : frames;
		if (src->read(src, scratch, (unsigned)n) <= 0) {
			return;
		}
		frames -= n;
	}
}

// Milan v1.2 Table 5.4: a start zeroes MEDIA_RESET, TIMESTAMP_UNCERTAIN and
// FRAMES_TX. The first two count the intervals in which the PDUs this output
// sends carried a toggled mr or a set tu; FRAMES_TX counts each PDU (media.h).
static void out_start(struct out *o, const struct stream *s, struct milan_counters *c, uint64_t *starts)
{
	o->s = *s;
	o->active = true;
	o->seq = 0;
	o->mr_owed = false;
	milan_counters_zero(c, &o->obs, 1u << MILAN_SO_STREAM_START | 1u << MILAN_SO_STREAM_STOP, MILAN_OBS_CLASS_A_NS);
	c->value[MILAN_SO_STREAM_START]++;
	(*starts)++;
}

static void out_stop(struct out *o, struct milan_counters *c, uint64_t *stops)
{
	if (!o->active) {
		return;
	}
	o->active = false;
	milan_obs_close(&o->obs, c, -1);
	c->value[MILAN_SO_STREAM_STOP]++;
	(*stops)++;
}

// -Z, the loop in busy mode: the USB capture from the playout thread's ring from now on, no ALSA call here after the
// ring's first fill (audio_ring.h)
static void ring_on(struct talker *tk)
{
	if (tk->ring_on || tk->cfg.src_ring_on == NULL) {
		return;
	}
	tk->cfg.src_ring_on(tk->cfg.src);
	tk->ring_on = true;
	prof_syscalls(loop_prof_on(tk->cfg.loop), 2u);  // the fill: the PCM's avail and read
}

// The outputs, from the first that streams to the last: until the talker is
// told to stop, or no output is left with a destination.
static void run(struct talker *tk, int fd, struct xsk *xs, struct report *rep)
{
	const struct talker_cfg *c = &tk->cfg;
	struct audio_src *src = c->src;
	const unsigned n = c->n_streams;
	const unsigned fpp = c->frames_per_pdu;
	struct servo servo;
	servo_init(&servo, c->level_target, (double)src->pitch_min - 1e6, (double)src->pitch_max - 1e6);
	src->set_pitch(src, 1000000);
	const unsigned tap_width = tap_channels(c);
	for (unsigned i = 0; i < c->n_taps; ++i) {
		if (c->taps[i]->restart != NULL) {
			c->taps[i]->restart(c->taps[i]);
		}
	}

	// start on a buffer that holds level_target frames, or on silence if the
	// host is not sending
	long a = src->avail(src);
	discard(src, a > 0 ? a : 0);

	// the priming wait runs on CLOCK_MONOTONIC, which a gPTP step cannot stretch
	struct timespec m;
	clock_gettime(CLOCK_MONOTONIC, &m);
	int64_t deadline = ts_ns(&m) + PRIME_WAIT_NS;
	while (src->avail(src) < (long)c->level_target && !atomic_load(&tk->stop)) {
		clock_gettime(CLOCK_MONOTONIC, &m);
		if (ts_ns(&m) >= deadline) {
			break;
		}
		struct timespec ts = {0, 50000};
		prof_syscalls(loop_prof_on(c->loop), 1u);
		nanosleep(&ts, NULL);
	}

	// the first slot's wake at least one slot ahead, its frame in the origin's
	// phase of six: on INTERNAL, the absolute 125 us grid
	const struct media_clock *mc = &tk->clock;
	timeline(tk);
	int64_t f = media_clock_frame_at(mc, gptp_now(c->clk) + c->lead_ns + 2 * SLOT_NS);
	f += (MEDIA_CLOCK_SLOT_FRAMES - (f - mc->origin) % MEDIA_CLOCK_SLOT_FRAMES) % MEDIA_CLOCK_SLOT_FRAMES;
	int64_t t0 = media_clock_time_of(mc, f);
	uint32_t epoch = mc->epoch;
	bool mr = false;                // the streams' mr, toggled at each media clock restart
	struct tfifo fifo;
	tfifo_init(&fifo, c->level_target, fpp, IDLE_SLOTS, src->avail(src) >= (long)c->level_target);

	struct out outs[MILAN_MEDIA_MAX_AAF];
	struct out crf;
	memset(outs, 0, sizeof outs);
	memset(&crf, 0, sizeof crf);
	unsigned offset[MILAN_MEDIA_MAX_AAF];
	for (unsigned i = 0, off = 0; i < n; ++i) {
		offset[i] = off;
		off += c->channels[i];
	}
	struct milan_dp dp;
	if (!milan_dp_snapshot(c->dp, &dp)) {
		return;
	}
	struct stream now[MAX_PDUS];
	streams_of(tk, &dp, now, n + 1u);
	routes_t route;
	routes_of(c, &dp, offset, route);
	report_settings(rep, now, n, dp.map_seq);
	bool tu = uncertain(tk, &dp);
	uint8_t srcmac[6];
	mac_bytes(srcmac, c->src_mac != 0 ? c->src_mac : dp.mac);
	for (unsigned i = 0; i < n; ++i) {
		rep->t[i].pitch = 1000000;
		rep->t[i].level_min = INT32_MAX;
		rep->t[i].level_max = INT32_MIN;
		if (now[i].valid) {
			out_start(&outs[i], &now[i], &rep->t[i].milan, &rep->t[i].stream_starts);
			rep->t[i].active = 1;
			rep->t[i].stream_id = now[i].stream_id;
			rep->t[i].dest_mac = now[i].dest_mac;
			rep->t[i].t0 = (uint64_t)t0;
		}
	}
	if (c->crf && now[n].valid) {
		out_start(&crf, &now[n], &rep->x.milan, &rep->x.stream_starts);
		rep->x.active = 1;
		rep->x.stream_id = now[n].stream_id;
		rep->x.dest_mac = now[n].dest_mac;
	}

	static int32_t usb[MAX_FRAMES * MAX_CHANNELS];
	static int32_t tap[MAX_FRAMES * TALKER_MAX_TAP_CHANNELS];
	static int32_t samples[MAX_FRAMES * MAX_CHANNELS];
	static uint8_t frames[MAX_PDUS][FRAME_BYTES];
	struct mmsghdr msgs[MAX_PDUS];
	struct iovec iov[MAX_PDUS];
	struct out *sent[MAX_PDUS];

	uint64_t taken = 0;             // frames read from the source since the start
	double level_sum = 0;
	unsigned level_n = 0;
	int32_t late_max = 0;
	int32_t late_worst = 0, late_worst_wake = 0;
	uint64_t late_last = 0;
	uint64_t overruns = 0, late = 0;
	long pitch = 1000000;
	int64_t pace_mark = 0;          // when the last slot's PDUs could go, on the monotonic clock (0: none yet). A skip or
	                                // a rebase keeps it: a slot after either still leaves the pace after the PDUs before
	uint64_t skipped = 0;           // slots not sent, owed after a wake too late for them
	int64_t prev_gptp = 0, prev_mono = 0; // the last wake, on gPTP time and on the monotonic clock
	unsigned np_last = 0;           // the last slot's PDUs, in frames[] and iov[]: the next prefetch's guide

	for (uint64_t k = 0; !atomic_load(&tk->stop); ++k, f += MEDIA_CLOCK_SLOT_FRAMES) {
		// the slot's time on the media clock; a new epoch of it is a media clock
		// restart, which every stream marks from this slot on (IEEE 1722-2016 4.4.4.3)
		timeline(tk);
		bool restarted = mc->epoch != epoch;
		if (restarted) {
			epoch = mc->epoch;
			mr = !mr;
			for (unsigned i = 0; i < n; ++i) {
				outs[i].mr_owed = true;
			}
			crf.mr_owed = true;
		}
		int64_t t = media_clock_time_of(mc, f);

		// the slot's PDUs go lead_ns before its time, so a wake up to that late
		// still sends them by it. A gPTP step rebases the next slot, retaining
		// the licensed streams and counters.
		// milan-mediad -Z: the thread owns its core and spins instead (loop.h)
		bool on = loop_follow(c->loop, xs);
		// the pass's phases and counters in busy mode (loop_prof.h), TALKER_PHASES: NULL otherwise, a no-op
		struct loop_prof *pf = on ? &c->loop->prof : NULL;
		if (pf != NULL && prof_pf_due(pf, t - c->lead_ns - gptp_now(c->clk))) {
			// in the spin, once: what this slot's pass will touch (loop_prefetch.h), the last slot's PDUs its guide
			struct prof_pf pm;
			prof_pf_begin(pf, &pm);
			struct pf_set ps;
			pf_reset(&ps);
			size_t lens[MAX_PDUS];
			for (unsigned j = 0; j < np_last; ++j) {
				lens[j] = iov[j].iov_len;
				pf_add(&ps, frames[j], iov[j].iov_len, true);
			}
			xsk_tx_lines(xs, lens, np_last, &ps);
			if (c->src_ring_on != NULL) {
				audio_ring_lines(src, fpp, &ps);
			}
			pf_add(&ps, usb, sizeof(int32_t) * fpp * c->usb_channels, true);
			for (unsigned i = 0; i < n; ++i) {
				if (outs[i].active) {
					pf_add(&ps, &outs[i], sizeof outs[i], true);
				}
			}
			if (crf.active) {
				pf_add(&ps, &crf, sizeof crf, true);
			}
			pf_touch(&ps);
			prof_pf_end(pf, &pm, ps.lines);
		}
		int64_t ahead = on ? gptp_spin_until(c->clk, t - c->lead_ns) : gptp_sleep_until(c->clk, t - c->lead_ns);
		int64_t work0 = on ? milan_mono_ns() : 0;
		prof_begin(pf);
		if (on) {
			ring_on(tk);
			if (c->src_ring_on == NULL) {
				prof_syscalls(pf, 2u);  // no ring: this slot's avail and read are the PCM's own
			}
		}
		// the sleep never ends before its time, but when gPTP time went back
		// past the whole wait: a step, as above
		int64_t now_gptp = gptp_now(c->clk), now_mono = milan_mono_ns();
		int64_t woke = now_gptp - (t - c->lead_ns);
		prof_when(pf, now_gptp, woke);
		// A late wake is the talker's (stopped or not scheduled: both clocks
		// moved, the skip below) or a forward step of gPTP time (it moved
		// further than the monotonic clock, beyond any rate difference). A
		// step past STEP_NS is a jump of the time base, as a step back is
		// (v4.0.1 rebased past the same 50 ms); a smaller one is a late wake
		// like any other. The two clocks are read one after the other, so a
		// thread preempted between the reads sees them apart by as long as
		// it was off its core (2.5 ms on the host model): no step either
		int64_t mono_adv = now_mono - prev_mono;
		bool stepped = prev_mono != 0 && (now_gptp - prev_gptp) - mono_adv > STEP_NS + mono_adv / 1000;
		prev_gptp = now_gptp;
		prev_mono = now_mono;
		if (ahead > RESTART_EARLY_NS || woke < 0 || stepped) {
			// An epoch change already marked this slot's restart. Otherwise
			// mark the discontinuity here; each output counts it only when
			// its next PDU is successfully sent (including the CRF output).
			// The time base jumped: its timestamps are uncertain
			// (IEEE 1722-2016 4.4.4.7) until it holds again.
			if (!restarted) {
				mr = !mr;
				for (unsigned i = 0; i < n; ++i) {
					outs[i].mr_owed = true;
				}
				crf.mr_owed = true;
			}
			tu = true;
			tk->uncertainty.until_ns = milan_mono_ns() + UNCERTAIN_HOLD_NS;
			f = media_clock_frame_at(mc, gptp_now(c->clk) + c->lead_ns + 2 * SLOT_NS);
			f += (MEDIA_CLOCK_SLOT_FRAMES - (f - mc->origin) % MEDIA_CLOCK_SLOT_FRAMES) % MEDIA_CLOCK_SLOT_FRAMES;
			f -= MEDIA_CLOCK_SLOT_FRAMES; // the loop advances to the rebased slot
			continue;
		}
		// A late wake (the process was stopped, or not scheduled) owes the
		// slots since. The pace sends them back no faster than a shaper
		// would (below), which takes SLOT_NS / pace slots per slot owed, so
		// the lag only shrinks from here. A slot is still sent if it can
		// reach a listener one class A interval before its presentation
		// time: a wake that late costs no audio (the stamps are as ever,
		// 1722-2016 4.4.4.2). The slots older than that are not sent: the
		// streams skip them and their sequence numbers with them, which a
		// listener sees as lost PDUs (IEEE 1722-2016 4.4.4.6), on an
		// unchanged media clock (no mr) and certain time (no tu). Time and
		// clock did not move, the talker did. With no stream active, all
		// the slots owed are skipped.
		bool any = crf.active;
		int64_t pto_min = INT64_MAX;
		for (unsigned i = 0; i < n; ++i) {
			if (outs[i].active) {
				any = true;
				if (outs[i].s.pto_ns < pto_min) {
					pto_min = outs[i].s.pto_ns;
				}
			}
		}
		if (crf.active && crf.s.pto_ns < pto_min) {
			pto_min = crf.s.pto_ns;
		}
		int64_t keep = any ? (int64_t)c->fixed_delay_ns + pto_min - SKIP_MARGIN_NS : 0;
		if (keep < 0) {
			keep = 0;
		}
		bool skip = woke > keep && woke >= SLOT_NS && (any || woke > RESTART_LATE_NS);
		if (skip) {
			// down to a lag of keep, never past the current slot
			uint64_t k_skip = (uint64_t)((woke - keep + SLOT_NS - 1) / SLOT_NS);
			if (k_skip > (uint64_t)(woke / SLOT_NS)) {
				k_skip = (uint64_t)(woke / SLOT_NS);
			}
			for (uint64_t j = 0; j < k_skip; ++j) {
				if (crf.active && media_clock_crf_event(mc, f + (int64_t)j * MEDIA_CLOCK_SLOT_FRAMES)) {
					crf.seq++;
				}
			}
			for (unsigned i = 0; i < n; ++i) {
				if (outs[i].active) {
					outs[i].seq += (uint8_t)k_skip;
				}
			}
			f += (int64_t)k_skip * MEDIA_CLOCK_SLOT_FRAMES;
			skipped += k_skip;
			t = media_clock_time_of(mc, f);
			woke = gptp_now(c->clk) - (t - c->lead_ns);
		}
		// the time the slot's PDUs are sent for, never before it, and their
		// presentation time less each output's PTO: the fixed delay after it (talker.h)
		int64_t t_out = t - c->lead_ns;
		int64_t t_pres = t_out + c->fixed_delay_ns;

		long level = src->avail(src);
		if (level < 0) {
			if (media_diagnostics) {
				for (unsigned i = 0; i < n; ++i)
					if (outs[i].active)
						media_diag_note(i, MEDIA_CAPTURE_XRUN, 1);
			}
			level = 0;
		}
		// a host that stopped can leave a few frames, fewer than a PDU: what
		// tells it is that nothing new came in (talker_fifo.h)
		uint64_t total = taken + (uint64_t)level;

		// the frames that came in after the wake was due, because it was late,
		// are not an excess: judge, and steer, the level the slot's wake saw
		long lag = woke > 0 ? (long)(woke * 48 / 1000000) : 0;
		long seen = level > lag ? level - lag : 0;
		uint64_t diag_over = 0;
		// the frames of the slots skipped go with them, so what is sent next
		// is what comes in now, not the backlog the servo would drain for seconds
		if (seen > (long)c->level_max || (skip && seen > (long)c->level_target)) {
			long excess = seen - (long)c->level_target;
			discard(src, excess);
			taken += (uint64_t)excess;
			overruns += (uint64_t)excess;
			diag_over = (uint64_t)excess;
			level -= excess;
			seen = c->level_target;
		}

		bool diag_running = fifo.state == TFIFO_RUNNING ||
				    (fifo.state == TFIFO_PRIMING && fifo.resuming);
		bool have = false;
		switch (tfifo_slot(&fifo, total, level)) {
		case TFIFO_TAKE:
			have = src->read(src, usb, fpp) == (long)fpp;
			if (have) {
				taken += fpp;
			} else {
				tfifo_short(&fifo);
			}
			break;
		case TFIFO_STOPPED: {
			// what the host left goes, so a restart primes on fresh frames
			long left = src->avail(src);
			if (left > 0) {
				discard(src, left);
				taken += (uint64_t)left;
			}
			src->set_pitch(src, 1000000);
			servo_init(&servo, c->level_target, servo.lo, servo.hi);
			pitch = 1000000;
			break;
		}
		case TFIFO_SILENCE:
			break;
		}
		if (media_diagnostics) {
			for (unsigned i = 0; i < n; ++i)
				if (outs[i].active) {
					media_diag_note(i, MEDIA_TX_RING_OVER, diag_over);
					if (!have && diag_running)
						media_diag_note(i, MEDIA_TX_RING_UNDER, fpp);
				}
		}
		if (!have) {
			memset(usb, 0, sizeof(int32_t) * fpp * c->usb_channels);
		}
		if (c->loopback != NULL) {
			c->loopback->write(c->loopback, f, have ? usb : NULL, fpp, c->usb_channels);
		}
		read_taps(c, f, tap, fpp, tap_width);
		prof_mark(pf);  // "ring": the source's frames and the taps

		if (phc_stepped(tk)) {
			tu = true;
		}

		// every output's PDU of this slot, and the CRF's on its 2 ms grid, in one send
		unsigned np = 0;
		for (unsigned i = 0; i < n; ++i) {
			struct out *o = &outs[i];
			if (!o->active) {
				continue;
			}
			route_samples(samples, usb, tap, fpp, c->usb_channels, tap_width, route[i], c->channels[i]);
			struct aaf_params p = {
				.stream_id = o->s.stream_id,
				.vlan_tci = o->s.vlan_tci,
				.mr = mr,
				.tu = tu,
				.channels = c->channels[i],
				.frames = fpp,
			};
			mac_bytes(p.dst, o->s.dest_mac);
			memcpy(p.src, srcmac, 6);
			size_t len = aaf_build(frames[np], FRAME_BYTES, &p, o->seq++, true, (uint32_t)(t_pres + o->s.pto_ns),
					       samples);
			iov[np] = (struct iovec){frames[np], len};
			sent[np] = o;
			np++;
		}
		if (crf.active && media_clock_crf_event(mc, f)) {
			struct crf_pdu p = {
				.vlan_tci = crf.s.vlan_tci,
				.sv = true,
				.mr = mr,
				.tu = tu,
				.seq = crf.seq++,
				.type = CRF_TYPE_AUDIO_SAMPLE,
				.stream_id = crf.s.stream_id,
				.pull = CRF_MILAN_PULL,
				.base_frequency = CRF_MILAN_BASE_FREQUENCY,
				.data_len = 8,
				.timestamp_interval = CRF_MILAN_INTERVAL,
				.n_timestamps = 1,
				.timestamps = {(uint64_t)(t_pres + crf.s.pto_ns)},
			};
			uint8_t dst[6];
			mac_bytes(dst, crf.s.dest_mac);
			size_t len = crf_build(frames[np], FRAME_BYTES, dst, srcmac, &p);
			iov[np] = (struct iovec){frames[np], len};
			sent[np] = &crf;
			np++;
		}
		prof_mark(pf);  // "build": the PDUs
		// a late wake must not send the slots it owes back to back: each
		// stream leaves as its own credit-based shaper would send it, no
		// sooner than SLOT_NS less the pace after its last PDU (talker.h).
		// The class's shaper paces the class, not a stream. The wait is
		// under a slot and only after a late wake (pace.h: slept, its last
		// stretch spun). It is on the local clock, which no gPTP step moves:
		// the spacing is the wire's.
		int64_t pace = atomic_load_explicit(&tk->pace_ns, memory_order_relaxed);
		if (pace > 0 && pace_mark != 0) {
			pace_mark = on ? pace_spin(pace_mark + SLOT_NS - pace) : pace_wait(pace_mark + SLOT_NS - pace);
		} else {
			pace_mark = milan_mono_ns();
		}
		prof_mark(pf);  // "pace"
		int ok = 0;
		if (xs != NULL && np > 0) {
			const uint8_t *ptrs[MAX_PDUS];
			size_t lens[MAX_PDUS];
			for (unsigned j = 0; j < np; ++j) {
				ptrs[j] = iov[j].iov_base;
				lens[j] = iov[j].iov_len;
			}
			ok = (int)xsk_tx_send(xs, ptrs, lens, np);
		} else if (on) {
			// a slot with no PDU polls all the same: completions, and the NAPI's hold-off kept from expiring
			xsk_tx_poll(xs);
		} else if (np > 0) {
			memset(msgs, 0, sizeof(msgs[0]) * np);
			for (unsigned j = 0; j < np; ++j) {
				msgs[j].msg_hdr.msg_iov = &iov[j];
				msgs[j].msg_hdr.msg_iovlen = 1;
			}
			ok = sendmmsg(fd, msgs, np, MSG_DONTWAIT);
			if (ok < 0) {
				ok = 0;
			}
		}
		prof_mark(pf);  // "send": to the sendto's return
		np_last = np;
		for (unsigned j = 0; j < np; ++j) {
			struct out *o = sent[j];
			bool is_crf = o == &crf;
			if ((int)j >= ok) {
				if (is_crf) {
					rep->x.send_errors++;
				} else {
					rep->t[o - outs].send_errors++;
				}
				continue;
			}
			// one more PDU sent (FRAMES_TX: media.h), and what it carried (Milan
			// v1.2 Table 5.4), in the class interval of its slot time t: mr toggled
			// for a media clock restart, noted with the first PDU that carries it;
			// tu, set while gPTP is uncertain
			struct milan_counters *ctr = is_crf ? &rep->x.milan : &rep->t[o - outs].milan;
			milan_count_pdu(ctr, MILAN_SO_FRAMES_TX);
			if (o->mr_owed) {
				o->mr_owed = false;
				milan_obs_note(&o->obs, ctr, MILAN_SO_MEDIA_RESET, t);
			}
			if (tu) {
				milan_obs_note(&o->obs, ctr, MILAN_SO_TIMESTAMP_UNCERTAIN, t);
			}
			if (is_crf) {
				rep->x.pdus++;
			} else {
				rep->t[o - outs].frames_tx++;
			}
		}

		if (on) {
			loop_work(c->loop, milan_mono_ns() - work0);
		}
		prof_end(pf);   // "count"

		// how long after the slot's time its PDUs went to the interface
		if (media_diagnostics) {
			int64_t sent = gptp_now(c->clk) - t;
			if (sent > c->late_ns) {
				late++;
				late_last = (uint64_t)milan_mono_ns();
			}
			if (sent > late_max) {
				late_max = sent > INT32_MAX ? INT32_MAX : (int32_t)sent;
			}
			if (sent > late_worst) {
				late_worst = sent > INT32_MAX ? INT32_MAX : (int32_t)sent;
				late_worst_wake = woke > INT32_MAX ? INT32_MAX : (int32_t)woke;
			}
		}
		if (fifo.state == TFIFO_RUNNING) {
			level_sum += (double)seen;
			level_n++;
			if (media_diagnostics) {
				for (unsigned i = 0; i < n; ++i) {
					rep->t[i].level_min = seen < rep->t[i].level_min ? (int32_t)seen : rep->t[i].level_min;
					rep->t[i].level_max = seen > rep->t[i].level_max ? (int32_t)seen : rep->t[i].level_max;
				}
			}
		}

		if ((k + 1) % SERVO_SLOTS == 0u) {
			int32_t avg = 0;
			if (fifo.state == TFIFO_RUNNING && level_n > 0) {
				double o = servo_step(&servo, level_sum / level_n, (double)level_n * SLOT_NS * 1e-9);
				long p = 1000000 + (long)(o >= 0 ? o + 0.5 : o - 0.5);
				if (p != pitch) {
					src->set_pitch(src, p);
					pitch = p;
				}
				avg = (int32_t)(level_sum / level_n * 1000.0);
			}
			for (unsigned i = 0; i < n; ++i) {
				struct milan_media_talker *r = &rep->t[i];
				r->locked = r->active && fifo.state == TFIFO_RUNNING && servo.locked;
				r->pitch = (uint32_t)pitch;
				r->underruns = fifo.underruns;
				r->overruns = overruns;
				r->late = late;
				r->late_max_ns = late_max;
				r->late_worst_ns = late_worst;
				r->late_worst_wake_ns = late_worst_wake;
				r->late_last_ns = late_last;
				r->skipped = skipped;
				if (level_n > 0) {
					r->level_avg_milli = avg;
				}
				if (outs[i].active) {
					milan_obs_close(&outs[i].obs, &r->milan, t);
				}
			}
			if (crf.active) {
				milan_obs_close(&crf.obs, &rep->x.milan, t);
			}
			live_update(tk, rep);
			level_sum = 0;
			level_n = 0;
			late_max = 0;
			for (unsigned i = 0; i < n; ++i) {
				rep->t[i].level_min = INT32_MAX;
				rep->t[i].level_max = INT32_MIN;
			}
		}

		// each output follows its source: a new or moved destination restarts it,
		// one taken away stops it, and the others run on; the routes change at
		// the next slot, the streams running on (Milan v1.2 5.3.9.1). An update
		// of the block is read at the end of the slot it comes in, so no PDU goes
		// to a destination milan-ctrld took away (a MAAP range lost, a licence
		// closed) after the next slot; the block is read every DP_SLOTS slots
		// all the same, for the time model's steps uncertain() follows
		if ((milan_dp_seq(c->dp) != dp.seq || (k + 1) % DP_SLOTS == 0u) && milan_dp_snapshot(c->dp, &dp)) {
			streams_of(tk, &dp, now, n + 1u);
			routes_of(c, &dp, offset, route);
			report_settings(rep, now, n, dp.map_seq);
			tu = uncertain(tk, &dp);
			bool any = false;
			for (unsigned i = 0; i <= n; ++i) {
				bool is_crf = i == n;
				if (is_crf && !c->crf) {
					continue;
				}
				struct out *o = is_crf ? &crf : &outs[i];
				struct milan_counters *ctr = is_crf ? &rep->x.milan : &rep->t[i].milan;
				uint64_t *starts = is_crf ? &rep->x.stream_starts : &rep->t[i].stream_starts;
				uint64_t *stops = is_crf ? &rep->x.stream_stops : &rep->t[i].stream_stops;
				if (o->active && !same(&o->s, &now[i])) {
					out_stop(o, ctr, stops);
				}
				if (!o->active && now[i].valid) {
					out_start(o, &now[i], ctr, starts);
				}
				if (is_crf) {
					rep->x.active = o->active;
					rep->x.stream_id = o->s.stream_id;
					rep->x.dest_mac = o->s.dest_mac;
				} else {
					rep->t[i].active = o->active;
					rep->t[i].stream_id = o->s.stream_id;
					rep->t[i].dest_mac = o->s.dest_mac;
				}
				any = any || o->active;
			}
			if (!any && c->loopback == NULL) {
				break;
			}
		}
	}
	for (unsigned i = 0; i < n; ++i) {
		out_stop(&outs[i], &rep->t[i].milan, &rep->t[i].stream_stops);
		rep->t[i].active = 0;
		rep->t[i].locked = 0;
		rep->t[i].pitch = 1000000;
	}
	out_stop(&crf, &rep->x.milan, &rep->x.stream_stops);
	rep->x.active = 0;
	src->set_pitch(src, 1000000);
	live_update(tk, rep);
}

static bool any_stream(const struct talker *tk)
{
	struct milan_dp dp;
	if (!milan_dp_snapshot(tk->cfg.dp, &dp)) {
		return false;
	}
	struct stream s[MAX_PDUS];
	streams_of(tk, &dp, s, tk->cfg.n_streams + 1u);
	for (unsigned i = 0; i < tk->cfg.n_streams; ++i) {
		if (s[i].valid) {
			return true;
		}
	}
	return tk->cfg.crf && s[tk->cfg.n_streams].valid;
}

static void *talker_main(void *arg)
{
	struct talker *tk = arg;
	const struct talker_cfg *c = &tk->cfg;
	static struct report rep;
	memset(&rep, 0, sizeof rep);
	for (unsigned i = 0; i < c->n_streams; ++i) {
		rep.t[i].level_target = (int32_t)c->level_target;
		rep.t[i].pto_ns = c->pto_ns;
		rep.t[i].pitch = 1000000;
		rep.t[i].milan.valid = MILAN_SO_VALID;  // this thread counts all five (media.h)
	}
	if (c->crf) {
		rep.x.milan.valid = MILAN_SO_VALID;
	}
	rep.crf_pto_ns = c->pto_ns;
	live_update(tk, &rep);
	(void)pthread_setname_np(pthread_self(), "milan-talker");
	// its sleeps end on time, the pace waits' (pace_wait) within their spin: a thread with no real-time policy
	// otherwise wakes up to its timer slack late, 50 us by default (a real-time one has none)
	(void)prctl(PR_SET_TIMERSLACK, 1UL, 0UL, 0UL, 0UL);

	// AF_XDP on the class A queue when the kernel has it, else the packet socket
	struct xsk *xs = NULL;
	if (c->xsk_queue >= 0) {
		const char *step = "";
		xs = xsk_tx_open(c->ifname, (unsigned)c->xsk_queue, &step);
		if (xs == NULL && c->say != NULL) {
			c->say(LOG_WARNING, "talker: AF_XDP on %s queue %d failed at %s: %s; the packet socket sends",
			       c->ifname, c->xsk_queue, step, strerror(errno));
		}
		uint8_t transport = xs == NULL ? MILAN_TRANSPORT_PACKET
				  : xsk_zero_copy(xs) ? MILAN_TRANSPORT_XDP_ZERO_COPY : MILAN_TRANSPORT_XDP_COPY;
		for (unsigned i = 0; i < c->n_streams; ++i) {
			rep.t[i].transport = transport;
			rep.t[i].huge = xs != NULL && xsk_huge_pages(xs);
		}
		live_update(tk, &rep);
	}
	if (c->loop != NULL) {
		c->loop->prof.names = TALKER_PHASES;
		loop_publish(c->loop, xs);
	}
	int fd = -1;
	while (!atomic_load(&tk->stop)) {
		bool on = loop_follow(c->loop, xs);
		if (on) {
			ring_on(tk);
		}
		if (fd < 0) {
			prof_syscalls(loop_prof_on(c->loop), 6u);
			fd = open_socket(c);
		}
		if (fd < 0 || (c->loopback == NULL && !any_stream(tk))) {
			// nothing to send: what the host sends goes, so a start primes afresh
			long a = c->src->avail(c->src);
			discard(c->src, a > 0 ? a : 0);
			if (on) {
				prof_idle(&c->loop->prof);
				prof_syscalls(&c->loop->prof, 1u);      // the wait below
			}
			struct timespec ts = {0, 10000000};
			nanosleep(&ts, NULL);
			continue;
		}
		run(tk, fd, xs, &rep);
	}
	xsk_close(xs);
	if (fd >= 0) {
		close(fd);
	}
	return NULL;
}

int64_t talker_pace_ns(uint64_t link_bps)
{
	return link_bps != 0u ? (int64_t)(MAX_FRAME_OCTETS * 8u * 1000000000ull / link_bps) : 0;
}

void talker_set_pace(struct talker *tk, int64_t pace_ns)
{
	atomic_store_explicit(&tk->pace_ns, pace_ns, memory_order_relaxed);
}

int talker_start(struct talker *tk, const struct talker_cfg *cfg)
{
	memset(tk, 0, sizeof *tk);
	tk->cfg = *cfg;
	atomic_init(&tk->pace_ns, cfg->pace_ns);
	media_clock_init(&tk->clock);
	unsigned sum = 0;
	for (unsigned i = 0; i < cfg->n_streams; ++i) {
		sum += cfg->channels[i];
		if (cfg->channels[i] == 0) {
			return EINVAL;
		}
	}
	if (cfg->n_streams > MILAN_MEDIA_MAX_AAF || sum > cfg->usb_channels || cfg->usb_channels > MAX_CHANNELS ||
	    cfg->frames_per_pdu > MAX_FRAMES || cfg->level_target > cfg->level_max || cfg->n_taps > TALKER_MAX_TAPS ||
	    tap_channels(cfg) > TALKER_MAX_TAP_CHANNELS || (cfg->n_taps > 0 && cfg->tap_port >= cfg->n_streams)) {
		return EINVAL;
	}
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	// the default 8 MB stack would be locked whole under mlockall(MCL_FUTURE)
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
	int rc = pthread_create(&tk->thread, &attr, talker_main, tk);
	pthread_attr_destroy(&attr);
	return rc;
}

void talker_stop(struct talker *tk)
{
	atomic_store(&tk->stop, true);
	pthread_join(tk->thread, NULL);
}
