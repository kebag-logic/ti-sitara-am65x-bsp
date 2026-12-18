// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_msrp_map.c - the bridge's MSRP attribute propagation (bridge/msrp_map.h)
// between three neighbours, in one process and in modelled time.
//
// The bridge has an internal port (the end station) and two external ports.
// Each port's neighbour is an lwSRP MSRP participant; MRPDUs pass between a
// port and its neighbour once per centisecond. A check reads what a neighbour
// has registered: the bridge's declarations on that port, as they arrived.
//
//   - the three tables as functions: IEEE 802.1Q-2018 Tables 35-11, 35-12, 35-14;
//   - Domain: the bridge's own on every port, a neighbour's never propagated
//     (35.2.4), and the SRP domain boundary it sets (35.2.1.4 h));
//   - Talker: declared on every other port with that port's latency added
//     (35.2.4.3, 35.2.2.8.6); Talker Failed with code 8 and the Bridge
//     Identifier at the boundary (IEEE 802.1BA-2011 6.4, 35.2.2.8.7); a
//     registered Talker Failed kept (Table 35-10); another priority not
//     declared (35.2.4);
//   - Listener: merged (Table 35-14), adjusted by the Talker (Table 35-11),
//     declared on the Talker's port only, also when it came first (35.2.4.4);
//   - the entry of each port (Table 35-12), and the streams table's limit.
//
// Built and run by make check-bridge.

#include "msrp_map.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "shish_lan/mrp.h"
#include "shish_lan/mrp_pdu.h"

enum { INTERNAL, EXT1, EXT2, PORTS };
static const char *const PORT_NAME[PORTS] = { "internal", "external 1", "external 2" };
// portTcMaxLatency of each port: any three different values
static const uint32_t LATENCY[PORTS] = { 30000, 100000, 250000 };
static const uint8_t BRIDGE_ID[8] = { 0x80, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x10 };
static const struct msrp_domain CLASS_A = { .class_id = 6, .priority = 3, .vid = 2 };
static const struct msrp_domain CLASS_B = { .class_id = 5, .priority = 2, .vid = 2 };

#define READY MSRP_LISTENER_DECL_READY
#define READY_FAILED MSRP_LISTENER_DECL_READY_FAILED
#define ASKING_FAILED MSRP_LISTENER_DECL_ASKING_FAILED
#define NO_LISTENER MSRP_LISTENER_DECL_IGNORE
#define ADVERTISE MSRP_MAP_TALKER_ADVERTISE
#define FAILED MSRP_MAP_TALKER_FAILED
#define NO_TALKER MSRP_MAP_TALKER_NONE

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok)
		failures++;
}

// ---- a neighbour: one MSRP participant, and what it has registered --------------

#define SEEN_STREAMS 80u

struct seen {
	unsigned talker_new, listener_new;
	bool used;
	struct msrp_stream_id id;
	enum msrp_map_talker talker;
	struct msrp_talker_failed attr;
	enum msrp_listener_decl listener;
};

struct neighbour {
	struct msrp_ctx ctx;  // first: lwSRP hands it back in every indication
	struct mrp_app *app;
	struct seen streams[SEEN_STREAMS];
	struct msrp_domain domains[4];
	unsigned n_domains;
	uint8_t pdu[1500];
};

static struct neighbour nb[PORTS];
static struct msrp_map *map;
static uint8_t bridge_pdu[PORTS][1500];
static uint8_t wire[1500];
static size_t wire_len;
static enum msrp_map_entry hook_entry[PORTS];
static unsigned hook_without_talker;

static struct seen *seen_of(struct neighbour *n, const struct msrp_stream_id *id)
{
	struct seen *spare = NULL;
	for (unsigned i = 0; i < SEEN_STREAMS; i++) {
		if (n->streams[i].used && memcmp(&n->streams[i].id, id, sizeof *id) == 0)
			return &n->streams[i];
		if (!n->streams[i].used && !spare)
			spare = &n->streams[i];
	}
	assert(spare);
	spare->used = true;
	spare->id = *id;
	return spare;
}

static void nb_talker_advertise(struct msrp_ctx *ctx, uint8_t port, const struct msrp_talker_adv *attr, bool is_new)
{
	struct seen *s = seen_of((struct neighbour *)ctx, &attr->stream_id);
	(void)port;
	s->talker_new += is_new;
	s->talker = ADVERTISE;
	s->attr.talker = *attr;
}

static void nb_talker_failed(struct msrp_ctx *ctx, uint8_t port, const struct msrp_talker_failed *attr, bool is_new)
{
	struct seen *s = seen_of((struct neighbour *)ctx, &attr->talker.stream_id);
	(void)port, (void)is_new;
	s->talker = FAILED;
	s->attr = *attr;
}

static void nb_listener(struct msrp_ctx *ctx, uint8_t port, const struct msrp_stream_id *id,
	enum msrp_listener_decl decl, bool is_new)
{
	(void)port;
	struct seen *s = seen_of((struct neighbour *)ctx, id);
	s->listener_new += is_new;
	s->listener = decl;
}

static void nb_domain(struct msrp_ctx *ctx, uint8_t port, const struct msrp_domain *domain, bool is_new)
{
	struct neighbour *n = (struct neighbour *)ctx;
	(void)port, (void)is_new;
	for (unsigned i = 0; i < n->n_domains; i++)
		if (memcmp(&n->domains[i], domain, sizeof *domain) == 0)
			return;  // a New is sent twice, and indicated twice
	if (n->n_domains < 4)
		n->domains[n->n_domains++] = *domain;
}

static void nb_leave(struct msrp_ctx *ctx, uint8_t port, uint8_t attr_type, const void *attr)
{
	struct neighbour *n = (struct neighbour *)ctx;
	(void)port;
	if (attr_type == MSRP_ATTR_TYPE_DOMAIN) {
		for (unsigned i = 0; i < n->n_domains; i++)
			if (memcmp(&n->domains[i], attr, sizeof n->domains[i]) == 0)
				n->domains[i] = n->domains[--n->n_domains];
		return;
	}
	struct seen *s = seen_of(n, attr);  // every other value starts with its StreamID
	if ((attr_type == MSRP_ATTR_TYPE_TALKER_ADV && s->talker == ADVERTISE) ||
	    (attr_type == MSRP_ATTR_TYPE_TALKER_FAILED && s->talker == FAILED))
		s->talker = NO_TALKER;
	else if (attr_type == MSRP_ATTR_TYPE_LISTENER)
		s->listener = NO_LISTENER;
}

static int to_wire(void *ctx, uint8_t port, const uint8_t *pdu, size_t len)
{
	(void)ctx, (void)port;
	memcpy(wire, pdu, len);
	wire_len = len;
	return 0;
}

static int refuse_port = -1;
static unsigned refusals;

static int bridge_send(void *ctx, uint8_t port, const uint8_t *pdu, size_t len)
{
	if (port == refuse_port) {
		refusals++;
		return -1;
	}
	return to_wire(ctx, port, pdu, len);
}

