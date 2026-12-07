/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * obs_lib.h - the Linux side's hardware-free parts: the vetted channel list,
 * region and PRU block setup, the /proc/iomem check, statistics and record
 * formatting, the target power and timer checks. tests/test_collect.c covers
 * them on the host.
 */
#ifndef OBS_LIB_H
#define OBS_LIB_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include "milan_obs.h"

#define OBS_GTC_PHYS 0x00AA0000u   /* GTC CNTCV (CNTReadBase), = CNTVCT_EL0 */
#define OBS_PRU_HZ 250000000u      /* PRUSS core clock, measured on a PocketBeagle 2 */
#define OBS_PRU0_DRAM 0x30040000u
#define OBS_PRU1_DRAM 0x30042000u
#define OBS_M4_DRAM 0x05040000u
#define OBS_PRUSS_SYSCFG 0x30066004u

enum obs_class { OBS_CL_IRQ, OBS_CL_USB, OBS_CL_AUDIO };

/* A register the PRUs may read: only these (a bad PRU load can wedge it). */
struct obs_chan_def {
	const char *name;
	uint8_t pru, cls;
	uint32_t addr, mask, inv;
	const char *what;
	uint32_t pm_base; /* base of the platform device whose runtime PM gates the
			   * target (milan-obs start needs it active); 0: always on */
	uint8_t ppi;      /* the GIC PPI the mask assumes is the arch timer's; 0: none */
};

extern const struct obs_chan_def obs_chans[];
extern const unsigned obs_nchans;
const struct obs_chan_def *obs_chan_find(const char *name);

struct obs_params {
	uint32_t gtc_hz;          /* CNTFRQ_EL0 */
	uint32_t ncpu;
	uint32_t min_us;          /* END records for runs at least this long */
	uint32_t long_us[3];      /* per class: LONG (and trigger) threshold, 0 = none */
	uint32_t run_trigger;     /* LONG records trigger the recorder */
	uint32_t held_ms;         /* RT task holding a core triggers, 0 = off */
	uint32_t page_ms;         /* task page silent this long triggers, 0 = off */
	uint32_t post_ms, cpu_period_us, task_min_us, stale_ms, anchor_us, beat_us;
};
void obs_params_default(struct obs_params *p);

/* Linux's part of the header; zeroes the header and both ring controls. */
void obs_hdr_setup(volatile struct obs_hdr *h, const struct obs_params *p,
		   const struct obs_chan_def *const *ch[2], const unsigned n[2]);
/* A PRU's configuration (block in its data RAM); does not touch cfg_seq. */
void obs_pru_setup(volatile struct obs_prublk *b, unsigned pru, const struct obs_params *p,
		   const struct obs_chan_def *const *ch, unsigned n, uint32_t region_phys);

/* 0 if [base, base+size) is inside a reserved range of /proc/iomem and
 * overlaps no other named range than the M4F's carve-out (no System RAM, no
 * other core's memory); else -1 with the reason in why. */
int obs_iomem_check(FILE *iomem, uint64_t base, uint64_t size, char *why, size_t len);

/* Whether a PRU may read a target behind the platform device at base:
 * 0 if <sysfs>/bus/platform/devices/<base>.* reports runtime_status "active"
 * and power/control "on"; 1 if active but under runtime PM ("auto": it may
 * suspend while sampled); -1 if not active or not found. why says which. */
int obs_pm_check(const char *sysfs, uint32_t base, char *why, size_t len);
/* start's guard for one channel: 1 to sample it, 0 to leave it out, why saying
 * why (or warning, when kept). Left out: a timer channel whose PPI is not the
 * arch timer's (ppi, -1 unknown); a target not active; a target under runtime
 * PM ("auto") unless allow_auto, as it may suspend while sampled. */
int obs_guard(const struct obs_chan_def *c, const char *sysfs, int ppi, int allow_auto, char *why,
	      size_t len);
/* 0 if every start option is in range (the PRU cycle and GTC tick counts it
 * gives fit in 32 bits); else -1 and why names the option. */
