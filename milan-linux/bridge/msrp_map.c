// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// msrp_map.c - see msrp_map.h.
//
// Known gaps (milestone 12, MSRP MAP stream state, round 2)
// The skeleton is not admission-safe. StreamID reuse, destination ownership
// under contention and active latency guarantees are incomplete. Keep it
// disabled in release builds until milestone 12 in the bridge design closes.
//
// The map records what lwSRP indicated (the registrations) and what it asked
// lwSRP to declare. propagate() derives every declaration from the
// registrations and applies the difference, so the outcome does not depend on
// the order the registrations arrived in. An indication only records and
// marks the map dirty: lwSRP must not be called from inside one.

#include "msrp_map.h"

#include <stdlib.h>
#include <string.h>

#include "shish_lan/mrp.h"

// Keep a bounded second bank for waiting registrations and recently withdrawn
// FirstValues. A full record table rejects unknown IDs before lwSRP allocates.
#define STREAM_RECORDS (2 * MSRP_MAP_MAX_STREAMS)
#define REUSE_DELAY (2 * MRP_LEAVEALL_TIME_CS)

struct talker {
	enum msrp_map_talker type;
	struct msrp_talker_failed attr;  // failure_info counts for a Talker Failed only
};

struct registration {
	struct talker value;
	uint64_t withdrawal;  // start of the current Registrar Leave, in centiseconds
	unsigned new_to;  // destinations still owed this New indication
};

struct stream {
	bool used;
	struct msrp_stream_id id;
	// registered on each port, as lwSRP indicated
	struct registration advertise[MSRP_MAP_MAX_PORTS];
	struct registration failed[MSRP_MAP_MAX_PORTS];
	uint64_t claim_order;  // arrival order among live Talkers, independent of record reuse
	struct msrp_talker_adv first;
	bool has_first;
	uint64_t reuse_after;
	bool admitted;
	bool waiting;
	bool retired;  // eligible for recycling after lwSRP releases its last record
	unsigned listener_new[MSRP_MAP_MAX_PORTS];
	enum msrp_listener_decl listener[MSRP_MAP_MAX_PORTS];
	// declared on each port by this bridge
	struct talker talker_out[MSRP_MAP_MAX_PORTS];
	enum msrp_listener_decl listener_out[MSRP_MAP_MAX_PORTS];
	enum msrp_map_entry entry[MSRP_MAP_MAX_PORTS];
};

struct msrp_map {
	struct msrp_ctx ctx;  // first: lwSRP hands it back in every indication
	struct msrp_map_config config;
	struct mrp_app *app;
	bool as_capable[MSRP_MAP_MAX_PORTS];
	bool domain_changed[MSRP_MAP_MAX_PORTS];
	bool core[MSRP_MAP_MAX_PORTS];
	struct stream streams[STREAM_RECORDS];
	unsigned refused;
	uint64_t next_claim;
	uint64_t now;  // starts at one so zero means no withdrawal
	// A registration, a Domain or asCapable changed, or lwSRP refused a
	// declaration: propagate() has work.
	bool dirty;
};

// ---- the tables ----------------------------------------------------------------

enum msrp_listener_decl msrp_map_incoming(enum msrp_listener_decl listener, enum msrp_map_talker talker)
{
	if (listener == MSRP_LISTENER_DECL_IGNORE || talker == MSRP_MAP_TALKER_NONE)
		return MSRP_LISTENER_DECL_IGNORE;
	return talker == MSRP_MAP_TALKER_FAILED ? MSRP_LISTENER_DECL_ASKING_FAILED : listener;
}

enum msrp_listener_decl msrp_map_merge(enum msrp_listener_decl first, enum msrp_listener_decl second)
{
	if (first == MSRP_LISTENER_DECL_IGNORE)
		return second;
	if (second == MSRP_LISTENER_DECL_IGNORE || second == first)
		return first;
	return MSRP_LISTENER_DECL_READY_FAILED;
}

enum msrp_map_entry msrp_map_entry_of(enum msrp_listener_decl listener, enum msrp_map_talker talker)
{
	if (listener == MSRP_LISTENER_DECL_IGNORE && talker == MSRP_MAP_TALKER_NONE)
		return MSRP_MAP_NO_ENTRY;
	if (talker == MSRP_MAP_TALKER_ADVERTISE &&
	    (listener == MSRP_LISTENER_DECL_READY || listener == MSRP_LISTENER_DECL_READY_FAILED))
		return MSRP_MAP_FORWARDING;
	return MSRP_MAP_FILTERING;
}