// Modelled time: every centisecond each port and its neighbour may send one MRPDU.
static void run(unsigned centiseconds)
{
	for (unsigned t = 0; t < centiseconds; t++) {
		msrp_map_tick(map);  // the neighbours' centisecond too: lwSRP has one timer list
		for (uint8_t p = 0; p < PORTS; p++) {
			if (msrp_map_transmit(map, p, bridge_pdu[p], sizeof bridge_pdu[p], bridge_send, NULL) == 1)
				(void)mrp_rx(nb[p].app, 0, wire, wire_len);
			if (mrp_transmit(nb[p].app, 0, nb[p].pdu, sizeof nb[p].pdu, to_wire, NULL) == 1)
				(void)msrp_map_rx(map, p, wire, wire_len);
		}
	}
}

static void on_entry(void *ctx, uint8_t port, const struct msrp_stream_id *stream,
	const struct msrp_talker_adv *talker, enum msrp_map_entry entry)
{
	(void)ctx;
	if (stream->bytes[7] != 1)
		return;  // the checks follow stream 1
	hook_entry[port] = entry;
	if (!talker && entry == MSRP_MAP_FORWARDING)
		hook_without_talker++;
}

// ---- what the checks read ------------------------------------------------------

static struct msrp_talker_adv stream(uint8_t n, uint8_t priority, uint32_t latency)
{
	struct msrp_talker_adv t = {
		.stream_id = { { 0x02, 0x00, 0x00, 0x00, 0x00, 0xaa, 0x00, n } },
		.dest_mac = { 0x91, 0xe0, 0xf0, 0x00, 0xfe, n },
		.vlan_id = 2,
		.max_frame_size = 217,
		.max_interval_frames = 1,
		.priority_and_rank = (uint8_t)(priority << 5 | 0x10),
		.accumulated_latency = latency,
	};
	return t;
}

static const struct seen *at(int port, const struct msrp_talker_adv *t)
{
	return seen_of(&nb[port], &t->stream_id);
}

// The Talker a neighbour registered is t with the port's latency added.
static bool talker_is(int port, const struct msrp_talker_adv *t, enum msrp_map_talker type)
{
	const struct seen *s = at(port, t);
	const struct msrp_talker_adv *got = &s->attr.talker;
	return s->talker == type && memcmp(got->dest_mac, t->dest_mac, 6) == 0 && got->vlan_id == t->vlan_id &&
	       got->max_frame_size == t->max_frame_size && got->max_interval_frames == t->max_interval_frames &&
	       got->priority_and_rank == t->priority_and_rank &&
	       got->accumulated_latency == t->accumulated_latency + LATENCY[port];
}

static bool failure_is(int port, const struct msrp_talker_adv *t, const uint8_t id[8], uint8_t code)
{
	const struct seen *s = at(port, t);
	return memcmp(s->attr.failure_info, id, 8) == 0 && s->attr.failure_info[8] == code;
}

static const char *talker_name(enum msrp_map_talker t)
{
	return t == ADVERTISE ? "Advertise" : t == FAILED ? "Failed" : "none";
}

static const char *listener_name(enum msrp_listener_decl l)
{
	return l == READY ? "Ready" : l == READY_FAILED ? "Ready Failed" : l == ASKING_FAILED ? "Asking Failed" : "none";
}

static const char *entry_name(enum msrp_map_entry e)
{
	return e == MSRP_MAP_FORWARDING ? "forwarding" : e == MSRP_MAP_FILTERING ? "filtering" : "no entry";
}

// One line of what the three neighbours registered for a stream, and its entries.
static const char *view(const struct msrp_talker_adv *t)
{
	static char d[400];
	int n = 0;
	for (int p = 0; p < PORTS; p++) {
		const struct seen *s = at(p, t);
		n += snprintf(d + n, sizeof d - (size_t)n, "%s%s: Talker %s +%u ns code %u, Listener %s, %s", p ? "; " : "",
			PORT_NAME[p], talker_name(s->talker),
			s->talker == NO_TALKER ? 0 : s->attr.talker.accumulated_latency - t->accumulated_latency,
			s->talker == FAILED ? s->attr.failure_info[8] : 0, listener_name(s->listener),
			entry_name(msrp_map_entry(map, (uint8_t)p, &t->stream_id)));
	}
	return d;
}

static bool entries_are(const struct msrp_talker_adv *t, enum msrp_map_entry internal, enum msrp_map_entry ext1,
	enum msrp_map_entry ext2)
{
	return msrp_map_entry(map, INTERNAL, &t->stream_id) == internal &&
	       msrp_map_entry(map, EXT1, &t->stream_id) == ext1 && msrp_map_entry(map, EXT2, &t->stream_id) == ext2;
}

// A bridge port's own state for an attribute, read from lwSRP.
struct state {
	uint8_t type;
	const struct msrp_stream_id *id;
	bool found;
	uint8_t failure;
	enum mrp_appl_state appl;
	enum mrp_reg_state reg;
};

static void visit(void *ctx, const struct mrp_attr_status *st)
{
	struct state *want = ctx;
	if (st->attr_type == want->type && memcmp(st->attr_val, want->id, sizeof *want->id) == 0) {
		want->found = true;
		want->appl = st->appl;
		want->reg = st->reg;
		if (st->attr_type == MSRP_ATTR_TYPE_TALKER_FAILED)
			want->failure = ((const struct msrp_talker_failed *)st->attr_val)->failure_info[8];
	}
}

static struct state state_of(uint8_t port, uint8_t type, const struct msrp_stream_id *id)
{
	struct state s = { .type = type, .id = id };
	(void)mrp_attr_visit(msrp_map_app(map), port, visit, &s);
	return s;
}

static bool declaring(const struct state *s)
{
	return s->found && (s->appl == MRP_APPL_STATE_QA || s->appl == MRP_APPL_STATE_AA || s->appl == MRP_APPL_STATE_QP ||
	                    s->appl == MRP_APPL_STATE_AP);
}

// Read the bridge Applicant directly for a decision made between wire PDUs.
static bool declares_code(int port, const struct msrp_talker_adv *t, uint8_t code)
{
	uint8_t type = code ? MSRP_ATTR_TYPE_TALKER_FAILED : MSRP_ATTR_TYPE_TALKER_ADV;
	struct state s = state_of(port, type, &t->stream_id);
	return s.found && s.failure == code && (declaring(&s) || s.appl == MRP_APPL_STATE_VP ||
	       s.appl == MRP_APPL_STATE_VN || s.appl == MRP_APPL_STATE_AN);
}

// ---- the tables ----------------------------------------------------------------

