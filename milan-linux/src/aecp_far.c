// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// aecp_far.c - the datapath behind the face block (see aecp_far.h).

#include "aecp_far.h"

#include <string.h>

#include "mbx_contract.h"
#include "mbx_model.h"

// IEEE 1722.1-2021 Table 7-1
enum { STREAM_INPUT = 5u, STREAM_OUTPUT = 6u, AVB_INTERFACE = 9u, STREAM_PORT_OUTPUT = 15u, CLOCK_DOMAIN = 36u };

// IEEE 1722.1-2021 Table 7-145 (bits numbered from the most significant), the
// STREAM_OUTPUT flags this side reports
#define SI_STREAM_FORMAT_VALID 0x80000000u
#define SI_STREAM_ID_VALID 0x40000000u
#define SI_MSRP_ACC_LAT_VALID 0x20000000u
#define SI_STREAM_DEST_MAC_VALID 0x10000000u
#define SI_STREAM_VLAN_ID_VALID 0x02000000u
// Milan v1.2 5.3.7.6: the presentation time offset a talker uses by default
#define DEFAULT_PTO_NS 2000000u
// IEEE 1722.1-2021 Table 7-148, GET_AVB_INFO flags
#define AVB_AS_CAPABLE 0x01u
#define AVB_GPTP_ENABLED 0x02u
#define AVB_SRP_ENABLED 0x04u

// counters_valid: bit k for quadlet k (IEEE 1722.1-2021 7.4.42.2; Milan v1.2
// Tables 5.13 to 5.15; the streams' in media.h, Tables 5.16 and 5.17)
enum { AVB_LINK_UP = 0, AVB_LINK_DOWN = 1, AVB_GM_CHANGED = 5 };
enum { CD_LOCKED = 0, CD_UNLOCKED = 1 };

#define MEDIA_POLL_MS 100u

static uint32_t field(uint32_t word, unsigned lsb, unsigned width)
{
	return (word >> lsb) & ((width >= 32u ? 0u : 1u << width) - 1u);
}

static void put(struct aecp_far_counters *c, unsigned quadlet, uint64_t value)
{
	c->valid |= 1u << quadlet;
	c->value[quadlet] = (uint32_t)value;    // a counter's 32 bits wrap
}

// A media program's Milan counters for one stream, as it counts them: valid
// only for the quadlets it marks valid, none while milan-mediad's block is
// absent. A STREAM_INPUT's belong to one binding (media.h): while the
// datapath block shows a later not-bound to bound change than the one they
// belong to, milan-mediad has not yet zeroed them for the new binding, and
// for that binding it has counted nothing, so they read zero.
static struct aecp_far_counters stream_counters(const struct aecp_far *f, const struct milan_counters *m, int sink)
{
	struct aecp_far_counters c = {0};
	if (!f->media_valid) {
		return c;
	}
	uint32_t binds = m->binds;
	struct milan_dp dp;
	if (sink >= 0 && milan_dp_snapshot(f->dp, &dp) && (unsigned)sink < dp.n_sinks) {
		binds = dp.sinks[sink].binds;
	}
	for (unsigned k = 0; k < MILAN_COUNTERS; ++k) {
		if (m->valid & (1u << k)) {
			put(&c, k, binds == m->binds ? m->value[k] : 0u);
		}
	}
	return c;
}

// Which media program counts which stream: milan-mediad's AAF inputs
// STREAM_INPUT 0..n-1 and its CRF receive path the one after them (crf_rx.h);
// its AAF outputs STREAM_OUTPUT 0..n-1 and its CRF output the one after them.
// Any other stream of the model has none.
static struct aecp_far_counters input_counters(const struct aecp_far *f, unsigned index)
{
	struct aecp_far_counters none = {0};
	const struct milan_media *m = &f->media_copy;
	if (index >= f->cfg.n_inputs || !f->media_valid) {
		return none;
	}
	if (index < m->n_listeners && index < MILAN_MEDIA_MAX_AAF) {
		return stream_counters(f, &m->listener[index].milan, (int)index);
	}
	return index == m->n_listeners ? stream_counters(f, &m->crf.milan, (int)index) : none;
}