// ---- registrations, from lwSRP's indications -----------------------------------

static struct stream *stream_of(struct msrp_map *map, const struct msrp_stream_id *id, bool create)
{
	struct stream *spare = NULL;
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *s = &map->streams[i];
		if (s->used && memcmp(&s->id, id, sizeof *id) == 0)
			return s;
		if (!s->used && !spare)
			spare = s;
	}
	if (!create)
		return NULL;
	if (!spare) {
		map->refused++;
		return NULL;
	}
	memset(spare, 0, sizeof *spare);
	spare->used = true;
	map->dirty = true;
	spare->id = *id;
	return spare;
}

static unsigned other_ports(const struct msrp_map *map, uint8_t port)
{
	return ((1u << map->config.n_ports) - 1) & ~(1u << port);
}

// Called by lwSRP after wire validation and before it allocates an attribute.
// Only the configured class can affect the boundary. All its legal Domains
// fit in a finite key space (8 priorities and 4094 VIDs per participant).
static bool interested(void *ctx, uint8_t port, uint8_t type, const void *value)
{
	struct msrp_map *map = ctx;
	(void)port;
	if (type == MSRP_ATTR_TYPE_DOMAIN) {
		const struct msrp_domain *domain = value;
		return domain->class_id == map->config.domain.class_id && domain->priority < 8 &&
		       domain->vid >= 1 && domain->vid <= 4094;
	}
	return stream_of(map, value, true) != NULL;
}

// Failed and Advertise have distinct Registrars. A New can leave both
// registered. An ordinary Join can replace the other type inside lwSRP.
static struct registration *registered(struct stream *s, uint8_t p)
{
	return s->failed[p].value.type ? &s->failed[p] : &s->advertise[p];
}

static int talker_port(struct msrp_map *map, struct stream *s)
{
	for (uint8_t p = 0; p < map->config.n_ports; p++)
		if (registered(s, p)->value.type)
			return p;
	return -1;
}

static void talker_registered(struct msrp_map *map, uint8_t port, enum msrp_map_talker type,
	const void *attr, size_t attr_len, bool is_new)
{
	struct stream *s = stream_of(map, attr, true);  // a Talker's value starts with its StreamID
	if (!s)
		return;
	struct registration *reg = type == MSRP_MAP_TALKER_FAILED ? &s->failed[port] : &s->advertise[port];
	if (!s->claim_order)
		s->claim_order = ++map->next_claim;
	reg->value.type = type;
	memcpy(&reg->value.attr, attr, attr_len);
	reg->value.attr.talker.priority_and_rank &= 0xf0;  // low four bits are reserved
	// Failed takes precedence when both types are registered. Forward
	// New with the effective declaration and retire any superseded event.
	if (s->failed[port].value.type)
		s->advertise[port].new_to = 0;
	if (is_new)
		registered(s, port)->new_to |= other_ports(map, port);
	if (!s->has_first) {
		s->first = reg->value.attr.talker;
		s->has_first = true;
	}
	s->reuse_after = 0;
	map->dirty = true;
}

static void on_talker_advertise(struct msrp_ctx *ctx, uint8_t port, const struct msrp_talker_adv *attr, bool is_new)
{
	talker_registered((struct msrp_map *)ctx, port, MSRP_MAP_TALKER_ADVERTISE, attr, sizeof *attr, is_new);
}

static void on_talker_failed(struct msrp_ctx *ctx, uint8_t port, const struct msrp_talker_failed *attr, bool is_new)
{
	talker_registered((struct msrp_map *)ctx, port, MSRP_MAP_TALKER_FAILED, attr, sizeof *attr, is_new);
}

static void on_listener(struct msrp_ctx *ctx, uint8_t port, const struct msrp_stream_id *id,
	enum msrp_listener_decl decl, bool is_new)
{
	struct msrp_map *map = (struct msrp_map *)ctx;
	struct stream *s = stream_of(map, id, decl != MSRP_LISTENER_DECL_IGNORE);
	if (!s)
		return;
	s->listener[port] = decl;
	if (is_new)
		s->listener_new[port] |= other_ports(map, port);
	map->dirty = true;
}