static void tables(void)
{
	static const enum msrp_listener_decl listeners[4] = { NO_LISTENER, READY, READY_FAILED, ASKING_FAILED };
	static const enum msrp_map_talker talkers[3] = { NO_TALKER, ADVERTISE, FAILED };
	// rows: Listener none, Ready, Ready Failed, Asking Failed; columns: Talker none, Advertise, Failed
	static const enum msrp_listener_decl table_35_11[4][3] = {
		{ NO_LISTENER, NO_LISTENER, NO_LISTENER },
		{ NO_LISTENER, READY, ASKING_FAILED },
		{ NO_LISTENER, READY_FAILED, ASKING_FAILED },
		{ NO_LISTENER, ASKING_FAILED, ASKING_FAILED },
	};
	static const enum msrp_map_entry table_35_12[4][3] = {
		{ MSRP_MAP_NO_ENTRY, MSRP_MAP_FILTERING, MSRP_MAP_FILTERING },
		{ MSRP_MAP_FILTERING, MSRP_MAP_FORWARDING, MSRP_MAP_FILTERING },
		{ MSRP_MAP_FILTERING, MSRP_MAP_FORWARDING, MSRP_MAP_FILTERING },
		{ MSRP_MAP_FILTERING, MSRP_MAP_FILTERING, MSRP_MAP_FILTERING },
	};
	// first, second, resultant: every row of the table
	static const enum msrp_listener_decl table_35_14[][3] = {
		{ READY, NO_LISTENER, READY }, { READY, READY, READY },
		{ READY, READY_FAILED, READY_FAILED }, { READY, ASKING_FAILED, READY_FAILED },
		{ READY_FAILED, NO_LISTENER, READY_FAILED }, { READY_FAILED, READY, READY_FAILED },
		{ READY_FAILED, READY_FAILED, READY_FAILED }, { READY_FAILED, ASKING_FAILED, READY_FAILED },
		{ ASKING_FAILED, READY, READY_FAILED }, { ASKING_FAILED, READY_FAILED, READY_FAILED },
		{ ASKING_FAILED, NO_LISTENER, ASKING_FAILED }, { ASKING_FAILED, ASKING_FAILED, ASKING_FAILED },
	};
	unsigned wrong_11 = 0, wrong_12 = 0, wrong_14 = 0;
	char d[80];

	for (unsigned l = 0; l < 4; l++) {
		for (unsigned t = 0; t < 3; t++) {
			wrong_11 += msrp_map_incoming(listeners[l], talkers[t]) != table_35_11[l][t];
			wrong_12 += msrp_map_entry_of(listeners[l], talkers[t]) != table_35_12[l][t];
		}
	}
	for (unsigned i = 0; i < sizeof table_35_14 / sizeof table_35_14[0]; i++) {
		const enum msrp_listener_decl *row = table_35_14[i];
		wrong_14 += msrp_map_merge(row[0], row[1]) != row[2];
		wrong_14 += msrp_map_merge(row[1], row[0]) != row[2];  // the sum of two ports has no order
	}
	snprintf(d, sizeof d, "%u of 12 cells differ", wrong_11);
	check("Table 35-11, a Listener by its port's Talker", wrong_11 == 0, d);
	snprintf(d, sizeof d, "%u of 12 cells differ", wrong_12);
	check("Table 35-12, a port's entry", wrong_12 == 0, d);
	snprintf(d, sizeof d, "%u of 24 sums differ", wrong_14);
	check("Table 35-14, two Listeners merged, in either order", wrong_14 == 0, d);
}

// ---- the bridge between three neighbours ---------------------------------------

static void domain(int port, const struct msrp_domain *d, bool declare)
{
	if (declare)
		assert(mrp_mad_join(nb[port].app, 0, MSRP_ATTR_TYPE_DOMAIN, d, true) == 0);
	else
		assert(mrp_mad_leave(nb[port].app, 0, MSRP_ATTR_TYPE_DOMAIN, d) == 0);
}

static bool only_class_a(int port)
{
	return nb[port].n_domains == 1 && memcmp(&nb[port].domains[0], &CLASS_A, sizeof CLASS_A) == 0;
}

static void open_fixture(void)
{
	struct msrp_map_config config = { .n_ports = PORTS, .domain = CLASS_A, .on_entry = on_entry };
	memset(nb, 0, sizeof nb);


	memcpy(config.bridge_id, BRIDGE_ID, 8);
	memcpy(config.latency_ns, LATENCY, sizeof LATENCY);
	map = msrp_map_create(&config);
	for (int p = 0; p < PORTS; p++) {
		nb[p].ctx.on_talker_advertise = nb_talker_advertise;
		nb[p].ctx.on_talker_failed = nb_talker_failed;
		nb[p].ctx.on_listener = nb_listener;
		nb[p].ctx.on_domain = nb_domain;
		nb[p].ctx.on_leave = nb_leave;
		nb[p].app = msrp_app_create(1, &nb[p].ctx);
	}
	assert(map && nb[INTERNAL].app && nb[EXT1].app && nb[EXT2].app);
}

static void close_fixture(void)
{
	for (int p = 0; p < PORTS; p++)
		msrp_app_destroy(nb[p].app);
	msrp_map_destroy(map);
}

// Inject one event without starting a periodic declaration on a neighbour.
// lwSRP supplies the host-to-wire conversion and vector encoding.
static void indicate(uint8_t port, uint8_t type, const void *value, enum mrp_attr_event event)
{
	uint8_t pdu[80] = { 0, type }, first[40];
	int len = msrp_map_app(map)->ops->encode_attr(type, value, first, sizeof first);
	assert(len > 0);
	pdu[2] = (uint8_t)len;
	int vector = mrpdu_encode_vector(pdu + 5, sizeof pdu - 5, 0, event, first, (uint8_t)len);
	assert(vector > 0);
	if (type == MSRP_ATTR_TYPE_LISTENER)
		pdu[5 + vector++] = ((const uint8_t *)value)[8] << 6;
	pdu[4] = (uint8_t)(vector + 2);  // vector and AttributeList EndMark
	assert(msrp_map_rx(map, port, pdu, (size_t)vector + 9) == 0);
}

static void core_fixture(void)
{
	open_fixture();
	for (uint8_t p = 0; p < PORTS; p++)
		domain(p, &CLASS_A, true);
	run(100);
}

