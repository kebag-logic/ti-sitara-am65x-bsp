// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// datapath.h - the datapath block: what the control plane (milan-ctrld)
// tells the media plane about the streams, in POSIX shared memory.
//
// It stands in for the fabric's datapath CSR window of the RISC-V end
// station: the MAAP allocation the talker addresses its streams to, each
// STREAM_OUTPUT's identity, and each STREAM_INPUT the listener has settled on.
// One writer (milan-ctrld), any number of readers. Every update runs under a
// sequence counter that is odd while it is written, so a reader copies the
// block and retries until it reads the same even value before and after.

#ifndef MILAN_DATAPATH_H
#define MILAN_DATAPATH_H

#include <stdbool.h>
#include <stdint.h>

#define MILAN_DP_NAME "/milan-datapath"         // shm_open() name
#define MILAN_DP_MAGIC 0x3150444Du              // "MDP1"
#define MILAN_DP_VERSION 8u
#define MILAN_DP_MAX_SOURCES 8u
#define MILAN_DP_MAX_SINKS 8u
#define MILAN_DP_MAX_PORTS 4u           // STREAM_PORT_INPUTs, and STREAM_PORT_OUTPUTs, with a dynamic map
// Mappings an input port holds at most: one per cluster channel of the widest
// STREAM_PORT_INPUT, the shape header's key domain (srp_entity_gen.h, which
// every unit is compiled with): 10 on the PocketBeagle 2, 8 USB clusters and
// the loopback's two, 12 on the SK-AM62B-P1, whose port 3 has the jack's two
// clusters too
#define MILAN_DP_MAP_ROWS (AECP_ENTITY_KEY_CLUSTERS * AECP_ENTITY_KEY_CLUSTER_CHANNELS)
// Mappings an output port holds at most: one per AAF stream channel of the
// model (8 + 8 + 8 + 8), since a stream channel has one source across every
// output port (Milan v1.2 5.4.2.27), and one port's clusters may be the
// source of them all (its "Loopback Out 01" into every stream)
#define MILAN_DP_OUT_MAP_ROWS 32u
// The stream-port loopback's clusters (loopback.h): the last two of every
// STREAM_PORT_INPUT, "Loopback In 01" and "Loopback In 02", and of every
// STREAM_PORT_OUTPUT, "Loopback Out 01" and "Loopback Out 02", on every model
#define MILAN_DP_LOOPBACK_CLUSTERS 2u

// One mapping of a STREAM_PORT_INPUT's dynamic map (IEEE 1722.1-2021 7.4.44.2):
// channel `channel` of STREAM_INPUT `stream` to channel `cluster_channel` of
// the port's cluster at offset `cluster` from its base_cluster
struct milan_dp_mapping {
	uint16_t stream;
	uint16_t channel;
	uint16_t cluster;
	uint16_t cluster_channel;
};

struct milan_dp_map {
	uint16_t count;
	uint16_t clusters;      // the port's number_of_clusters (IEEE 1722.1-2021 7.2.13): its stream's run of USB
				// channels, then the clusters played elsewhere (listener.h: the jack, the loopback)
	uint16_t pad[2];
	struct milan_dp_mapping rows[MILAN_DP_MAP_ROWS];
};

// A STREAM_PORT_OUTPUT's dynamic map, in the same rows: channel `channel` of
// STREAM_OUTPUT `stream` carries channel `cluster_channel` of the port's
// cluster at offset `cluster`
struct milan_dp_out_map {
	uint16_t count;
	uint16_t clusters;      // the port's number_of_clusters (IEEE 1722.1-2021 7.2.13): its stream's run,
				// then the clusters the talker's taps feed (talker.h talker_tap)
	uint16_t pad[2];
	struct milan_dp_mapping rows[MILAN_DP_OUT_MAP_ROWS];
};

// A STREAM_OUTPUT (talker side).
struct milan_dp_source {
	uint64_t stream_id;     // the entity's MAC, then the 16-bit unique ID
	uint64_t dest_mac;      // 48 bits, valid with dest_mac_valid
	uint16_t vlan_id;
	uint8_t dest_mac_valid; // MAAP holds an address for this stream
	uint8_t licensed;       // SRP: a Listener is registered for it and its reservation stands
	uint8_t declared;       // SRP: its Talker Advertise or Failed is declared (TALKER_DECL;
				// Milan v1.2 4.3.3.1: only once probed or asked for by a Listener)
	uint8_t pad[3];
	// The presentation time offset a controller set with SET_STREAM_INFO
	// (Milan v1.2 5.3.7.6, 5.4.2.9), saved and restored at boot, valid with
	// pto_set (0 ns is a value a controller may set). Without one the talker
	// uses its default (milan-mediad -o, 2 ms on the board). The talker takes
	// it when the stream starts: a streaming output refuses SET_STREAM_INFO.
	uint32_t pto_ns;
	uint8_t pto_set;
	uint8_t pad2[3];
};

