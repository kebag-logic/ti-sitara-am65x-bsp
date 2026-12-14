// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// msrp_map.c - see msrp_map.h.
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

// A neighbour declares one Domain for each SR class it supports.
#define DOMAINS_PER_PORT 4u

struct talker {
	enum msrp_map_talker type;
	struct msrp_talker_failed attr;  // failure_info counts for a Talker Failed only
};

struct stream {
	bool used;
	struct msrp_stream_id id;
	// registered on each port, as lwSRP indicated
	struct talker talker[MSRP_MAP_MAX_PORTS];
	enum msrp_listener_decl listener[MSRP_MAP_MAX_PORTS];
	// declared on each port by this bridge
	struct talker talker_out[MSRP_MAP_MAX_PORTS];
	enum msrp_listener_decl listener_out[MSRP_MAP_MAX_PORTS];
	enum msrp_map_entry entry[MSRP_MAP_MAX_PORTS];
	// A registration came with the new parameter TRUE and is propagated with
	// it (35.2.4 c)).
	bool is_new;
};

struct msrp_map {
	struct msrp_ctx ctx;  // first: lwSRP hands it back in every indication
	struct msrp_map_config config;
	struct mrp_app *app;
	bool as_capable[MSRP_MAP_MAX_PORTS];
	struct msrp_domain domains[MSRP_MAP_MAX_PORTS][DOMAINS_PER_PORT];
	uint8_t n_domains[MSRP_MAP_MAX_PORTS];
	struct stream streams[MSRP_MAP_MAX_STREAMS];
	unsigned refused;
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
	for (unsigned i = 0; i < MSRP_MAP_MAX_STREAMS; i++) {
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
	spare->id = *id;
	return spare;
}

static void talker_registered(struct msrp_map *map, uint8_t port, enum msrp_map_talker type,
	const void *attr, size_t attr_len, bool is_new)
{
	struct stream *s = stream_of(map, attr, true);  // a Talker's value starts with its StreamID
	if (!s)
		return;
	memset(&s->talker[port], 0, sizeof s->talker[port]);
	s->talker[port].type = type;
	memcpy(&s->talker[port].attr, attr, attr_len);
	s->is_new |= is_new;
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
	s->is_new |= is_new;
	map->dirty = true;
}

static void on_domain(struct msrp_ctx *ctx, uint8_t port, const struct msrp_domain *domain, bool is_new)
{
	struct msrp_map *map = (struct msrp_map *)ctx;
	(void)is_new;
	for (unsigned i = 0; i < map->n_domains[port]; i++)
		if (memcmp(&map->domains[port][i], domain, sizeof *domain) == 0)
			return;
	if (map->n_domains[port] == DOMAINS_PER_PORT)
		return;
	map->domains[port][map->n_domains[port]++] = *domain;
	map->dirty = true;
}

static void on_leave(struct msrp_ctx *ctx, uint8_t port, uint8_t attr_type, const void *attr)
{
	struct msrp_map *map = (struct msrp_map *)ctx;
	if (attr_type == MSRP_ATTR_TYPE_DOMAIN) {
		for (unsigned i = 0; i < map->n_domains[port]; i++) {
			if (memcmp(&map->domains[port][i], attr, sizeof map->domains[port][i]) != 0)
				continue;
			map->domains[port][i] = map->domains[port][--map->n_domains[port]];
			map->dirty = true;
			return;
		}
		return;
	}
	struct stream *s = stream_of(map, attr, false);  // every other value starts with its StreamID
	if (!s)
		return;
	// Advertise and Failed are two attributes of one stream: a Leave of the
	// one that was replaced comes after the other was registered.
	if ((attr_type == MSRP_ATTR_TYPE_TALKER_ADV && s->talker[port].type == MSRP_MAP_TALKER_ADVERTISE) ||
	    (attr_type == MSRP_ATTR_TYPE_TALKER_FAILED && s->talker[port].type == MSRP_MAP_TALKER_FAILED))
		s->talker[port].type = MSRP_MAP_TALKER_NONE;
	else if (attr_type == MSRP_ATTR_TYPE_LISTENER)
		s->listener[port] = MSRP_LISTENER_DECL_IGNORE;
	map->dirty = true;
}

// ---- propagation ---------------------------------------------------------------

bool msrp_map_boundary(const struct msrp_map *map, uint8_t port)
{
	if (port >= map->config.n_ports || !map->as_capable[port])
		return true;  // IEEE 802.1BA-2011 6.4 a)
	bool registered = false;
	for (unsigned i = 0; i < map->n_domains[port]; i++) {
		const struct msrp_domain *d = &map->domains[port][i];
		if (d->class_id != map->config.domain.class_id)
			continue;
		if (d->priority != map->config.domain.priority)
			return true;  // 35.2.1.4 h) 2)
		registered = true;
	}
	return !registered;  // 35.2.1.4 h) 1)
}

// The port a stream's Talker is registered on, or -1. A loop-free network
// registers it on one port; a second registration is not handled (Table 35-6
// code 4) and the lowest port wins.
static int talker_port(const struct msrp_map *map, const struct stream *s)
{
	for (uint8_t p = 0; p < map->config.n_ports; p++)
		if (s->talker[p].type != MSRP_MAP_TALKER_NONE)
			return p;
	return -1;
}

// What the bridge declares on a port for the Talker registered on port from.
static struct talker talker_for(const struct msrp_map *map, const struct stream *s, int from, uint8_t port)
{
	struct talker out = { .type = MSRP_MAP_TALKER_NONE };
	if (from < 0 || port == from)
		return out;
	// 35.2.4: a port forwards declarations for the SR classes it supports only.
	if (s->talker[from].attr.talker.priority_and_rank >> 5 != map->config.domain.priority)
		return out;
	out = s->talker[from];
	uint32_t *latency = &out.attr.talker.accumulated_latency, hop = map->config.latency_ns[port];
	*latency = *latency > UINT32_MAX - hop ? UINT32_MAX : *latency + hop;
	if (out.type == MSRP_MAP_TALKER_ADVERTISE && msrp_map_boundary(map, port)) {
		out.type = MSRP_MAP_TALKER_FAILED;
		memcpy(out.attr.failure_info, map->config.bridge_id, 8);
		out.attr.failure_info[8] = MSRP_FAILURE_EGRESS_NOT_AVB_CAPABLE;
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
	return memcmp(x->dest_mac, y->dest_mac, 6) == 0 && x->vlan_id == y->vlan_id &&
	       x->max_frame_size == y->max_frame_size && x->max_interval_frames == y->max_interval_frames &&
	       x->priority_and_rank == y->priority_and_rank && x->accumulated_latency == y->accumulated_latency;
}

static uint8_t talker_attr_type(enum msrp_map_talker type)
{
	return type == MSRP_MAP_TALKER_ADVERTISE ? MSRP_ATTR_TYPE_TALKER_ADV : MSRP_ATTR_TYPE_TALKER_FAILED;
}

// Make a port's Talker declaration the wanted one. lwSRP refuses a request
// while the port holds an MRPDU its send function did not take: -1, to retry.
static int declare_talker(struct msrp_map *map, struct stream *s, uint8_t port, const struct talker *want)
{
	struct talker *out = &s->talker_out[port];
	bool changed = out->type != MSRP_MAP_TALKER_NONE;
	if (changed && out->type != want->type) {
		if (mrp_mad_leave(map->app, port, talker_attr_type(out->type), &out->attr) < 0)
			return -1;
		out->type = MSRP_MAP_TALKER_NONE;
	}
	if (want->type == MSRP_MAP_TALKER_NONE)
		return 0;
	if (mrp_mad_join(map->app, port, talker_attr_type(want->type), &want->attr, s->is_new || changed) < 0)
		return -1;
	*out = *want;
	return 0;
}

static int declare_listener(struct msrp_map *map, struct stream *s, uint8_t port, enum msrp_listener_decl want)
{
	int r = want == MSRP_LISTENER_DECL_IGNORE ? msrp_withdraw_listener(map->app, port, &s->id)
	                                          : msrp_declare_listener(map->app, port, &s->id, want);
	if (r < 0)
		return -1;
	s->listener_out[port] = want;
	return 0;
}

static bool stream_idle(const struct msrp_map *map, const struct stream *s)
{
	for (uint8_t p = 0; p < map->config.n_ports; p++)
		if (s->talker[p].type != MSRP_MAP_TALKER_NONE || s->listener[p] != MSRP_LISTENER_DECL_IGNORE ||
		    s->talker_out[p].type != MSRP_MAP_TALKER_NONE || s->listener_out[p] != MSRP_LISTENER_DECL_IGNORE)
			return false;
	return true;
}

static bool propagate_stream(struct msrp_map *map, struct stream *s)
{
	int from = talker_port(map, s);
	const struct msrp_talker_adv *talker = from < 0 ? NULL : &s->talker[from].attr.talker;
	enum msrp_listener_decl merged = MSRP_LISTENER_DECL_IGNORE;
	bool done = true;

	for (uint8_t p = 0; p < map->config.n_ports; p++) {
		struct talker want = talker_for(map, s, from, p);
		if (!talker_equal(&want, &s->talker_out[p]) && declare_talker(map, s, p, &want) < 0)
			done = false;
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
		if (want != s->listener_out[p] && declare_listener(map, s, p, want) < 0)
			done = false;
	}
	return done;
}

static void propagate(struct msrp_map *map)
{
	if (!map->dirty)
		return;
	map->dirty = false;
	for (unsigned i = 0; i < MSRP_MAP_MAX_STREAMS; i++) {
		struct stream *s = &map->streams[i];
		if (!s->used)
			continue;
		if (!propagate_stream(map, s)) {
			map->dirty = true;
			continue;
		}
		s->is_new = false;
		if (stream_idle(map, s))
			s->used = false;
	}
}

// ---- the participants ----------------------------------------------------------

// lwSRP's MSRP application without its own propagation. msrp_app_create()
// cannot leave it out, and the application's functions are reachable only
// through an application: one is made for its table, and dropped.
static struct mrp_app *app_without_map(struct msrp_ctx *ctx, uint8_t n_ports)
{
	struct mrp_app *model = msrp_app_create(1, ctx);
	if (!model)
		return NULL;
	struct mrp_app_ops ops = *model->ops;
	msrp_app_destroy(model);
	ops.map_join = NULL;
	ops.map_leave = NULL;
	// A bridge keeps the Registrar of IEEE 802.1Q-2018 Table 10-4. Milan
	// v1.2 4.2.7.2.2 changes it for an end station.
	ops.milan_rapid_leave = false;
	ops.ctx = ctx;
	return mrp_app_create(&ops, n_ports);
}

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
	map->app = app_without_map(&map->ctx, config->n_ports);
	if (!map->app) {
		free(map);
		return NULL;
	}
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
	mrp_tick(map->app, 0);  // lwSRP's timers are one list: one call is every port's centisecond
	propagate(map);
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
	for (unsigned i = 0; i < MSRP_MAP_MAX_STREAMS; i++)
		if (map->streams[i].used && memcmp(&map->streams[i].id, stream, sizeof *stream) == 0)
			return map->streams[i].entry[port];
	return MSRP_MAP_NO_ENTRY;
}

unsigned msrp_map_refused(const struct msrp_map *map)
{
	return map->refused;
}