static void registration_identity(void)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10), changed = t;
	assert(msrp_declare_listener(nb[EXT2].app, 0, &t.stream_id, READY) == 0);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(80);
	changed.max_frame_size++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_NEW);
	run(80);
	check("changed TSpec fails an active reservation", failure_is(EXT2, &changed, BRIDGE_ID, 16) &&
	      at(EXT2, &t)->talker == FAILED && hook_entry[EXT2] == MSRP_MAP_FILTERING, view(&t));
	changed = t;
	changed.dest_mac[5]++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_NEW);
	run(80);
	check("changed destination fails", failure_is(EXT2, &changed, BRIDGE_ID, 16) &&
	      at(EXT2, &t)->talker == FAILED, view(&t));

	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_LV);
	run(MRP_LEAVE_TIME_CS + 20);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_NEW);
	run(60);
	check("premature reuse fails after teardown", at(EXT2, &t)->talker == FAILED &&
	      failure_is(EXT2, &t, BRIDGE_ID, 16), view(&t));
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_LV);
	run(MRP_LEAVE_TIME_CS + 2 * MRP_LEAVEALL_TIME_CS + 1);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_NEW);
	run(80);
	check("changed FirstValue allowed after two LeaveAllTimes", talker_is(EXT2, &changed, ADVERTISE), view(&t));

	indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_NEW);
	run(80);
	check("overlapping paths for one ID fail closed", at(EXT2, &t)->talker == FAILED &&
	      failure_is(EXT2, &t, BRIDGE_ID, 4), view(&t));
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_LV);
	run(100);
	check("withdrawal of old path transfers ownership", talker_is(EXT2, &changed, ADVERTISE) &&
	      at(INTERNAL, &t)->listener == READY, view(&t));

	struct msrp_talker_adv collision = changed;
	collision.stream_id.bytes[7]++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &collision, MRP_ATTR_EVENT_NEW);
	run(80);
	check("later DA/VID claimant fails without disturbing the incumbent", talker_is(EXT2, &changed, ADVERTISE) &&
	      at(EXT2, &collision)->talker == FAILED && failure_is(EXT2, &collision, BRIDGE_ID, 5), view(&collision));
	indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &changed, MRP_ATTR_EVENT_LV);
	run(100);
	check("waiting DA/VID claimant takes over after withdrawal", talker_is(EXT2, &collision, ADVERTISE),
	      view(&collision));
	close_fixture();
}

// Each trial starts from the same wire Leave. The peer observes the result
// after transmission, while the registration itself arrives at the exact tick.
static void reuse_deadline(unsigned gap, bool refresh)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(80);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_LV);
	if (refresh) {
		run(MRP_LEAVE_TIME_CS - 1);
		indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
		// Keep the original value registered across LeaveAll.
		for (unsigned elapsed = MRP_LEAVE_TIME_CS - 1; elapsed < gap; elapsed++) {
			run(1);
			if (elapsed % 40 == 0)
				indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
		}
	} else {
		run(gap);
	}
	t.max_frame_size++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	if (!refresh && gap < 2 * MRP_LEAVEALL_TIME_CS) {
		check("one tick too early for reuse", declares_code(EXT2, &t, 16), view(&t));
	} else {
		run(80);
		if (refresh)
			check("refresh cancels withdrawal", talker_is(EXT2, &t, FAILED) &&
			      failure_is(EXT2, &t, BRIDGE_ID, 16), view(&t));
		else
			check("reuse at and after the withdrawal deadline", talker_is(EXT2, &t, ADVERTISE), view(&t));
	}
	close_fixture();
}

static void active_refresh(void)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	assert(msrp_declare_listener(nb[EXT2].app, 0, &t.stream_id, READY) == 0);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	run(80);
	t.accumulated_latency = 5;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	run(80);
	check("lower latency propagates while forwarding", talker_is(EXT2, &t, ADVERTISE) &&
	      at(EXT1, &t)->listener == READY && hook_entry[EXT2] == MSRP_MAP_FORWARDING, view(&t));
	struct msrp_talker_adv reserved = t;
	reserved.priority_and_rank |= 15;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &reserved, MRP_ATTR_EVENT_JOININ);
	run(80);
	check("reserved priority bits are ignored and cleared", talker_is(EXT2, &t, ADVERTISE) &&
	      hook_entry[EXT2] == MSRP_MAP_FORWARDING, view(&t));
	struct msrp_talker_adv other = t;
	other.stream_id.bytes[7]++;
	other.priority_and_rank = 2 << 5;
	indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &other, MRP_ATTR_EVENT_NEW);
	run(80);
	check("unsupported priority cannot claim the incumbent DA/VID", talker_is(EXT2, &t, ADVERTISE), view(&t));
	close_fixture();
}

static void mixed_capacity(void)
{
	core_fixture();
	for (unsigned i = 1; i <= MSRP_MAP_MAX_STREAMS; i++) {
		struct msrp_talker_adv t = stream(i, 2, 0);
		indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	}
	for (unsigned i = 1; i <= MSRP_MAP_MAX_STREAMS; i++) {
		struct msrp_talker_adv t = stream(MSRP_MAP_MAX_STREAMS + i, 3, 0);
		indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	}
	run(100);
	struct msrp_talker_adv last = stream(2 * MSRP_MAP_MAX_STREAMS, 3, 0);
	check("supported Talkers can use their full admission budget", talker_is(EXT2, &last, ADVERTISE), view(&last));
	last = stream(2 * MSRP_MAP_MAX_STREAMS + 1, 3, 0);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &last, MRP_ATTR_EVENT_NEW);
	run(80);
	check("both classes count toward the hard ID limit", at(EXT2, &last)->talker == NO_TALKER, view(&last));
	close_fixture();
}

static void upstream_failure(bool full)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	unsigned count = full ? MSRP_MAP_MAX_STREAMS : 1;
	for (unsigned i = 1; i <= count; i++) {
		struct msrp_talker_adv other = stream(i + 1, 3, 10);
		if (!full)
			memcpy(other.dest_mac, t.dest_mac, sizeof t.dest_mac);
		indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &other, MRP_ATTR_EVENT_NEW);
	}
	struct msrp_talker_failed failed = { .talker = t, .failure_info = { [7] = 33, [8] = 1 } };
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_FAILED, &failed, MRP_ATTR_EVENT_NEW);
	run(100);
	check(full ? "resource pressure preserves upstream failure" : "DA collision preserves upstream failure",
	      talker_is(EXT2, &t, FAILED) && failure_is(EXT2, &t, failed.failure_info, 1), view(&t));
	close_fixture();
}

static void failed_precedence(bool failed_first)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	struct msrp_talker_failed failed = { .talker = t, .failure_info = { [8] = 1 } };
	if (failed_first)
		indicate(EXT1, MSRP_ATTR_TYPE_TALKER_FAILED, &failed, MRP_ATTR_EVENT_NEW);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	if (!failed_first)
		indicate(EXT1, MSRP_ATTR_TYPE_TALKER_FAILED, &failed, MRP_ATTR_EVENT_NEW);
	run(80);
	check(failed_first ? "Failed then Advertise New" : "Advertise then Failed New",
	      talker_is(EXT2, &t, FAILED) && at(EXT2, &t)->attr.failure_info[8] == 1, view(&t));
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	unsigned before = at(EXT2, &t)->talker_new;
	struct state adv = { .type = MSRP_ATTR_TYPE_TALKER_ADV, .id = &t.stream_id };
	for (unsigned i = 0; i < 80; i++) {
		run(1);
		mrp_attr_visit(nb[EXT2].app, 0, visit, &adv);
		if (adv.found && adv.reg == MRP_REG_STATE_IN)
			break;
	}
	struct state old = { .type = MSRP_ATTR_TYPE_TALKER_FAILED, .id = &t.stream_id };
	mrp_attr_visit(nb[EXT2].app, 0, visit, &old);
	check("ordinary Join replaces Failed on the first Advertise PDU", talker_is(EXT2, &t, ADVERTISE) &&
	      (!old.found || old.reg == MRP_REG_STATE_MT) && at(EXT2, &t)->talker_new == before, view(&t));
	close_fixture();
}