static void on_domain(struct msrp_ctx *ctx, uint8_t port, const struct msrp_domain *domain, bool is_new)
{
	struct msrp_map *map = (struct msrp_map *)ctx;
	(void)domain;
	(void)is_new;
	map->domain_changed[port] = true;
	map->dirty = true;
}

// lwSRP indicates removal only after LeaveTime. Observe the transition to
// LV so this grace period counts towards the two LeaveAllTimes. A refresh
// returning this Registrar to IN cancels its pending withdrawal.
static void observe_withdrawal(void *ctx, const struct mrp_transition *t)
{
	if (t->reg_from == t->reg_to || (t->attr_type != MSRP_ATTR_TYPE_TALKER_ADV &&
	    t->attr_type != MSRP_ATTR_TYPE_TALKER_FAILED))
		return;
	struct msrp_map *map = ctx;
	struct stream *s = stream_of(map, t->attr_val, false);
	if (s) {
		struct registration *reg = t->attr_type == MSRP_ATTR_TYPE_TALKER_ADV ?
		                           &s->advertise[t->port_id] : &s->failed[t->port_id];
		reg->withdrawal = t->reg_to == MRP_REG_STATE_LV ? map->now : 0;
	}
}

static void on_leave(struct msrp_ctx *ctx, uint8_t port, uint8_t attr_type, const void *attr)
{
	struct msrp_map *map = (struct msrp_map *)ctx;
	if (attr_type == MSRP_ATTR_TYPE_DOMAIN) {
		on_domain(ctx, port, attr, false);
		return;
	}
	struct stream *s = stream_of(map, attr, false);
	if (!s)
		return;
	switch (attr_type) {
	case MSRP_ATTR_TYPE_LISTENER:
		s->listener[port] = MSRP_LISTENER_DECL_IGNORE;
		s->listener_new[port] = 0;
		break;
	case MSRP_ATTR_TYPE_TALKER_ADV:
	case MSRP_ATTR_TYPE_TALKER_FAILED: {
		struct registration *reg = attr_type == MSRP_ATTR_TYPE_TALKER_ADV ? &s->advertise[port] : &s->failed[port];
		uint64_t withdrawal = reg->withdrawal ? reg->withdrawal : map->now;
		*reg = (struct registration){ 0 };
		if (talker_port(map, s) < 0)
			s->reuse_after = withdrawal + REUSE_DELAY;
		break;
	}
	}
	map->dirty = true;
}

// ---- propagation ---------------------------------------------------------------

bool msrp_map_boundary(const struct msrp_map *map, uint8_t port)
{
	return port >= map->config.n_ports || !map->as_capable[port] || !map->core[port];
}

struct domain_scan {
	uint8_t priority;
	bool matched;
	bool conflict;
};

static void count_domain(void *ctx, const struct mrp_attr_status *status)
{
	struct domain_scan *scan = ctx;
	if (status->attr_type != MSRP_ATTR_TYPE_DOMAIN || status->reg == MRP_REG_STATE_MT)
		return;
	const struct msrp_domain *d = status->attr_val;
	if (d->priority == scan->priority)
		scan->matched = true;
	else
		scan->conflict = true;
}

static bool same_first(const struct msrp_talker_adv *a, const struct msrp_talker_adv *b)
{
	return memcmp(a->dest_mac, b->dest_mac, sizeof a->dest_mac) == 0 && a->vlan_id == b->vlan_id &&
	       a->max_frame_size == b->max_frame_size && a->max_interval_frames == b->max_interval_frames &&
	       a->priority_and_rank == b->priority_and_rank;
}

// Simultaneous ingresses fail closed. Only a sole ingress can forward.
static unsigned failure_code(struct msrp_map *map, struct stream *s, int from)
{
	if (!s->admitted)
		return 10;  // out of MSRP resources
	for (uint8_t p = 0; p < map->config.n_ports; p++) {
		if (p != from && registered(s, p)->value.type)
			return 4;  // competing Talkers
	}
	const struct registration *types[] = { &s->advertise[from], &s->failed[from] };
	for (unsigned i = 0; i < 2; i++)
		if (types[i]->value.type && !same_first(&s->first, &types[i]->value.attr.talker))
			return 16;  // changed FirstValue
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *other = &map->streams[i];
		if (other->admitted && other->claim_order < s->claim_order && other->first.vlan_id == s->first.vlan_id &&
		    memcmp(s->first.dest_mac, other->first.dest_mac, sizeof s->first.dest_mac) == 0)
			return 5;  // an earlier admitted stream holds this DA/VID
	}
	return 0;
}