int obs_params_check(const struct obs_params *p, char *why, size_t len);

/* A CPU list ("0", "0-1", "0,2-3") as a mask of CPUs 0-31; -1 if malformed. */
int obs_parse_cpus(const char *s, uint32_t *mask);

/* The GIC hwirq of the arch_timer line in /proc/interrupts, -1 if none. */
int obs_arch_timer_hwirq(FILE *interrupts);

/* Upper bound, in PRU cycles, of the q-quantile of a run histogram. */
uint64_t obs_hist_quantile(const volatile uint32_t *hist, uint32_t runs, double q);

/* The M4F's answer to a stop request, from its block once the wait ended:
 * 0 idle (stopped clean); 1 faulted (it stopped writing at the fault, and
 * remoteproc stop resets the core: stopped too; why holds the saved
 * CFSR/BFAR/PC/LR); -1 neither (still running, a bad config, no block). */
int obs_m4_stopped(const volatile struct obs_m4blk *m, char *why, size_t len);

const char *obs_state_name(uint32_t s);
const char *obs_reason_name(uint32_t r);
const char *obs_policy_name(unsigned policy);

/* One recorder record as text; names[src] are the channel names (pru*8+ch). */
void obs_rec_format(char *out, size_t len, const struct obs_rec *r, const char *const names[16],
		    uint64_t ref_gtc, uint32_t gtc_hz);
/* A CLOCK_MONOTONIC_RAW time t_ns (a perf record's) on the GTC, through the
 * pair (raw_ns, cnt) read together; t_ns may be on either side of raw_ns
 * (a record written after the pair was read), and any distance converts
 * without overflow (a plain (raw_ns - t_ns) * hz wraps past 92 s at 200 MHz). */
uint64_t obs_raw_to_gtc(uint64_t t_ns, uint64_t raw_ns, uint64_t cnt, uint32_t hz);
/* A live recorder's records [first, first+n) were copied while the M4F went
 * on writing; its rec_head is now head_now. Returns how many of the oldest
 * copies to drop: record head_now goes (or is going) into the slot of
 * head_now - len, so every index up to that one may have been overwritten. */
uint32_t obs_rec_torn(uint32_t first, uint32_t n, uint32_t head_now, uint32_t len);
/* Region readers. The region is mapped O_SYNC, i.e. as Device memory on
 * arm64, where every access must be aligned to its own size: memcpy's wide
 * or unaligned loads fault (SIGBUS). These copy field by field, comm as four
 * aligned 32-bit loads; nothing else in tools/ may memcpy from the region
 * (tests/test_memops.py keeps the list). */
void obs_rec_get(const volatile struct obs_rec *q, struct obs_rec *out);
void obs_stint_get(const volatile struct obs_stint *v, struct obs_stint *t);
/* The recorder's records, newest back to the first one (not a TASK record,
 * stamped at its switch-in) older than since (0: all held), copied into out
 * (room for OBS_REC_LEN) oldest first. The state is read once; a recorder not
 * frozen then is re-checked after the copy, and the copies the M4F may have
 * overwritten meanwhile are left out. Returns the count; *first is the index
 * of out[0]. */
uint32_t obs_copy_records(const volatile struct obs_hdr *h, const volatile struct obs_rec *rec,
			  struct obs_rec *out, uint32_t *first, uint64_t since);
/* The task page's stint log, oldest first, from one look at its head, less
 * the slots cpustated may have rewritten meanwhile. Returns the count. */
uint32_t obs_copy_stints(const volatile struct obs_cpupage *cp, struct obs_stint out[OBS_STINTS]);
/* 0 when the region's header is this tool's ABI; else -1 and why. */
int obs_hdr_check(const volatile struct obs_hdr *h, char *why, size_t len);
/* One task-page stint as text, in the same time base. */
void obs_stint_format(char *out, size_t len, const struct obs_stint *t, uint64_t ref_gtc,
		      uint32_t gtc_hz);

#endif