static void receive_new(void)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	struct { struct msrp_stream_id id; uint8_t decl; } listener = { t.stream_id, READY };
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	indicate(EXT2, MSRP_ATTR_TYPE_LISTENER, &listener, MRP_ATTR_EVENT_JOININ);
	run(100);
	check("ordinary Join is advertised without New", talker_is(EXT2, &t, ADVERTISE) &&
	      !at(EXT2, &t)->talker_new && at(EXT1, &t)->listener == READY && !at(EXT1, &t)->listener_new, view(&t));

	listener.decl = ASKING_FAILED;
	indicate(EXT2, MSRP_ATTR_TYPE_LISTENER, &listener, MRP_ATTR_EVENT_JOININ);
	run(80);
	check("ordinary Listener change sends Join", at(EXT1, &t)->listener == ASKING_FAILED &&
	      !at(EXT1, &t)->listener_new, view(&t));

	// Retain a prepared Domain TX on EXT2. The other egress can transmit
	// immediately. A retry must reach EXT2 without repeating the event there
	// on every subsequent tick.
	assert(mrp_mad_join(msrp_map_app(map), EXT2, MSRP_ATTR_TYPE_DOMAIN, &CLASS_A, true) == 0);
	refuse_port = EXT2;
	run(25);
	assert(refusals);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(50);
	check("an unblocked egress receives the equal-valued New", at(INTERNAL, &t)->talker_new > 0 &&
	      !at(EXT2, &t)->talker_new, view(&t));
	refuse_port = -1;
	run(80);
	check("refused egress retries the Talker's New independently", at(EXT2, &t)->talker_new > 0 &&
	      !at(EXT1, &t)->listener_new, view(&t));
	unsigned before = at(EXT2, &t)->talker_new;
	indicate(EXT2, MSRP_ATTR_TYPE_LISTENER, &listener, MRP_ATTR_EVENT_NEW);
	run(80);
	check("equal Listener New leaves Talker events alone", at(EXT1, &t)->listener_new > 0 &&
	      at(EXT2, &t)->talker_new == before, view(&t));

	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_LV);
	check("bridge Leave enters LV", state_of(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t.stream_id).reg == MRP_REG_STATE_LV,
	      view(&t));
	run(MRP_LEAVE_TIME_CS - 1);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	run(2);
	check("timely redeclaration cancels the Leave", state_of(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t.stream_id).reg ==
	      MRP_REG_STATE_IN && talker_is(EXT2, &t, ADVERTISE), view(&t));
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_LV);
	run(MRP_LEAVE_TIME_CS + 80);
	check("expired Leave withdraws and reclaims the registration", !state_of(EXT1, MSRP_ATTR_TYPE_TALKER_ADV,
	      &t.stream_id).found && at(EXT2, &t)->talker == NO_TALKER, view(&t));
	close_fixture();
}

static void domain_capacity(void)
{
	core_fixture();
	for (uint16_t vid = 3; vid <= 5; vid++) {
		struct msrp_domain d = CLASS_A;
		d.vid = vid;
		domain(EXT2, &d, true);
	}
	run(80);
	struct msrp_domain conflict = CLASS_A;
	conflict.priority = 2;
	domain(EXT2, &conflict, true);
	run(80);
	check("fifth Domain can put the port at the boundary", msrp_map_boundary(map, EXT2), "conflicting priority");
	domain(EXT2, &conflict, false);
	run(120);
	check("Domain Leave restores the core port", !msrp_map_boundary(map, EXT2), "matching registrations remain");
	close_fixture();
}


// Churn with observer-only attributes. Every ID costs a participant record
// until reclaim runs, even though no Join indication reaches the MAP.
static void observer_churn(void)
{
	core_fixture();
	bool bounded = true;
	for (unsigned round = 0; round < 3; round++) {
		for (unsigned i = 1; i <= 160; i++) {
			struct msrp_talker_adv t = stream((uint8_t)i, 3, 10);
			indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_IN);
		}
		bounded &= mrp_attr_visit(msrp_map_app(map), EXT1, NULL, NULL) <= 2 * (int)MSRP_MAP_MAX_STREAMS + 1;
		run(5);
		bounded &= mrp_attr_visit(msrp_map_app(map), EXT1, NULL, NULL) == 1;
	}
	check("observer churn is bounded and reclaimed", bounded, "three bursts above the record limit");
	struct msrp_talker_adv t = stream(160, 3, 10);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(80);
	check("a previously filtered ID can register after reclaim", talker_is(EXT2, &t, ADVERTISE), view(&t));
	close_fixture();
}

