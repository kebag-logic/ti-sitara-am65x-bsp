// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// aecp_far.h - the datapath behind the mailbox's face block (contract 2.3) on
// Linux: what the RISC-V end station's fabric answers to AECP's face
// (milan-fpga sw/firmware/ctrl/aecp/aecp_face.h), answered here from the
// system, through the mailbox model's far side (host/mbx_model.h,
// mbx_model_far).
//
//   window / kind                  answered from
//   -----------------------------  ---------------------------------------------
//   GSI kind 0, STREAM_OUTPUT      the datapath block: the stream's ID, its MAAP
//                                  address while SRP declares it, its VLAN; the
//                                  media block: the presentation time offset
//                                  the talker uses (Milan v1.2 5.4.2.10.2)
//   GSI kind 0, STREAM_INPUT       nothing of its own: the bridge takes the
//                                  stream, flags and VLAN from ACMP's view and
//                                  the SRP words from SRP (ctrl_app_aecp.c)
//   GSI kind 0, selector 15        SET_STREAM_FORMAT's verdict: an AAF input
//                                  takes its family's 48 kHz formats, any other
//                                  stream its generated current_format
//   GSI kind 1 (GET_AVB_INFO)      flexptpd: the grandmaster, the mean link
//                                  delay, asCapable; gPTP enabled while its
//                                  status block is read; SRP_ENABLED while SRP
//                                  runs; SR class A on the Domain SRP declares
//   GSI kind 2 (GET_AS_PATH)       flexptpd's path trace, the grandmaster
//                                  first and the board last; from a flexptpd
//                                  that publishes none, the board alone as
//                                  grandmaster or a grandmaster directly
//                                  attached, and otherwise no answer
//   CTR (GET_COUNTERS)             AVB_INTERFACE: LINK_UP, LINK_DOWN and
//                                  GPTP_GM_CHANGED, counted here; CLOCK_DOMAIN:
//                                  LOCKED and UNLOCKED, flexptpd's lock to the
//                                  grandmaster the media clock follows, while
//                                  its status is live (softfab.c poll_gptp);
//                                  each STREAM_INPUT and STREAM_OUTPUT: the
//                                  Milan counters milan-mediad keeps for it
//                                  (media.h), valid as it marks them
//   EDIT (ADD/REMOVE_AUDIO_MAPPINGS) refused at its begin (NOT_SUPPORTED) while
//                                  milan-mediad does not route that direction
//                                  by the maps; else every beat is accepted,
//                                  as AECP's core has checked the records
//   AMAP                           never asked by the face
//   F_COMMIT                       acknowledged at once, its settings taken:
//                                  the clock source, the inputs' formats and
//                                  the outputs' presentation time offsets,
//                                  which milan-ctrld publishes (datapath.h)
//
// A counter that moves raises the face's COUNTERS_CHANGED for its descriptor,
// a grandmaster, asCapable or link change raises AVB_INFO_CHANGED and
// AS_PATH_CHANGED, and an AS path that moves under the same grandmaster
// AS_PATH_CHANGED, so AECP sends its unsolicited notifications (Milan v1.2
// 5.4.5.2, Table 5.22). The media block is read every aecp_far_poll.

#ifndef MILAN_AECP_FAR_H
#define MILAN_AECP_FAR_H

#include <stdbool.h>
#include <stdint.h>

#include "datapath.h"
#include "media.h"
#include "softfab.h"

#define AECP_FAR_STREAMS 8u
#define AECP_FAR_COUNTED (MILAN_MEDIA_MAX_AAF + 1u) // the streams a media program can count each way (stream_poll)

struct aecp_far_config {
	const char *media_name;                     // the media block's shm_open() name
	uint16_t vlan;                              // the talker's streams' VLAN (SR class A)
	uint8_t class_a_priority;                   // their PCP
	unsigned n_inputs, n_outputs;
	uint64_t input_format[AECP_FAR_STREAMS];    // each STREAM_INPUT's generated current_format
	uint64_t output_format[AECP_FAR_STREAMS];
};

struct aecp_far_counters {
	uint32_t valid;
	uint32_t value[32];
};

struct aecp_far {
	struct aecp_far_config cfg;
	struct softfab *fab;
	const struct milan_dp *dp;
	struct milan_media media_copy;
	bool media_valid;
	bool link_up, domain_locked, as_capable;
	uint64_t gm_id;
	uint64_t gm_counted;            // the last grandmaster GPTP_GM_CHANGED counted from, 0 for none
	uint64_t path[GPTP_PATH_MAX];               // the AS path last notified (aecp_far.c as_path)
	uint64_t avb_delay_flags, avb_class_a;      // GET_AVB_INFO's words 1 and 8 as last notified (avb_word)
	unsigned path_n;
	uint32_t link_ups, link_downs, gm_changes, locks, unlocks;
	struct aecp_far_counters input[AECP_FAR_COUNTED], output[AECP_FAR_COUNTED]; // the last poll's
	uint64_t next_media_ms;
	uint32_t answers, silent, commits, refused_edits;
	// the face's settings as last committed (aecp_far.c commit): CLOCK_DOMAIN 0's
	// source, each STREAM_INPUT's format, and each STREAM_OUTPUT's presentation
	// time offset where a controller set one; `settings` counts the commits
	uint16_t clock_source;
	uint64_t input_format[AECP_FAR_STREAMS];
	uint32_t pto_ns[AECP_FAR_STREAMS];
	bool pto_set[AECP_FAR_STREAMS];
	uint32_t settings;
	// map edits through the EDIT window: accepted transactions finished, and
	// begins refused because milan-mediad does not route by the maps
	uint32_t map_edits;
	bool open;                                  // AECP is open: an edit is a controller's (aecp_far_open)
	// Whether one mapping of an ADD_AUDIO_MAPPINGS is taken, asked for each as
	// the edit validates it, before any is applied: false refuses the whole
	// command, BAD_ARGUMENTS, with no map changed (the core's edit port,
	// aecp_face.c edit). NULL takes every one. `refused_records` counts the
	// refusals.
	bool (*add_allowed)(uint16_t port_type, uint16_t port_index, const struct milan_dp_mapping *row);
	uint32_t refused_records;
};

// Bind the far side to fab's mailbox model. dp and fab outlive it.
void aecp_far_init(struct aecp_far *f, struct softfab *fab, const struct milan_dp *dp,
		   const struct aecp_far_config *cfg);
// From the main loop: read the media block (every 100 ms) and raise the face
// events of whatever moved since the last call.
void aecp_far_poll(struct aecp_far *f);
// Once AECP is open: a map edit is then a controller's, which waits for the
// media plane to route by the maps. Before it, the saved state's maps are
// taken as they are restored.
void aecp_far_open(struct aecp_far *f);

#endif // MILAN_AECP_FAR_H
