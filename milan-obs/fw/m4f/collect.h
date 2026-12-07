/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * collect.h - the M4F collector/recorder, free of hardware access so that
 * tests/test_collect.c runs it on the host against a region in RAM.
 */
#ifndef OBS_COLLECT_H
#define OBS_COLLECT_H

#include <stdint.h>
#include "milan_obs.h"

#define OBS_DRAIN_BATCH 256u /* ring records per ring per step */

struct obs_ctx {
	volatile struct obs_hdr *hdr;
	volatile struct obs_prurec *ring[2];
	volatile struct obs_rec *rec;
	volatile struct obs_cpupage *cpu;
	/* The header's Linux-written configuration, copied at obs_init (Linux
	 * does not change it while the M4F runs): an idle step then reads only
	 * the ring heads, their drop counts and the two request words. */
	uint32_t ncpu, ring_mask, rec_len, cyc_num, cyc_den, trig_mask;
	uint32_t held_ticks, post_ticks, cpu_period, stale_ticks, task_min, beat_ticks, page_ticks;
	/* M4F-written header words, kept here and written through on change */
	uint32_t state, rec_head, triggers, loops, rearm_ack, trig_ack;
	/* per PRU ring */
	uint8_t have_anchor[2], stale[2], epoch[2];
	uint64_t anc_gtc[2];
	uint32_t anc_cyc[2], anchor_gap[2], drops[2], tail[2], max_lag[2], drained[2];
	/* per-core page sampling */
	uint64_t next_cpu, post_end, next_beat, page_fired;
	uint32_t last_tid[OBS_MAX_CPU];
	uint64_t last_since[OBS_MAX_CPU], held_fired[OBS_MAX_CPU];
};

/* Bind to a region whose header Linux has filled in; arms the recorder. */
void obs_init(struct obs_ctx *c, volatile void *region, uint64_t now);
/* One main-loop iteration at GTC time now. */
void obs_step(struct obs_ctx *c, uint64_t now);

#endif