// What the bridge declares on a port for the Talker registered on port from.
static struct talker talker_for(const struct msrp_map *map, struct stream *s, int from, uint8_t port, unsigned failure)
{
	struct talker out = { .type = MSRP_MAP_TALKER_NONE };
	if (from < 0 || registered(s, port)->value.type)
		return out;
	// 35.2.4: a port forwards declarations for the SR classes it supports only.
	if (s->first.priority_and_rank >> 5 != map->config.domain.priority)
		return out;
	out = registered(s, from)->value;
	uint32_t *latency = &out.attr.talker.accumulated_latency, hop = map->config.latency_ns[port];
	*latency = *latency > UINT32_MAX - hop ? UINT32_MAX : *latency + hop;
	if (!failure && out.type == MSRP_MAP_TALKER_ADVERTISE && msrp_map_boundary(map, port))
		failure = MSRP_FAILURE_EGRESS_NOT_AVB_CAPABLE;
	if (failure && out.type == MSRP_MAP_TALKER_ADVERTISE) {
		out.type = MSRP_MAP_TALKER_FAILED;
		memcpy(out.attr.failure_info, map->config.bridge_id, 8);
		out.attr.failure_info[8] = (uint8_t)failure;
	}
	return out;
}

static bool talker_equal(const struct talker *a, const struct talker *b)
{
	const struct msrp_talker_adv *x = &a->attr.talker, *y = &b->attr.talker;
	if (a->type != b->type)
		return false;
	if (a->type == MSRP_MAP_TALKER_NONE)
		return true;
	if (a->type == MSRP_MAP_TALKER_FAILED && memcmp(a->attr.failure_info, b->attr.failure_info, 9) != 0)
		return false;
	return same_first(x, y) && x->accumulated_latency == y->accumulated_latency;
}

static uint8_t talker_attr_type(enum msrp_map_talker type)
{
	return type == MSRP_MAP_TALKER_ADVERTISE ? MSRP_ATTR_TYPE_TALKER_ADV : MSRP_ATTR_TYPE_TALKER_FAILED;
}

// Make a port's Talker declaration the wanted one. lwSRP refuses a request
// while the port holds an MRPDU its send function did not take: -1, to retry.
static int declare_talker(struct msrp_map *map, struct stream *s, uint8_t port, const struct talker *want, bool is_new)
{
	struct talker *out = &s->talker_out[port];
	// Leave followed immediately by ordinary Join moves even a quiet
	// Applicant to an active state so a changed value goes on the wire.
	if (out->type && (out->type != want->type || (!is_new && !talker_equal(out, want)))) {
		if (mrp_mad_leave(map->app, port, talker_attr_type(out->type), &out->attr) < 0)
			return -1;
		out->type = MSRP_MAP_TALKER_NONE;
	}
	if (want->type == MSRP_MAP_TALKER_NONE)
		return 0;
	if (mrp_mad_join(map->app, port, talker_attr_type(want->type), &want->attr, is_new) < 0)
		return -1;
	*out = *want;
	return 0;
}

static int declare_listener(struct msrp_map *map, struct stream *s, uint8_t port, enum msrp_listener_decl want, bool is_new)
{
	if (want && s->listener_out[port] && !is_new &&
	    msrp_withdraw_listener(map->app, port, &s->id) < 0)
		return -1;
	int r = want == MSRP_LISTENER_DECL_IGNORE ? msrp_withdraw_listener(map->app, port, &s->id)
	                                          : msrp_join_listener(map->app, port, &s->id, want, is_new);
	if (r < 0)
		return -1;
	s->listener_out[port] = want;
	return 0;
}

static bool has_registration(const struct msrp_map *map, struct stream *s)
{
	for (uint8_t p = 0; p < map->config.n_ports; p++)
		if (registered(s, p)->value.type || s->listener[p] != MSRP_LISTENER_DECL_IGNORE)
			return true;
	return false;
}