static void reservation_lifecycle(void)
{
	char d[200];
	open_fixture();
	// Domain
	run(100);
	snprintf(d, sizeof d, "Domains registered by the neighbours: %u, %u, %u", nb[0].n_domains, nb[1].n_domains,
		nb[2].n_domains);
	check("the bridge declares its SR class A Domain on every port", only_class_a(INTERNAL) && only_class_a(EXT1) &&
		only_class_a(EXT2), d);
	domain(EXT1, &CLASS_B, true);
	run(100);
	snprintf(d, sizeof d, "Domains registered by the other two neighbours: %u, %u", nb[INTERNAL].n_domains,
		nb[EXT2].n_domains);
	check("a neighbour's Domain is not propagated", only_class_a(INTERNAL) && only_class_a(EXT2), d);
	snprintf(d, sizeof d, "boundary: %d, %d, %d", msrp_map_boundary(map, INTERNAL), msrp_map_boundary(map, EXT1),
		msrp_map_boundary(map, EXT2));
	check("a port with no Domain registration for class A is at the boundary", msrp_map_boundary(map, INTERNAL) &&
		msrp_map_boundary(map, EXT1) && msrp_map_boundary(map, EXT2), d);

	// Talker, at the boundary and in the domain
	struct msrp_talker_adv s1 = stream(1, 3, 1000);
	assert(msrp_declare_talker(nb[EXT1].app, 0, &s1, true) == 0);
	run(100);
	check("at the boundary a Talker Advertise is declared as Talker Failed, code 8, the Bridge Identifier",
		talker_is(INTERNAL, &s1, FAILED) && failure_is(INTERNAL, &s1, BRIDGE_ID, 8) && talker_is(EXT2, &s1, FAILED) &&
		failure_is(EXT2, &s1, BRIDGE_ID, 8) && at(EXT1, &s1)->talker == NO_TALKER, view(&s1));
	for (int p = 0; p < PORTS; p++)
		domain(p, &CLASS_A, true);
	run(100);
	check("in the domain it is declared as Talker Advertise on every other port, each port's latency added",
		!msrp_map_boundary(map, EXT2) && talker_is(INTERNAL, &s1, ADVERTISE) && talker_is(EXT2, &s1, ADVERTISE) &&
		at(EXT1, &s1)->talker == NO_TALKER, view(&s1));
	check("with no Listener the entry filters where the Talker is declared", entries_are(&s1, MSRP_MAP_FILTERING,
		MSRP_MAP_NO_ENTRY, MSRP_MAP_FILTERING), view(&s1));
	struct msrp_domain other_priority = CLASS_A;
	other_priority.priority = 2;
	domain(EXT2, &other_priority, true);
	run(100);
	check("a class A Domain of another priority puts the port at the boundary", msrp_map_boundary(map, EXT2) &&
		talker_is(EXT2, &s1, FAILED) && failure_is(EXT2, &s1, BRIDGE_ID, 8) && talker_is(INTERNAL, &s1, ADVERTISE),
		view(&s1));
	domain(EXT2, &other_priority, false);
	run(300);
	check("and its Leave returns the port to the domain", !msrp_map_boundary(map, EXT2) &&
		talker_is(EXT2, &s1, ADVERTISE), view(&s1));

	// Listener
	assert(msrp_declare_listener(nb[EXT2].app, 0, &s1.stream_id, READY) == 0);
	run(100);
	check("a Listener Ready is declared on the Talker's port only", at(EXT1, &s1)->listener == READY &&
		at(INTERNAL, &s1)->listener == NO_LISTENER && at(EXT2, &s1)->listener == NO_LISTENER, view(&s1));
	check("its port forwards, the port without a Listener filters", entries_are(&s1, MSRP_MAP_FILTERING,
		MSRP_MAP_NO_ENTRY, MSRP_MAP_FORWARDING) && hook_entry[EXT2] == MSRP_MAP_FORWARDING &&
		hook_entry[INTERNAL] == MSRP_MAP_FILTERING && hook_without_talker == 0, view(&s1));
	struct state talker_in = state_of(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &s1.stream_id);
	struct state listener_out = state_of(EXT1, MSRP_ATTR_TYPE_LISTENER, &s1.stream_id);
	struct state talker_out = state_of(EXT2, MSRP_ATTR_TYPE_TALKER_ADV, &s1.stream_id);
	struct state listener_in = state_of(EXT2, MSRP_ATTR_TYPE_LISTENER, &s1.stream_id);
	snprintf(d, sizeof d, "external 1: Talker %s/%s, Listener %s/%s; external 2: Talker %s/%s, Listener %s/%s",
		mrp_appl_state_name(talker_in.appl), mrp_reg_state_name(talker_in.reg),
		mrp_appl_state_name(listener_out.appl), mrp_reg_state_name(listener_out.reg),
		mrp_appl_state_name(talker_out.appl), mrp_reg_state_name(talker_out.reg),
		mrp_appl_state_name(listener_in.appl), mrp_reg_state_name(listener_in.reg));
	check("each port's own state: registered where it came in, declared where it goes out",
		talker_in.reg == MRP_REG_STATE_IN && !declaring(&talker_in) && declaring(&listener_out) &&
		listener_out.reg == MRP_REG_STATE_MT && declaring(&talker_out) && talker_out.reg == MRP_REG_STATE_MT &&
		listener_in.reg == MRP_REG_STATE_IN && !declaring(&listener_in), d);
	assert(msrp_declare_listener(nb[INTERNAL].app, 0, &s1.stream_id, ASKING_FAILED) == 0);
	run(100);
	check("Ready and Asking Failed from two ports merge into Ready Failed", at(EXT1, &s1)->listener == READY_FAILED &&
		entries_are(&s1, MSRP_MAP_FILTERING, MSRP_MAP_NO_ENTRY, MSRP_MAP_FORWARDING), view(&s1));
	assert(msrp_declare_listener(nb[INTERNAL].app, 0, &s1.stream_id, READY) == 0);
	run(100);
	check("two Ready merge into Ready, and both ports forward", at(EXT1, &s1)->listener == READY &&
		entries_are(&s1, MSRP_MAP_FORWARDING, MSRP_MAP_NO_ENTRY, MSRP_MAP_FORWARDING), view(&s1));

	// asCapable
	msrp_map_set_as_capable(map, EXT2, false);
	run(100);
	check("a port that is not asCapable: Talker Failed code 8, its Listener Ready counts as Asking Failed",
		talker_is(EXT2, &s1, FAILED) && failure_is(EXT2, &s1, BRIDGE_ID, 8) && at(EXT1, &s1)->listener == READY_FAILED &&
		entries_are(&s1, MSRP_MAP_FORWARDING, MSRP_MAP_NO_ENTRY, MSRP_MAP_FILTERING), view(&s1));
	msrp_map_set_as_capable(map, EXT2, true);
	run(100);
	check("asCapable again: Talker Advertise and Listener Ready again", talker_is(EXT2, &s1, ADVERTISE) &&
		at(EXT1, &s1)->listener == READY, view(&s1));

	// a Talker Failed registered
	static const uint8_t UPSTREAM[8] = { 0x80, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x77 };
	struct msrp_talker_failed s1_failed = { .talker = s1 };
	memcpy(s1_failed.failure_info, UPSTREAM, 8);
	s1_failed.failure_info[8] = 1;
	assert(msrp_withdraw_talker(nb[EXT1].app, 0, &s1.stream_id) == 0);
	assert(mrp_mad_join(nb[EXT1].app, 0, MSRP_ATTR_TYPE_TALKER_FAILED, &s1_failed, true) == 0);
	run(300);
	check("a registered Talker Failed is declared as Talker Failed, its FailureInformation kept",
		talker_is(INTERNAL, &s1, FAILED) && failure_is(INTERNAL, &s1, UPSTREAM, 1) && talker_is(EXT2, &s1, FAILED) &&
		failure_is(EXT2, &s1, UPSTREAM, 1), view(&s1));
	check("and the Listeners are declared as Asking Failed, every port filtering", at(EXT1, &s1)->listener ==
		ASKING_FAILED && entries_are(&s1, MSRP_MAP_FILTERING, MSRP_MAP_NO_ENTRY, MSRP_MAP_FILTERING), view(&s1));

	// the Talker leaves, and comes back after its Listeners
	assert(mrp_mad_leave(nb[EXT1].app, 0, MSRP_ATTR_TYPE_TALKER_FAILED, &s1_failed) == 0);
	run(300);
	check("the Talker's Leave withdraws the Talker and the Listener declarations", at(INTERNAL, &s1)->talker == NO_TALKER &&
		at(EXT2, &s1)->talker == NO_TALKER && at(EXT1, &s1)->listener == NO_LISTENER &&
		entries_are(&s1, MSRP_MAP_FILTERING, MSRP_MAP_NO_ENTRY, MSRP_MAP_FILTERING), view(&s1));
	assert(msrp_declare_talker(nb[EXT1].app, 0, &s1, true) == 0);
	run(100);
	check("a Talker registered after its Listeners: they are declared to it", talker_is(INTERNAL, &s1, ADVERTISE) &&
		talker_is(EXT2, &s1, ADVERTISE) && at(EXT1, &s1)->listener == READY &&
		entries_are(&s1, MSRP_MAP_FORWARDING, MSRP_MAP_NO_ENTRY, MSRP_MAP_FORWARDING), view(&s1));

	// a stream of another SR class
	struct msrp_talker_adv s2 = stream(2, 2, 1000);
	assert(msrp_declare_talker(nb[EXT1].app, 0, &s2, true) == 0);
	run(100);
	check("a Talker of a priority that is not the bridge's SR class is not declared", at(INTERNAL, &s2)->talker ==
		NO_TALKER && at(EXT2, &s2)->talker == NO_TALKER, view(&s2));

	// the end station talks
	struct msrp_talker_adv s3 = stream(3, 3, 0);
	assert(msrp_declare_talker(nb[INTERNAL].app, 0, &s3, true) == 0);
	assert(msrp_declare_listener(nb[EXT1].app, 0, &s3.stream_id, READY) == 0);
	run(100);
	check("the end station's Talker is declared on both external ports, a Listener Ready back to it",
		talker_is(EXT1, &s3, ADVERTISE) && talker_is(EXT2, &s3, ADVERTISE) && at(INTERNAL, &s3)->listener == READY &&
		at(EXT2, &s3)->listener == NO_LISTENER && entries_are(&s3, MSRP_MAP_NO_ENTRY, MSRP_MAP_FORWARDING,
		MSRP_MAP_FILTERING), view(&s3));

	// everything leaves
	assert(msrp_withdraw_listener(nb[EXT2].app, 0, &s1.stream_id) == 0);
	assert(msrp_withdraw_listener(nb[INTERNAL].app, 0, &s1.stream_id) == 0);
	assert(msrp_withdraw_listener(nb[EXT1].app, 0, &s3.stream_id) == 0);
	assert(msrp_withdraw_talker(nb[EXT1].app, 0, &s1.stream_id) == 0);
	assert(msrp_withdraw_talker(nb[EXT1].app, 0, &s2.stream_id) == 0);
	assert(msrp_withdraw_talker(nb[INTERNAL].app, 0, &s3.stream_id) == 0);
	run(400);
	check("after every Leave nothing is declared and no entry is left", at(INTERNAL, &s1)->talker == NO_TALKER &&
		at(EXT2, &s1)->talker == NO_TALKER && at(EXT1, &s3)->talker == NO_TALKER && at(EXT2, &s3)->talker == NO_TALKER &&
		at(EXT1, &s1)->listener == NO_LISTENER && at(INTERNAL, &s3)->listener == NO_LISTENER &&
		entries_are(&s1, MSRP_MAP_NO_ENTRY, MSRP_MAP_NO_ENTRY, MSRP_MAP_NO_ENTRY) &&
		entries_are(&s3, MSRP_MAP_NO_ENTRY, MSRP_MAP_NO_ENTRY, MSRP_MAP_NO_ENTRY), view(&s1));

	close_fixture();
}