static struct aecp_far_counters output_counters(const struct aecp_far *f, unsigned index)
{
	struct aecp_far_counters none = {0};
	const struct milan_media *m = &f->media_copy;
	if (index >= f->cfg.n_outputs || !f->media_valid) {
		return none;
	}
	if (index < m->n_talkers && index < MILAN_MEDIA_MAX_AAF) {
		return stream_counters(f, &m->talker[index].milan, -1);
	}
	return index == m->n_talkers ? stream_counters(f, &m->crf_tx.milan, -1) : none;
}

static void stream_poll(struct aecp_far *f, struct aecp_far_counters *in, struct aecp_far_counters *out)
{
	for (unsigned k = 0; k < AECP_FAR_COUNTED; ++k) {
		in[k] = input_counters(f, k);
		out[k] = output_counters(f, k);
	}
}

static bool counters(const struct aecp_far *f, uint16_t type, uint16_t index, struct aecp_far_counters *out)
{
	memset(out, 0, sizeof *out);
	if (type == AVB_INTERFACE && index == 0u) {
		put(out, AVB_LINK_UP, f->link_ups);
		put(out, AVB_LINK_DOWN, f->link_downs);
		put(out, AVB_GM_CHANGED, f->gm_changes);
	} else if (type == CLOCK_DOMAIN && index == 0u) {
		put(out, CD_LOCKED, f->locks);
		put(out, CD_UNLOCKED, f->unlocks);
	} else if (type == STREAM_INPUT && index < f->cfg.n_inputs) {
		// against the bind count as it is now, not as the last poll saw it: a
		// binding made since then has its counters at zero (stream_counters)
		if (index < AECP_FAR_COUNTED) {
			*out = input_counters(f, index);
		}
	} else if (type == STREAM_OUTPUT && index < f->cfg.n_outputs) {
		if (index < AECP_FAR_COUNTED) {
			*out = f->output[index];
		}
	} else {
		return false;
	}
	return true;                    // a stream nothing counts: answered, none valid
}

// IEEE 1722-2016 Table I.2: an AAF format's channels_per_frame
#define AAF_CHANNELS_LSB 22u
#define AAF_CHANNELS_MASK 0x3FFull
#define AAF_CHANNELS_MAX 8u     // the model's ut family: 1 to 8 channels (Milan v1.2 6.4)

// SET_STREAM_FORMAT's verdict (aecp_face.c format; Milan v1.2 5.4.2.7): bit 0
// the stream supports the format, bit 1 every channel the datapath's own map
// store references is in it. An output runs its one format. An AAF input takes
// the 48 kHz PCM32 base format of any channel count of its family, 1 to 8
// (Milan v1.2 6.2, 6.4); the CRF input the CRF format alone. The bridge has no
// map store of its own: milan-mediad applies AECP's maps, which the core checks
// against the new format itself (aecp_maps.c), so bit 1 is always set.
static uint64_t format_verdict(const struct aecp_far *f, bool input, uint16_t index, uint64_t proposed)
{
	uint64_t model = input ? f->cfg.input_format[index] : f->cfg.output_format[index];
	if (proposed == model) {
		return 3u;
	}
	if (!input || (model >> 56 & 0x7Fu) != 0x02u) {
		return 0u;
	}
	uint64_t mask = AAF_CHANNELS_MASK << AAF_CHANNELS_LSB;
	unsigned channels = (unsigned)(proposed >> AAF_CHANNELS_LSB & AAF_CHANNELS_MASK);
	if ((proposed & ~mask) != (model & ~mask) || channels == 0u || channels > AAF_CHANNELS_MAX) {
		return 0u;
	}
	return 3u;
}

// The presentation time offset STREAM_OUTPUT `index` uses (Milan v1.2 5.3.7.6): the one milan-mediad reports for
// it, else the one a controller set, else the default.
static uint32_t pto_in_use(const struct aecp_far *f, uint16_t index)
{
	const struct milan_media *m = &f->media_copy;
	if (f->media_valid && index < m->n_talkers && index < MILAN_MEDIA_MAX_AAF) {
		return m->talker[index].pto_ns;
	}
	if (f->media_valid && index == m->n_talkers) {
		return m->crf_tx_pto_ns;
	}
	return f->pto_set[index] ? f->pto_ns[index] : DEFAULT_PTO_NS;
}

