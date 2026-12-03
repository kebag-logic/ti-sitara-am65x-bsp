// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// gptp_shm.h - the gPTP status that flexptpd publishes in shared memory.
//
// flexptpd (kebag-logic/flexPTP, branch gptp) is the PB2's IEEE 802.1AS end
// station. It keeps a snapshot of its port in /dev/shm/<name> (by default
// "flexptpd.<interface>"): the grandmaster, asCapable, the link delay, the
// rate ratios, the servo's time error. The block is a seqlock: its writer
// makes `seq` odd while it copies, even again after; a reader that saw it
// change or odd reads again.
//
// The layout below mirrors the fork's linux/flexptpd_shm.h and
// src/flexptp/gptp_status.h (PtpGptpStatus, layout 3): the same fields, in
// the same order, with natural alignment. The size and a few offsets are
// checked at compile time; `layout` and `size` are checked at run time.
// Layout 2 appends the path trace to layout 1, whose fields keep their
// offsets, and layout 3 holds 63 entries of it where layout 2 held 17. Blocks
// of layouts 1 and 2, earlier flexptpds', are read too: layout 1 with no path.
//
// The header's `steps` counts the PHC's steps outside the seqlock, at the
// moment each happens: one more as flexptpd begins to set the clock, one more
// once it has (flexPTP patch 0025; always 0 from an earlier flexptpd). The
// media plane's talker loads it at every slot (gptp_time.h).

#ifndef MILAN_GPTP_SHM_H
#define MILAN_GPTP_SHM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define GPTP_SHM_MAGIC "FLXPTPD"
#define GPTP_SHM_LAYOUT 3u
#define GPTP_SHM_LAYOUT_1_BYTES 136u    // PtpGptpStatus before the path trace
#define GPTP_SHM_LAYOUT_2_BYTES 280u    // layout 2: the path trace's 17 entries
#define GPTP_PATH_MAX 63u               // PTP_GPTP_STATUS_PATH_MAX: the most one GET_AS_PATH carries

// PtpBmcaFsmState, as portState carries it
enum gptp_port_state {
	GPTP_PORT_INITIALIZING = 0,
	GPTP_PORT_LISTENING = 1,
	GPTP_PORT_PRE_MASTER = 2,
	GPTP_PORT_MASTER = 3,
	GPTP_PORT_SLAVE = 4,
	GPTP_PORT_PASSIVE = 5,
	GPTP_PORT_UNCALIBRATED = 6,
	GPTP_PORT_FAULTY = 7,
	GPTP_PORT_DISABLED = 8,
};

// PtpGptpStatus. Identities in host order: the 64-bit value whose big-endian
// bytes are the ClockIdentity on the wire.
struct gptp_status {
	uint32_t version;
	uint32_t updates;

	uint8_t port_state;
	uint8_t link_up;
	uint8_t as_capable;
	uint8_t is_measuring_delay;
	uint8_t domain;
	uint8_t gm_present;
	uint8_t locked;
	uint8_t r0;

	uint64_t own_identity;

	uint64_t gm_identity;          // 0 when none
	uint8_t gm_priority1;
	uint8_t gm_clock_class;
	uint8_t gm_clock_accuracy;
	uint8_t gm_priority2;
	uint16_t gm_variance;
	uint16_t steps_removed;
	uint16_t gm_time_base_indicator;
	uint16_t r1;
	uint32_t gm_changes;

	int64_t mean_link_delay_ns;
	double neighbor_rate_ratio;
	double rate_ratio;
	int64_t time_error_ns;
	double tuning_ppb;
	int8_t log_sync_interval;
	int8_t log_pdelay_interval;
	int8_t log_announce_interval;
	uint8_t r2;

	uint32_t sync_rx;
	uint32_t sync_timeouts;
	uint32_t announce_rx;
	uint32_t announce_timeouts;
	uint32_t pdelay_lost;
	uint32_t pdelay_multiple;
	uint32_t signaling_rx;
	uint32_t tx_timestamps_lost;

	uint8_t rsync_enabled;
	uint8_t rsync_domain;
	uint16_t r3;
	uint32_t rsync_interval_us;
	uint32_t rsync_sent;

	// layouts 2 and 3: the clockIdentity of each time-aware system from the
	// grandmaster to this one, the grandmaster first and this one last (IEEE
	// 802.1AS-2020 10.3.9.23); none while no grandmaster, or no path to it,
	// is known, and none from a layout 1 block
	uint16_t path_trace_n;
	uint16_t r4;
	uint32_t r5;
	uint64_t path_trace[GPTP_PATH_MAX];
};

_Static_assert(offsetof(struct gptp_status, path_trace_n) == GPTP_SHM_LAYOUT_1_BYTES,
	       "gptp_status: layout 2 appends to layout 1's 136 bytes");
_Static_assert(offsetof(struct gptp_status, path_trace) == 144, "gptp_status: pathTrace at 144");
_Static_assert(sizeof(struct gptp_status) == 648, "gptp_status: PtpGptpStatus layout 3 is 648 bytes");
_Static_assert(GPTP_SHM_LAYOUT_2_BYTES == 144 + 17 * 8, "gptp_status: layout 2 held 17 entries");
_Static_assert(offsetof(struct gptp_status, gm_identity) == 24, "gptp_status: gmIdentity at 24");
_Static_assert(offsetof(struct gptp_status, mean_link_delay_ns) == 48, "gptp_status: meanLinkDelay_ns at 48");
_Static_assert(offsetof(struct gptp_status, sync_rx) == 92, "gptp_status: syncRx at 92");
_Static_assert(offsetof(struct gptp_status, rsync_sent) == 132, "gptp_status: rsyncSent at 132");

// The block in /dev/shm.
struct gptp_shm_block {
	char magic[8];                 // "FLXPTPD\0"
	uint32_t layout;               // GPTP_SHM_LAYOUT, or 1
	uint32_t seq;                  // odd while the writer copies
	uint32_t size;                 // the status's bytes in that layout
	uint32_t steps;                // the PHC's steps: +1 as one begins, +1 once done (odd: in progress)
	struct gptp_status status;
};

_Static_assert(offsetof(struct gptp_shm_block, steps) == 20, "gptp_shm_block: steps at 20");
_Static_assert(offsetof(struct gptp_shm_block, status) == 24, "gptp_shm_block: the status at 24");

struct gptp_shm {
	char name[64];                 // the shm name, without the leading '/'
	const struct gptp_shm_block *block;
	size_t len;
	size_t status_bytes;           // the status's bytes in the block's layout
};

// Remember the name; the block is mapped on the first read that finds it,
// since flexptpd may start after us. 0, or -EINVAL for a name too long.
int gptp_shm_open(struct gptp_shm *g, const char *name);
void gptp_shm_close(struct gptp_shm *g);

// A consistent copy of the status. False while the block does not exist yet,
// has another layout, or the writer kept it busy for every retry. From a
// layout 1 block, path_trace_n is 0, and from a block whose count is past
// what its layout holds too.
bool gptp_shm_read(struct gptp_shm *g, struct gptp_status *out);

// The grandmaster, as the control plane announces it: the GM's identity, or
// ours while there is none (we are then our own time base), as ptp4l reports.
static inline uint64_t gptp_status_grandmaster(const struct gptp_status *s)
{
	return s->gm_identity != 0 ? s->gm_identity : s->own_identity;
}

#endif // MILAN_GPTP_SHM_H