static void stream_capacity(void)
{
	char d[200];
	core_fixture();
	unsigned declared_elsewhere = 0;
	for (unsigned n = 0; n <= MSRP_MAP_MAX_STREAMS; n++) {
		struct msrp_talker_adv t = stream((uint8_t)(10 + n), 3, 0);
		assert(msrp_declare_talker(nb[EXT1].app, 0, &t, true) == 0);
	}
	run(400);
	for (unsigned n = 0; n <= MSRP_MAP_MAX_STREAMS; n++) {
		struct msrp_talker_adv t = stream((uint8_t)(10 + n), 3, 0);
		declared_elsewhere += talker_is(EXT2, &t, ADVERTISE);
	}
	snprintf(d, sizeof d, "%u Talkers registered, %u declared on external 2, %u refused", MSRP_MAP_MAX_STREAMS + 1,
		declared_elsewhere, msrp_map_refused(map));
	check("one stream more than the table holds is refused and counted, the others declared",
		declared_elsewhere == MSRP_MAP_MAX_STREAMS && msrp_map_refused(map) >= 1, d);

	struct msrp_talker_adv admitted, waiting;
	bool found_admitted = false, found_waiting = false;
	for (unsigned n = 0; n <= MSRP_MAP_MAX_STREAMS; n++) {
		struct msrp_talker_adv t = stream((uint8_t)(10 + n), 3, 0);
		if (talker_is(EXT2, &t, ADVERTISE)) {
			admitted = t;
			found_admitted = true;
		} else if (talker_is(EXT2, &t, FAILED) && failure_is(EXT2, &t, BRIDGE_ID, 10)) {
			waiting = t;
			found_waiting = true;
		}
	}
	check("overflow registration announces resource failure", found_waiting, "code 10");
	if (found_waiting && found_admitted) {
		assert(msrp_withdraw_talker(nb[EXT1].app, 0, &admitted.stream_id) == 0);
		run(140);
		check("capacity returns to a still-live waiting Talker", talker_is(EXT2, &waiting, ADVERTISE), view(&waiting));
	}
	close_fixture();
}

// Compare the outgoing Applicant at the exact tick, before its next wire PDU.
static void reuse_after_leaveall(unsigned gap)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(80);
	// Talker Advertise message containing a LeaveAll vector with zero values.
	uint8_t leaveall[36] = { 0, MSRP_ATTR_TYPE_TALKER_ADV, 25, 0, 29, 0x20, 0 };
	assert(msrp_map_rx(map, EXT1, leaveall, sizeof leaveall) == 0);
	run(30);
	assert(state_of(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t.stream_id).reg == MRP_REG_STATE_LV);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_LV);
	run(gap);
	t.max_frame_size++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	check("reuse is timed from the explicit Leave received in LV",
	      declares_code(EXT2, &t, gap < 2 * MRP_LEAVEALL_TIME_CS ? 16 : 0), view(&t));
	close_fixture();
}

static void early_reuse(unsigned early)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(80);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_LV);
	run(2 * MRP_LEAVEALL_TIME_CS - early);
	t.max_frame_size++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(early - 1);
	check("early changed declaration is Failed before the deadline",
	      declares_code(EXT2, &t, 16) && declares_code(INTERNAL, &t, 16), view(&t));
	run(1);
	check("registered changed value becomes Advertise at the deadline",
	      declares_code(EXT2, &t, 0) && declares_code(INTERNAL, &t, 0), view(&t));
	run(40 - early);
	for (unsigned elapsed = 40; elapsed <= 6000; elapsed += 40) {
		indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
		run(40);
	}
	check("both peers receive the changed value while the Talker keeps refreshing",
	      talker_is(EXT2, &t, ADVERTISE) && talker_is(INTERNAL, &t, ADVERTISE), view(&t));
	close_fixture();
}