// GET_STREAM_INFO's words (aecp_face.c stream): 0 flags, 2 stream_id,
// 3 msrp_accumulated_latency, 4 {dest_mac, failure_code}, 5 failure_bridge_id,
// 6 {stream_vlan_id, flags_ex}; selector 15, SET_STREAM_FORMAT's verdict.
static bool stream_word(const struct aecp_far *f, uint16_t type, uint16_t index, unsigned sel, uint64_t proposed,
			uint64_t *data)
{
	bool input = type == STREAM_INPUT;
	if ((!input && type != STREAM_OUTPUT) || index >= (input ? f->cfg.n_inputs : f->cfg.n_outputs)) {
		return false;
	}
	if (sel == 15u) {
		*data = format_verdict(f, input, index, proposed);
		return true;
	}
	if (input) {
		*data = 0;                  // the bridge answers from ACMP's view (ctrl_app_aecp.c)
		return true;
	}
	struct milan_dp dp;
	if (!milan_dp_snapshot(f->dp, &dp) || index >= dp.n_sources || index >= MILAN_DP_MAX_SOURCES) {
		return false;
	}
	const struct milan_dp_source *s = &dp.sources[index];
	// Milan v1.2 4.3.3.1, Table 5.8: the destination is valid once MAAP allocated it and, with SRP, while
	// the source is declared (probed within 15 s, or a Listener registered for it); the AECP bridge then
	// adds REGISTERING, REGISTERING_FAILED and a declared Talker Failed's failure words from SRP
	// (ctrl_app_aecp.c output). msrp_accumulated_latency is always valid: the offset in use (Table 5.11).
	bool valid = s->dest_mac_valid && (!dp.srp || s->declared);
	switch (sel) {
	case 0:
		*data = SI_STREAM_FORMAT_VALID | SI_STREAM_ID_VALID | SI_MSRP_ACC_LAT_VALID | SI_STREAM_VLAN_ID_VALID |
			(valid ? SI_STREAM_DEST_MAC_VALID : 0u);
		break;
	case 2: *data = s->stream_id; break;
	case 3: *data = pto_in_use(f, index); break;
	case 4: *data = valid ? (s->dest_mac & 0xFFFFFFFFFFFFull) << 16 : 0u; break;
	case 6: *data = (uint64_t)s->vlan_id << 48; break;
	default: *data = 0; break;      // 5: the bridge's
	}
	return true;
}

// GET_AVB_INFO's words (aecp_face.c avb): 0 gptp_grandmaster_id,
// 1 {propagation_delay, domain, flags, msrp_mappings_count}, 8 the SR class A
// mapping {priority, vlan_id}.
static bool avb_word(const struct aecp_far *f, uint16_t index, unsigned sel, uint64_t *data)
{
	const struct softfab *sf = f->fab;
	struct milan_dp dp;
	if (index != 0u || !milan_dp_snapshot(f->dp, &dp)) {
		return false;
	}
	if (sel == 0u) {
		*data = sf->gm_known ? sf->gm_id : 0u;
	} else if (sel == 1u) {
		int64_t delay = sf->gptp_seen ? sf->gptp_last.mean_link_delay_ns : 0;
		uint32_t pd = delay <= 0 ? 0u : delay > (int64_t)UINT32_MAX ? UINT32_MAX : (uint32_t)delay;
		// IEEE 1722.1-2021 Table 7-150: SRP_ENABLED while SRP runs on the interface
		uint32_t flags = (sf->as_capable ? AVB_AS_CAPABLE : 0u) | (sf->gptp_open ? AVB_GPTP_ENABLED : 0u) |
				 (dp.srp ? AVB_SRP_ENABLED : 0u);
		*data = (uint64_t)pd << 32 | (uint64_t)0u << 24 | (uint64_t)flags << 16 | 1u;
	} else if (sel == 8u) {
		// the SR class A mapping: the Domain SRP declares (an adopted one's priority and VID,
		// 802.1Q-2018 35.2.4.3), else the configured class A priority and VID
		bool domain = dp.srp && dp.sr_vid != 0u;
		*data = (uint64_t)(domain ? dp.sr_priority : f->cfg.class_a_priority) << 16 | (domain ? dp.sr_vid : f->cfg.vlan);
	} else {
		*data = 0;
	}
	return true;
}