// A STREAM_INPUT (listener side).
struct milan_dp_sink {
	uint64_t stream_id;
	uint64_t dest_mac;      // 48 bits
	uint16_t vlan_id;
	uint8_t listening;      // ACMP settled: receive this stream
	uint8_t bound;          // ACMP's bound state (Milan v1.2 5.3.8.2), settled or not
	uint32_t binds;         // times it went from not bound to bound, or was re-patched
				// to another talker while bound (milan_ctrld.c), which zeroes
				// the input's Milan counters (Milan v1.2 5.3.8.10, media.h);
				// counted on from the block a restarted writer takes over
	uint64_t format;        // the STREAM_INPUT's current stream_format (Milan v1.2 5.4.2.7): the
				// one a controller set, else the model's; the listener's channel count
	uint8_t started;        // the publication's BINDING.STARTED: 0 after STOP_STREAMING or a BIND_RX
				// with STREAMING_WAIT, and the input discards what it receives
				// (Milan v1.2 5.3.8.7); START_STREAMING sets it again
	uint8_t pad[7];
};

struct milan_dp {
	uint32_t magic;
	uint32_t version;
	uint32_t seq;           // odd while milan-ctrld writes
	uint32_t writer_pid;
	uint64_t entity_id;
	uint64_t mac;           // the entity's 48-bit MAC
	uint64_t gm_id;         // the gPTP grandmaster ADP advertises
	uint8_t gm_domain;
	uint8_t link_up;
	uint8_t maap_valid;
	uint8_t srp;            // SRP runs: a source streams only while it is licensed
	uint16_t maap_count;
	uint16_t pad1;
	uint64_t maap_base;     // 48 bits
	uint32_t n_sources;
	uint32_t n_sinks;
	struct milan_dp_source sources[MILAN_DP_MAX_SOURCES];
	struct milan_dp_sink sinks[MILAN_DP_MAX_SINKS];
	// CLOCK_DOMAIN 0's current CLOCK_SOURCE (0 internal, 1 CRF, 2 + k AAF input k),
	// as the face commits it, and the count of its changes
	uint16_t clock_source;
	uint16_t pad2;
	uint32_t clock_changes;
	// SRP's view of the interface (the publication block): the class A bandwidth
	// admitted for the declared sources, Ethernet overhead included, for the
	// credit-based shaper's idle slope (802.1Q-2018 34.3, Milan v1.2 4.3.3.2), and
	// the SR class Domain the declarations carry (802.1Q-2018 35.2.2.8.7)
	uint32_t idle_slope_bps;
	uint16_t sr_vid;
	uint8_t sr_priority;
	uint8_t sr_adopted;     // the Domain is the bridge's, not the default
	// Each STREAM_PORT_INPUT's current dynamic map, AECP's own (Milan v1.2
	// 5.3.3.9): the model's default, a saved one restored at boot, then each
	// accepted ADD_AUDIO_MAPPINGS or REMOVE_AUDIO_MAPPINGS. `map_seq` counts
	// every publication of them, and of the output maps below.
	uint32_t n_ports;
	uint32_t map_seq;
	struct milan_dp_map input_maps[MILAN_DP_MAX_PORTS];
	// Each STREAM_PORT_OUTPUT's current dynamic map, the same way (Milan v1.2
	// 5.3.9.1). A stream channel no row names carries silence.
	uint32_t n_output_ports;
	uint32_t pad3;
	struct milan_dp_out_map output_maps[MILAN_DP_MAX_PORTS];
};

// Writer: create (or take over) the block and map it; NULL on failure. A block
// taken over is zeroed but for each sink's binds.
struct milan_dp *milan_dp_create(const char *name);
// Reader: map an existing block read-only; NULL when absent or of another
// layout.
const struct milan_dp *milan_dp_open(const char *name);
// Writer: bracket every update.
void milan_dp_begin(struct milan_dp *dp);
void milan_dp_end(struct milan_dp *dp);
// Reader: a consistent copy of the whole block; false after too many retries.
bool milan_dp_snapshot(const struct milan_dp *dp, struct milan_dp *out);
// Reader: the block's update counter now; not the seq of a reader's last
// snapshot once milan-ctrld has written the block since (shmblk_seq).
uint32_t milan_dp_seq(const struct milan_dp *dp);

// What sink k listens to, from a snapshot: the block's sink, or with
// `self_loop` (milan-mediad -X, a board's own streams back through the MAC
// loopback) the board's own source k, bound once, while it has a destination.
// False when the snapshot has no such sink.
bool milan_dp_sink_view(const struct milan_dp *dp, unsigned k, bool self_loop, struct milan_dp_sink *out);

// Whether an input takes the AVTPDUs of a sink view: ACMP has settled on its
// stream and its binding is started. A stopped one discards them (Milan v1.2
// 5.3.8.7), as an unbound one does.
bool milan_dp_sink_receives(const struct milan_dp_sink *k);

#endif // MILAN_DATAPATH_H