static bool propagate_stream(struct msrp_map *map, struct stream *s)
{
	int from = talker_port(map, s);
	struct registration *source = from < 0 ? NULL : registered(s, from);
	const struct msrp_talker_adv *talker = source ? &source->value.attr.talker : NULL;
	unsigned failure = source ? failure_code(map, s, from) : 0;
	unsigned listener_new = 0;
	enum msrp_listener_decl merged = MSRP_LISTENER_DECL_IGNORE;
	bool done = true;

	for (uint8_t p = 0; p < map->config.n_ports; p++) {
		struct talker want = talker_for(map, s, from, p, failure);
		bool is_new = want.type && (source->new_to & (1u << p));
		if (is_new || !talker_equal(&want, &s->talker_out[p])) {
			if (declare_talker(map, s, p, &want, is_new) < 0)
				done = false;
			else if (source)
				source->new_to &= ~(1u << p);
		}
		if (want.type && s->listener[p] != MSRP_LISTENER_DECL_IGNORE)
			listener_new |= s->listener_new[p];
		// Tables 35-11 and 35-12 take the Talker as this bridge declares it
		// on the Listener's port. The Talker's own port has none, so a
		// Listener registered there adds nothing to the merge.
		merged = msrp_map_merge(merged, msrp_map_incoming(s->listener[p], want.type));
		enum msrp_map_entry entry = msrp_map_entry_of(s->listener[p], want.type);
		if (entry != s->entry[p]) {
			s->entry[p] = entry;
			if (map->config.on_entry)
				map->config.on_entry(map->config.ctx, p, &s->id, talker, entry);
		}
	}
	// 35.2.4.4.3: one merged Listener, on the port with the Talker registration.
	for (uint8_t p = 0; p < map->config.n_ports; p++) {
		enum msrp_listener_decl want = p == from ? merged : MSRP_LISTENER_DECL_IGNORE;
		if (want != s->listener_out[p] || (want && (listener_new & (1u << p)))) {
			if (declare_listener(map, s, p, want, listener_new & (1u << p)) < 0)
				done = false;
			else
				for (uint8_t ingress = 0; ingress < map->config.n_ports; ingress++)
					s->listener_new[ingress] &= ~(1u << p);
		}
	}
	return done;
}

static void propagate(struct msrp_map *map)
{
	if (!map->dirty)
		return;
	map->dirty = false;
	for (uint8_t p = 0; p < map->config.n_ports; p++) {
		if (map->domain_changed[p]) {
			struct domain_scan scan = { .priority = map->config.domain.priority };
			mrp_attr_visit(map->app, p, count_domain, &scan);
			map->core[p] = scan.matched && !scan.conflict;
			map->domain_changed[p] = false;
		}
	}
	unsigned admitted = 0;
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *s = &map->streams[i];
		if (talker_port(map, s) < 0)
			s->claim_order = 0;
		if (!s->claim_order)
			s->admitted = false;
		admitted += s->admitted;
	}
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *s = &map->streams[i];
		if (!s->used)
			continue;
		if (s->claim_order && s->first.priority_and_rank >> 5 == map->config.domain.priority && !s->admitted) {
			if (admitted < MSRP_MAP_MAX_STREAMS) {
				s->admitted = true;
				s->waiting = false;
				admitted++;
			} else if (!s->waiting) {
				s->waiting = true;
				map->refused++;
			}
		}
	}
	// All admitted DA/VID claims must be visible before declaring any stream.
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *s = &map->streams[i];
		if (!s->used)
			continue;
		if (!propagate_stream(map, s)) {
			map->dirty = true;
			continue;
		}
		s->retired = !s->has_first && !has_registration(map, s);
	}
}

// Keep the ID charged to this map until even the last outbound Leave has
// retired in lwSRP. This also bounds observer-only records between TX retries.
static void retain_id(void *ctx, const struct mrp_attr_status *status)
{
	if (status->attr_type == MSRP_ATTR_TYPE_DOMAIN)
		return;
	struct stream *s = stream_of(ctx, status->attr_val, false);
	if (s)
		s->retired = false;
}

static void reclaim(struct msrp_map *map)
{
	bool recycling = false;
	for (unsigned i = 0; i < STREAM_RECORDS; i++)
		recycling |= map->streams[i].used && map->streams[i].retired;
	for (uint8_t p = 0; p < map->config.n_ports; p++) {
		mrp_reclaim(map->app, p);
		if (recycling)
			mrp_attr_visit(map->app, p, retain_id, map);
	}
	if (!recycling)
		return;
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *s = &map->streams[i];
		if (!s->used)
			continue;
		if (s->retired)
			s->used = false;
		else if (!s->has_first && !has_registration(map, s))
			map->dirty = true;  // recheck after deferred Applicant transitions
	}
}