// The AS path of AVB_INTERFACE 0 (IEEE 1722.1-2021 7.4.41.2; Milan v1.2
// 5.4.2.24): the clockIdentity of each time-aware system from the grandmaster
// to this one, the grandmaster first.
//
// - While flexptpd's port has selected no grandmaster, this system alone. The
//   port is then down, not asCapable, or listening.
// - This system is then its own grandmaster, as GET_AVB_INFO reports
//   (gptp_status_grandmaster). IEEE 802.1AS-2020 10.3.13.2.1 and 10.3.13.2.4
//   h) set its pathTrace to thisClock alone.
// - Otherwise, flexptpd's path trace where it publishes one (gptp_shm.h,
//   layouts 2 and 3: 10.3.9.23's pathTrace, this system last, up to 63
//   entries).
// - Where it publishes none, only a path that the grandmaster, the own
//   identity and stepsRemoved determine: this system as the grandmaster, or a
//   grandmaster directly attached.
// - An earlier flexptpd publishes none, and so does a master that sends no
//   path trace or one too long to carry.
//
// False anywhere else, and while flexptpd is not seen to run: no path is known.
static bool as_path(const struct aecp_far *f, uint64_t path[GPTP_PATH_MAX], unsigned *n)
{
	const struct softfab *sf = f->fab;
	const struct gptp_status *g = &sf->gptp_last;
	*n = 0;
	if (!sf->gptp_seen) {
		return false;
	}
	if (!g->gm_present) {
		path[(*n)++] = g->own_identity;
		return true;
	}
	if (g->path_trace_n != 0u) {
		*n = g->path_trace_n < GPTP_PATH_MAX ? g->path_trace_n : GPTP_PATH_MAX;
		memcpy(path, g->path_trace, *n * sizeof path[0]);
		return true;
	}
	if (g->gm_identity == g->own_identity) {
		path[(*n)++] = g->own_identity;
		return true;
	}
	if (g->steps_removed == 0u) {
		path[(*n)++] = g->gm_identity;
		path[(*n)++] = g->own_identity;
		return true;
	}
	return false;
}

// GET_AS_PATH's words (aecp_face.c path): 0 the count, 8 the entry at the
// ordinal, of as_path's path; the window is silent while no path is known.
static bool path_word(const struct aecp_far *f, uint16_t index, unsigned sel, unsigned ord, uint64_t *data)
{
	uint64_t path[GPTP_PATH_MAX];
	unsigned n = 0;
	if (index != 0u || !as_path(f, path, &n)) {
		return false;
	}
	if (sel == 0u) {
		*data = n;
		return true;
	}
	if (sel == 8u && ord < n) {
		*data = path[ord];
		return true;
	}
	return false;
}

// Whether the AS path moved since the last call: a GET_AS_PATH notification
// is owed for it (Milan v1.2 5.4.5.2, Table 5.22), as for a grandmaster change.
static bool path_moved(struct aecp_far *f)
{
	uint64_t path[GPTP_PATH_MAX];
	unsigned n = 0;
	(void)as_path(f, path, &n);
	if (n == f->path_n && memcmp(path, f->path, n * sizeof path[0]) == 0) {
		return false;
	}
	f->path_n = n;
	memcpy(f->path, path, n * sizeof path[0]);
	return true;
}

// The EDIT window's beats (aecp_face.c edit): begin, commit, finish, abort,
// validate and apply. The core holds the maps and has checked the records
// before the begin (aecp_maps.c); milan-ctrld publishes its maps once a
// transaction finishes (datapath.h input_maps, output_maps). Once AECP is
// open, a begin is a controller's edit, refused (bit 0 clear, NOT_SUPPORTED)
// while milan-mediad does not route the port's direction by the maps: a map
// AECP accepts must be the one on the wire and at the host. Before it opens,
// the edits are the saved state's maps, committed at boot (ctrl_app_open_aecp),
// and taken whatever the media plane: they are what a controller set and the
// media plane routes once it starts (Milan v1.2 5.3.9.1, 5.3.10.1).
enum { EDIT_BEGIN = 0u, EDIT_COMMIT = 1u, EDIT_FINISH = 2u, EDIT_ABORT = 3u, EDIT_VALIDATE = 4u, EDIT_APPLY = 5u };

