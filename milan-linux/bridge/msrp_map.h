// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// msrp_map.h - MSRP attribute propagation of a bridge (IEEE 802.1Q-2018
// 35.2.4), on lwSRP.
//
// A SKELETON of the embedded AVB bridge (docs/design/embedded-bridge.md): it
// runs on a build host only, no image installs it, and it writes nothing to
// hardware.
//
// lwSRP keeps one MRP participant per port and the MSRP codecs. Its own
// propagation is turned off: its hook names the ports to declare on and cannot
// change the value per port. This module propagates instead, from the
// registrations lwSRP indicates:
//
//   Talker    declared on every other port, its accumulated latency increased
//             by that port's (35.2.4.3, Table 35-10, 35.2.2.8.6). A Talker
//             Advertise becomes a Talker Failed with code 8 on a port at the
//             SRP domain boundary (35.2.1.4 h), IEEE 802.1BA-2011 6.4). A
//             stream of a priority that is not the bridge's SR class is not
//             declared (35.2.4).
//   Listener  adjusted by the Talker on its port (Table 35-11), merged over
//             the ports (Table 35-14) and declared on the port the Talker is
//             registered on, whichever of the two arrived first (35.2.4.4).
//   Domain    declared on every port from the configuration, never
//             propagated (35.2.4).
//
// Each port and stream also has the state Table 35-12 gives its Dynamic
// Reservation Entry. The skeleton reports it; nothing consumes it yet.
//
// Not here: the bandwidth check, stream importance, the idle slope, port
// states from a spanning tree, MVRP. The design page lists them.

#ifndef MSRP_MAP_H
#define MSRP_MAP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "shish_lan/msrp.h"

#define MSRP_MAP_MAX_PORTS 8u
#define MSRP_MAP_MAX_STREAMS 64u

// IEEE 802.1Q-2018 Table 35-6
#define MSRP_FAILURE_EGRESS_NOT_AVB_CAPABLE 8u

// A Talker attribute on a port: registered there, or declared there.
enum msrp_map_talker {
	MSRP_MAP_TALKER_NONE = 0,
	MSRP_MAP_TALKER_ADVERTISE,
	MSRP_MAP_TALKER_FAILED,
};

// A stream's Dynamic Reservation Entry on a port (IEEE 802.1Q-2018 Table 35-12).
enum msrp_map_entry {
	MSRP_MAP_NO_ENTRY = 0,
	MSRP_MAP_FILTERING,
	MSRP_MAP_FORWARDING,
};

struct msrp_map;

// A stream's entry on a port changed. talker is the registered Talker's value,
// NULL once none is registered. It must not call back into the map.
typedef void (*msrp_map_entry_fn)(void *ctx, uint8_t port, const struct msrp_stream_id *stream,
	const struct msrp_talker_adv *talker, enum msrp_map_entry entry);

struct msrp_map_config {
	uint8_t n_ports;  // 2 to MSRP_MAP_MAX_PORTS
	// Bridge Identifier: the system identifier in a Talker Failed this bridge
	// makes (35.2.2.8.7 a)).
	uint8_t bridge_id[8];
	// The one SR class of the bridge, declared on every port (35.2.2.9).
	struct msrp_domain domain;
	// portTcMaxLatency of each port for that class, in ns: added to a Talker
	// declared on the port (35.2.2.8.6).
	uint32_t latency_ns[MSRP_MAP_MAX_PORTS];
	msrp_map_entry_fn on_entry;  // optional
	void *ctx;
};

// Every port starts asCapable and without a Domain registration, so at the
// SRP domain boundary. NULL: bad configuration or no memory.
struct msrp_map *msrp_map_create(const struct msrp_map_config *config);
void msrp_map_destroy(struct msrp_map *map);

// The participants, to read their state (mrp_attr_visit). They run the timers
// of IEEE 802.1Q-2018 Table 10-7. Drive them through the calls below, which
// propagate after each event.
struct mrp_app *msrp_map_app(struct msrp_map *map);

// One received MSRPDU, without its Ethernet header. Returns mrp_rx's result.
int msrp_map_rx(struct msrp_map *map, uint8_t port, const uint8_t *pdu, size_t len);

// One centisecond, for every port. lwSRP keeps its timers in one list for the
// process: this is also the tick of any other MRP application in it.
void msrp_map_tick(struct msrp_map *map);

// One transmit opportunity of a port: mrp_transmit's contract and result.
int msrp_map_transmit(struct msrp_map *map, uint8_t port, uint8_t *pdu, size_t capacity, mrp_send_fn send, void *ctx);

// gPTP's asCapable of a port. FALSE puts the port at the SRP domain boundary
// (IEEE 802.1BA-2011 6.4 a)).
void msrp_map_set_as_capable(struct msrp_map *map, uint8_t port, bool as_capable);

// SRPdomainBoundaryPort of a port for the bridge's SR class (35.2.1.4 h)).
bool msrp_map_boundary(const struct msrp_map *map, uint8_t port);

// A stream's entry on a port; MSRP_MAP_NO_ENTRY for an unknown stream.
enum msrp_map_entry msrp_map_entry(const struct msrp_map *map, uint8_t port, const struct msrp_stream_id *stream);

// Count streams placed on the waiting list and indications refused at the
// record limit. The map admits up to MSRP_MAP_MAX_STREAMS and retains up to
// twice that many IDs including waiting streams and FirstValues in hold-down.
unsigned msrp_map_refused(const struct msrp_map *map);

// The tables, as functions of their two inputs. A Listener declaration type
// of MSRP_LISTENER_DECL_IGNORE stands for "(none)".

// Table 35-11: a Listener registered on a port, by the Talker on that port.
enum msrp_listener_decl msrp_map_incoming(enum msrp_listener_decl listener, enum msrp_map_talker talker);
// Table 35-14: two Listener declaration types, merged.
enum msrp_listener_decl msrp_map_merge(enum msrp_listener_decl first, enum msrp_listener_decl second);
// Table 35-12: the entry of a port, by its Listener and its Talker.
enum msrp_map_entry msrp_map_entry_of(enum msrp_listener_decl listener, enum msrp_map_talker talker);

#endif