// ---- the participants ----------------------------------------------------------

struct msrp_map *msrp_map_create(const struct msrp_map_config *config)
{
	if (!config || config->n_ports < 2 || config->n_ports > MSRP_MAP_MAX_PORTS || config->domain.priority > 7)
		return NULL;
	struct msrp_map *map = calloc(1, sizeof *map);
	if (!map)
		return NULL;
	map->config = *config;
	map->ctx.on_talker_advertise = on_talker_advertise;
	map->ctx.on_talker_failed = on_talker_failed;
	map->ctx.on_listener = on_listener;
	map->ctx.on_domain = on_domain;
	map->ctx.on_leave = on_leave;
	map->app = msrp_app_create_external_map(config->n_ports, &map->ctx);
	if (!map->app) {
		free(map);
		return NULL;
	}
	map->now = 1;
	mrp_set_observer(map->app, observe_withdrawal, map);
	mrp_set_rx_filter(map->app, interested, map);
	for (uint8_t p = 0; p < config->n_ports; p++) {
		map->as_capable[p] = true;
		// The timers of IEEE 802.1Q-2018 Table 10-7; each port is one
		// full-duplex link. Then the Domain: no MAP function, the bridge's
		// own SR class on every port (35.2.4).
		uint32_t seed = 1u + p + ((uint32_t)config->bridge_id[6] << 16 | (uint32_t)config->bridge_id[7] << 8);
		if (mrp_port_configure(map->app, p, MRP_JOIN_TIME_CS, MRP_LEAVE_TIME_CS, MRP_LEAVEALL_TIME_CS, seed, true) < 0 ||
		    mrp_mad_join(map->app, p, MSRP_ATTR_TYPE_DOMAIN, &config->domain, true) < 0) {
			msrp_map_destroy(map);
			return NULL;
		}
	}
	return map;
}

void msrp_map_destroy(struct msrp_map *map)
{
	if (!map)
		return;
	msrp_app_destroy(map->app);
	free(map);
}

struct mrp_app *msrp_map_app(struct msrp_map *map)
{
	return map->app;
}

int msrp_map_rx(struct msrp_map *map, uint8_t port, const uint8_t *pdu, size_t len)
{
	int r = mrp_rx(map->app, port, pdu, len);
	propagate(map);
	return r;
}

void msrp_map_tick(struct msrp_map *map)
{
	map->now++;
	for (unsigned i = 0; i < STREAM_RECORDS; i++) {
		struct stream *s = &map->streams[i];
		if (s->used && s->reuse_after && map->now >= s->reuse_after) {
			s->reuse_after = 0;
			s->has_first = false;
			map->dirty = true;
		}
	}
	mrp_tick(map->app, 0);  // lwSRP's timers are one list: one call is every port's centisecond
	propagate(map);
	reclaim(map);
}

int msrp_map_transmit(struct msrp_map *map, uint8_t port, uint8_t *pdu, size_t capacity, mrp_send_fn send, void *ctx)
{
	int r = mrp_transmit(map->app, port, pdu, capacity, send, ctx);
	propagate(map);
	return r;
}

void msrp_map_set_as_capable(struct msrp_map *map, uint8_t port, bool as_capable)
{
	if (port >= map->config.n_ports || map->as_capable[port] == as_capable)
		return;
	map->as_capable[port] = as_capable;
	map->dirty = true;
	propagate(map);
}

enum msrp_map_entry msrp_map_entry(const struct msrp_map *map, uint8_t port, const struct msrp_stream_id *stream)
{
	if (port >= map->config.n_ports)
		return MSRP_MAP_NO_ENTRY;
	for (unsigned i = 0; i < STREAM_RECORDS; i++)
		if (map->streams[i].used && memcmp(&map->streams[i].id, stream, sizeof *stream) == 0)
			return map->streams[i].entry[port];
	return MSRP_MAP_NO_ENTRY;
}

unsigned msrp_map_refused(const struct msrp_map *map)
{
	return map->refused;
}