static bool routes_by_maps(const struct aecp_far *f, uint16_t port_type)
{
	const struct milan_media *m = &f->media_copy;
	if (!f->media_valid) {
		return false;
	}
	return port_type == STREAM_PORT_OUTPUT ? m->talker_maps_supported != 0u : m->maps_supported != 0u;
}

static uint64_t edit_beat(struct aecp_far *f, uint16_t port_type, unsigned phase, const uint32_t *r)
{
	if (phase == EDIT_BEGIN) {
		bool taken = !f->open || routes_by_maps(f, port_type);
		f->refused_edits += taken ? 0u : 1u;
		return taken ? 1u : 0u;
	}
	// A record of an ADD, as the face sends it (aecp_face.c record): the
	// stream and its channel in request word 3, the cluster and its channel
	// in word 2
	if (phase == EDIT_VALIDATE && f->add_allowed != NULL &&
	    field(r[1], MBX_EDIT_BEAT_REMOVE_LSB, MBX_EDIT_BEAT_REMOVE_WIDTH) == 0u) {
		const struct milan_dp_mapping row = {(uint16_t)(r[3] >> 16), (uint16_t)r[3], (uint16_t)(r[2] >> 16),
						     (uint16_t)r[2]};
		uint16_t index = (uint16_t)field(r[0], MBX_EDIT_REQ_INDEX_LSB, MBX_EDIT_REQ_INDEX_WIDTH);
		if (!f->add_allowed(port_type, index, &row)) {
			f->refused_records++;
			return 0u;
		}
	}
	if (phase == EDIT_FINISH) {
		f->map_edits++;
	}
	return 1u;
}

static enum mbx_model_reply answer(void *ctx, unsigned interface, unsigned window, const uint32_t *r,
				   uint64_t *data)
{
	struct aecp_far *f = ctx;
	bool ok = false;
	*data = 0;
	if (interface == 0u && window == MBX_MODEL_WIN_GSI) {
		uint16_t type = (uint16_t)field(r[0], MBX_GSI_REQ_TYPE_LSB, MBX_GSI_REQ_TYPE_WIDTH);
		uint16_t index = (uint16_t)field(r[0], MBX_GSI_REQ_INDEX_LSB, MBX_GSI_REQ_INDEX_WIDTH);
		unsigned kind = field(r[1], MBX_GSI_SEL_KIND_LSB, MBX_GSI_SEL_KIND_WIDTH);
		unsigned sel = field(r[1], MBX_GSI_SEL_SEL_LSB, MBX_GSI_SEL_SEL_WIDTH);
		unsigned ord = field(r[1], MBX_GSI_SEL_ORD_LSB, MBX_GSI_SEL_ORD_WIDTH);
		uint64_t proposed = (uint64_t)r[3] << 32 | r[2];
		ok = kind == 0u ? stream_word(f, type, index, sel, proposed, data)
		   : kind == 1u ? type == AVB_INTERFACE && avb_word(f, index, sel, data)
		   : kind == 2u ? type == AVB_INTERFACE && path_word(f, index, sel, ord, data)
		   : false;
	} else if (interface == 0u && window == MBX_MODEL_WIN_CTR) {
		uint16_t type = (uint16_t)field(r[0], MBX_CTR_REQ_TYPE_LSB, MBX_CTR_REQ_TYPE_WIDTH);
		uint16_t index = (uint16_t)field(r[0], MBX_CTR_REQ_INDEX_LSB, MBX_CTR_REQ_INDEX_WIDTH);
		unsigned word = field(r[1], MBX_CTR_WORD_WORD_LSB, MBX_CTR_WORD_WORD_WIDTH);
		struct aecp_far_counters c;
		ok = word <= 32u && counters(f, type, index, &c);
		if (ok) {
			*data = word == 32u ? c.valid : c.value[word];
		}
	} else if (interface == 0u && window == MBX_MODEL_WIN_EDIT) {
		uint16_t port_type = (uint16_t)field(r[0], MBX_EDIT_REQ_TYPE_LSB, MBX_EDIT_REQ_TYPE_WIDTH);
		ok = true;
		*data = edit_beat(f, port_type, field(r[1], MBX_EDIT_BEAT_PHASE_LSB, MBX_EDIT_BEAT_PHASE_WIDTH), r);
	}
	f->answers += ok ? 1u : 0u;
	f->silent += ok ? 0u : 1u;
	return ok ? MBX_MODEL_ANSWER : MBX_MODEL_SILENT;
}