static void cross_vlan_claim(void)
{
	core_fixture();
	struct msrp_talker_adv incumbent = stream(1, 3, 10), other = incumbent;
	other.stream_id.bytes[5]++;
	other.vlan_id++;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &incumbent, MRP_ATTR_EVENT_NEW);
	run(80);
	indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &other, MRP_ATTR_EVENT_NEW);
	run(80);
	check("one Talker owns the destination across VIDs",
	      talker_is(EXT2, &incumbent, ADVERTISE) && talker_is(EXT2, &other, FAILED) &&
	      failure_is(EXT2, &other, BRIDGE_ID, 5), view(&other));
	close_fixture();
}

static void waiting_claims(int incumbent_port)
{
	core_fixture();
	for (unsigned n = 0; n < MSRP_MAP_MAX_STREAMS; n++) {
		struct msrp_talker_adv occupied = stream(10 + n, 3, 10);
		indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &occupied, MRP_ATTR_EVENT_NEW);
	}
	struct msrp_talker_adv incumbent = stream(1, 3, 10), first = stream(2, 3, 10);
	memcpy(first.dest_mac, incumbent.dest_mac, sizeof first.dest_mac);
	assert(msrp_declare_listener(nb[EXT2].app, 0, &incumbent.stream_id, READY) == 0);
	run(60);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &first, MRP_ATTR_EVENT_NEW);
	indicate(incumbent_port, MSRP_ATTR_TYPE_TALKER_ADV, &incumbent, MRP_ATTR_EVENT_NEW);
	run(80);
	check("both claimants are waiting for an admission slot",
	      talker_is(EXT2, &first, FAILED) && failure_is(EXT2, &first, BRIDGE_ID, 10) &&
	      talker_is(EXT2, &incumbent, FAILED) && failure_is(EXT2, &incumbent, BRIDGE_ID, 10), view(&incumbent));

	for (unsigned n = 0; n < 2; n++) {
		struct msrp_talker_adv occupied = stream(10 + n, 3, 10);
		indicate(INTERNAL, MSRP_ATTR_TYPE_TALKER_ADV, &occupied, MRP_ATTR_EVENT_LV);
		run(100);
		check(n ? "second free slot preserves the forwarding reservation" : "first free slot establishes forwarding",
		      talker_is(EXT2, &incumbent, ADVERTISE) && at(incumbent_port, &incumbent)->listener == READY &&
		      msrp_map_entry(map, EXT2, &incumbent.stream_id) == MSRP_MAP_FORWARDING, view(&incumbent));
	}
	check("later admission gets destination-in-use on both egresses",
	      talker_is(EXT2, &first, FAILED) && failure_is(EXT2, &first, BRIDGE_ID, 5) &&
	      talker_is(INTERNAL, &first, FAILED) && failure_is(INTERNAL, &first, BRIDGE_ID, 5), view(&first));
	close_fixture();
}

static void latency_guarantee(void)
{
	core_fixture();
	struct msrp_talker_adv t = stream(1, 3, 10);
	assert(msrp_declare_listener(nb[EXT2].app, 0, &t.stream_id, READY) == 0);
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_NEW);
	run(80);
	check("Ready Listener has the original egress guarantee", talker_is(EXT2, &t, ADVERTISE) &&
	      at(EXT1, &t)->listener == READY && hook_entry[EXT2] == MSRP_MAP_FORWARDING, view(&t));
	t.accumulated_latency = 5000;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	run(80);
	check("an increase beyond the guarantee fails the egress", at(EXT2, &t)->talker == FAILED &&
	      failure_is(EXT2, &t, BRIDGE_ID, 7) && at(EXT1, &t)->listener == ASKING_FAILED &&
	      hook_entry[EXT2] == MSRP_MAP_FILTERING, view(&t));
	t.accumulated_latency = 5;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_ADV, &t, MRP_ATTR_EVENT_JOININ);
	run(80);
	check("a delay below the bound permits forwarding", talker_is(EXT2, &t, ADVERTISE) &&
	      at(EXT1, &t)->listener == READY && hook_entry[EXT2] == MSRP_MAP_FORWARDING, view(&t));
	struct msrp_talker_failed failed = { .talker = t, .failure_info = { [7] = 33, [8] = 1 } };
	failed.talker.accumulated_latency = 5000;
	indicate(EXT1, MSRP_ATTR_TYPE_TALKER_FAILED, &failed, MRP_ATTR_EVENT_NEW);
	run(80);
	check("incoming failure retains the upstream identifier and cause", at(EXT2, &t)->talker == FAILED &&
	      failure_is(EXT2, &t, failed.failure_info, 1), view(&t));
	close_fixture();
}

static bool known_gap(bool enabled, const char *reason)
{
	if (!enabled)
		printf("[SKIP] Milestone 12: %s\n", reason);
	return enabled;
}

int main(int argc, char **argv)
{
	setvbuf(stdout, NULL, _IOLBF, 0);
	bool gaps = argc == 2 && strcmp(argv[1], "--milestone-12") == 0;
	if (argc != 1 && !gaps)
		return 2;
	tables();
	registration_identity();
	reuse_deadline(2 * MRP_LEAVEALL_TIME_CS - 1, false);
	reuse_deadline(2 * MRP_LEAVEALL_TIME_CS, false);
	reuse_deadline(2 * MRP_LEAVEALL_TIME_CS + 1, false);
	reuse_deadline(2 * MRP_LEAVEALL_TIME_CS, true);
	active_refresh();
	mixed_capacity();
	upstream_failure(false);
	upstream_failure(true);
	failed_precedence(true);
	failed_precedence(false);
	receive_new();
	domain_capacity();
	observer_churn();
	reservation_lifecycle();
	stream_capacity();
	if (known_gap(gaps, "LeaveAll starts the reuse interval before explicit withdrawal")) {
		reuse_after_leaveall(1970);
		reuse_after_leaveall(1999);
		reuse_after_leaveall(2000);
	}
	if (known_gap(gaps, "an early changed declaration cancels the reuse deadline")) {
		early_reuse(20);
		early_reuse(1);
	}
	if (known_gap(gaps, "the destination owner is scoped to one VID"))
		cross_vlan_claim();
	if (known_gap(gaps, "waiters on separate ingresses can evict a forwarding stream"))
		waiting_claims(INTERNAL);
	if (known_gap(gaps, "claim order on one ingress can revoke the earlier admission"))
		waiting_claims(EXT1);
	if (known_gap(gaps, "an active egress can exceed its latency guarantee"))
		latency_guarantee();
	printf("%s\n", failures ? "FAIL" : "PASS");
	return failures ? 1 : 0;
}