// A commit takes the face's settings, as the fabric's datapath latches them:
// CLOCK_DOMAIN 0's source, each STREAM_INPUT's format where a controller set
// one (else the model's), and each STREAM_OUTPUT's presentation time offset
// where a controller set one (SET_STREAM_INFO, Milan v1.2 5.4.2.9). milan-ctrld
// publishes them (datapath.h).
static bool commit(void *ctx, unsigned interface, const uint32_t *block)
{
	struct aecp_far *f = ctx;
	(void)block;
	f->commits++;
	if (interface == 0u) {
		struct mbx_model_face v;
		mbx_model_face_view(&f->fab->model, 0, &v);
		f->clock_source = (uint16_t)field(v.clock, MBX_F_CLOCK_SOURCE_INDEX_LSB, MBX_F_CLOCK_SOURCE_INDEX_WIDTH);
		for (unsigned k = 0; k < f->cfg.n_inputs && k < AECP_FAR_STREAMS && k < MBX_N_PUB_SINKS; ++k) {
			bool set = field(v.snk_valid[k], MBX_F_SNK_VALID_FMT_IN_LSB, MBX_F_SNK_VALID_FMT_IN_WIDTH) != 0u;
			f->input_format[k] = set ? v.fmt_in[k] : f->cfg.input_format[k];
		}
		for (unsigned k = 0; k < f->cfg.n_outputs && k < AECP_FAR_STREAMS && k < MBX_N_PUB_SOURCES; ++k) {
			f->pto_set[k] = field(v.src_valid[k], MBX_F_SRC_VALID_PT_OFFSET_LSB, MBX_F_SRC_VALID_PT_OFFSET_WIDTH) != 0u;
			f->pto_ns[k] = f->pto_set[k] ? v.pt_offset[k] : 0u;
		}
		f->settings++;
	}
	return true;
}

void aecp_far_init(struct aecp_far *f, struct softfab *fab, const struct milan_dp *dp,
		   const struct aecp_far_config *cfg)
{
	static struct mbx_model_far side;
	memset(f, 0, sizeof *f);
	f->cfg = *cfg;
	for (unsigned k = 0; k < AECP_FAR_STREAMS; ++k) {
		f->input_format[k] = cfg->input_format[k];
	}
	f->fab = fab;
	f->dp = dp;
	side = (struct mbx_model_far){f, answer, commit};
	mbx_model_far_bind(&fab->model, &side);
}

void aecp_far_open(struct aecp_far *f)
{
	f->open = true;
}

static void raise_counters(struct aecp_far *f, uint16_t type, uint16_t index)
{
	mbx_model_face_event(&f->fab->model, 0, MBX_MODEL_EV_COUNTERS, type, index);
}

void aecp_far_poll(struct aecp_far *f)
{
	struct softfab *sf = f->fab;
	// the AVB_INTERFACE: link transitions, grandmaster and asCapable
	if (sf->link_up != f->link_up) {
		f->link_up = sf->link_up;
		if (f->link_up) {
			f->link_ups++;
		} else {
			f->link_downs++;
		}
		raise_counters(f, AVB_INTERFACE, 0);
		mbx_model_face_event(&sf->model, 0, MBX_MODEL_EV_AVB, 0, 0);
	}
	// GPTP_GM_CHANGED counts a change from one grandmaster to another (Milan
	// v1.2 Table 5.1, "Number of gPTP GM changes, since boot"); the first one
	// known since boot replaces none, and is not counted. This clock standing
	// as its own grandmaster before the port has received any Announce since
	// it last came up is no grandmaster yet either: no BMCA has compared it
	// with any other time-aware system (IEEE 802.1AS-2011 10.3.9.2 infoIs
	// Disabled/Aged, 10.3.12.1.4 updtRolesTree), it is what a port that is
	// down, not asCapable, or still listening reports. So the first foreign
	// grandmaster after boot or a link flap is not counted, and a return to the
	// same one is no change; a grandmaster lost while Announces were being
	// received (this clock then takes over), or a different one, still counts.
	uint64_t gm = sf->gm_known ? sf->gm_id : 0u;
	uint64_t chosen = (sf->gm_own && !sf->gm_heard) ? 0u : gm;
	if (chosen != 0u && chosen != f->gm_counted) {
		if (f->gm_counted != 0u) {
			f->gm_changes++;
			raise_counters(f, AVB_INTERFACE, 0);
		}
		f->gm_counted = chosen;
	}
	if (gm != f->gm_id || sf->as_capable != f->as_capable) {
		f->gm_id = gm;
		f->as_capable = sf->as_capable;
		mbx_model_face_event(&sf->model, 0, MBX_MODEL_EV_AVB, 0, 0);
		mbx_model_face_event(&sf->model, 0, MBX_MODEL_EV_ASP, 0, 0);
	}
	if (path_moved(f)) {
		mbx_model_face_event(&sf->model, 0, MBX_MODEL_EV_ASP, 0, 0);
	}
	// the rest of what Milan v1.2 Table 5.22 notifies GET_AVB_INFO on: the propagation delay, and the SR class A
	// priority and VLAN ID, which follow an adopted SRP domain (avb_word)
	uint64_t delay_flags, class_a;
	if (avb_word(f, 0, 1u, &delay_flags) && avb_word(f, 0, 8u, &class_a) &&
	    (delay_flags != f->avb_delay_flags || class_a != f->avb_class_a)) {
		f->avb_delay_flags = delay_flags;
		f->avb_class_a = class_a;
		mbx_model_face_event(&sf->model, 0, MBX_MODEL_EV_AVB, 0, 0);
	}
	// the CLOCK_DOMAIN: locked to its CLOCK_SOURCE. INTERNAL is always locked:
	// the device generates that media clock itself, and Milan v1.2 5.3.11.2
	// leaves "locked" to the manufacturer, so flexptpd's lock and status do not
	// count. On a media clock input, milan-mediad's media clock following it
	// (media.h clock, media_clock.h). Edges only: LOCKED is UNLOCKED (+1).
	// Until milan-mediad's block shows the CLOCK_SOURCE set (its next 100 ms
	// update), it says nothing of the new source: the lock stays as it was,
	// so SET_CLOCK_SOURCE to a locked source moves neither counter.
	bool taking = f->clock_source != 0u && f->media_valid && f->media_copy.clock.source != f->clock_source;
	bool locked = f->clock_source == 0u || (taking ? f->domain_locked
						       : f->media_valid && f->media_copy.clock.locked != 0u);
	if (locked != f->domain_locked) {
		f->domain_locked = locked;
		if (locked) {
			f->locks++;
		} else {
			f->unlocks++;
		}
		raise_counters(f, CLOCK_DOMAIN, 0);
	}
	// the streams: milan-mediad's block, every MEDIA_POLL_MS
	uint64_t now = softfab_now_ms(sf);
	if (now < f->next_media_ms) {
		return;
	}
	f->next_media_ms = now + MEDIA_POLL_MS;
	// A busy publisher is not a counter reset. The seqlock reader may also
	// leave an incomplete copy on failure, so commit only a complete sample.
	// Keep the last published counters until a new sample is available.
	struct milan_media sample;
	if (!milan_media_read(f->cfg.media_name, &sample)) {
		return;
	}
	f->media_copy = sample;
	f->media_valid = true;
	struct aecp_far_counters in[AECP_FAR_COUNTED], out[AECP_FAR_COUNTED];
	stream_poll(f, in, out);
	for (unsigned k = 0; k < AECP_FAR_COUNTED; ++k) {
		if (memcmp(&in[k], &f->input[k], sizeof in[k]) != 0) {
			f->input[k] = in[k];
			raise_counters(f, STREAM_INPUT, (uint16_t)k);
		}
		if (memcmp(&out[k], &f->output[k], sizeof out[k]) != 0) {
			f->output[k] = out[k];
			raise_counters(f, STREAM_OUTPUT, (uint16_t)k);
		}
	}
}
