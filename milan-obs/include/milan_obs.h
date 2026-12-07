/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * milan_obs.h - shared memory ABI of the PocketBeagle 2 outside observer.
 *
 * Three writers share one no-map DDR region (default: the top 2 MiB of the
 * M4F carve-out, 0x9D800000) and each PRU's own data RAM:
 *
 *   PRU0, PRU1  sample a vetted list of SoC registers, write 16-byte END/LONG/
 *               ANCHOR records into their own ring in the region
 *               (fw/pru/obs_pru.S);
 *   M4F         drains both rings, converts PRU cycles to GTC ticks, keeps the
 *               flight recorder and freezes it on a trigger (fw/m4f/);
 *   Linux       configures, optionally publishes the per-core task page, and
 *               reads/dumps (tools/milan-obs.c).
 *
 * Every time is in GTC ticks (200 MHz), the counter behind CNTVCT_EL0 and so
 * behind Linux's CLOCK_MONOTONIC_RAW and CLOCK_MONOTONIC. Every word has
 * exactly one writer, named in the comment. All views are uncached (PRU and M4F have no
 * data cache; Linux maps /dev/mem O_SYNC), so no cache maintenance is needed.
 *
 * Offsets are part of the ABI: obs_pru.S mirrors the PRU block ones and
 * tests/test_abi.py checks both against this file.
 */
#ifndef MILAN_OBS_H
#define MILAN_OBS_H

#include <stdint.h>

#define OBS_VERSION 3u

/* ---- the DDR region --------------------------------------------------- */

#define OBS_REGION_PHYS_DEFAULT 0x9D800000u
#define OBS_REGION_SIZE         0x00200000u

#define OBS_OFF_HDR     0x000000u /* struct obs_hdr          4 KiB */
#define OBS_OFF_CPU     0x001000u /* struct obs_cpupage      4 KiB */
#define OBS_OFF_RING0   0x002000u /* PRU0 ring, 4096 x 16 B 64 KiB */
#define OBS_OFF_RING1   0x012000u /* PRU1 ring              64 KiB */
#define OBS_OFF_REC     0x100000u /* recorder, 32768 x 32 B  1 MiB */
#define OBS_RING_LEN    4096u
#define OBS_REC_LEN     32768u

#define OBS_HDR_MAGIC 0x5253424Fu /* "OBSR" */

/* PRU ring control, in the header. head/drops: PRU; tail: M4F. */
struct obs_ringctl {
	uint32_t head;  /* records written, free-running (PRU) */
	uint32_t drops; /* records dropped on a full ring (PRU) */
	uint32_t tail;  /* records consumed, free-running (M4F) */
	uint32_t rsvd;
};

enum obs_state { OBS_ST_OFF = 0, OBS_ST_ARMED = 1, OBS_ST_POST = 2, OBS_ST_FROZEN = 3 };

enum obs_reason {
	OBS_TRIG_NONE = 0,
	OBS_TRIG_LINUX = 1, /* Linux bumped trig_req */
	OBS_TRIG_RUN = 2,   /* a channel's condition held past its long threshold */
	OBS_TRIG_HELD = 3,  /* an RT task held a core past held_ticks */
	OBS_TRIG_PAGE = 4,  /* the task page's publisher did not run for page_ticks:
			     * RT work or runqueue starvation on its CPUs (arg:
			     * their mask) */
};

struct obs_hdr {
	/* written by Linux before the M4F starts */
	uint32_t magic, version, size, ncpu;              /* 0x00 */
	uint32_t ring_off[2], ring_len, rec_off;          /* 0x10 */
	uint32_t rec_len, cpu_off, cyc_num, cyc_den;      /* 0x20 PRU cycles -> GTC: x num/den */
	uint32_t trig_mask;    /* 0x30 bit (src) set: a LONG (or MISSED END) on src triggers */
	uint32_t held_ticks;   /* 0x34 RT task held a core this long triggers, 0 off */
	uint32_t post_ticks;   /* 0x38 recording after a trigger, then frozen */
	uint32_t cpu_period;   /* 0x3C per-core page sample period, ticks */
	uint32_t stale_ticks;  /* 0x40 PRU without an anchor this long is stale */
	uint32_t task_min;     /* 0x44 TASK record once a task has held its core this long */
	uint32_t beat_ticks;   /* 0x48 m4_gtc/loops written this often (0: every step) */
	uint32_t page_ticks;   /* 0x4C task page silent this long triggers PAGE, 0 off */
	/* Linux -> M4F requests: Linux increments, M4F copies into *_ack */
	uint32_t trig_req, trig_ack, rearm_req, rearm_ack; /* 0x50 */
	/* written by the M4F */
	uint32_t state, reason, trig_src, trig_arg;        /* 0x60 */
	uint64_t trig_gtc;     /* 0x70 */
	uint32_t trig_index;   /* 0x78 recorder index of the TRIGGER record */
	uint32_t frozen_head;  /* 0x7C rec_head at freeze */
	uint32_t rec_head;     /* 0x80 recorder records written, free-running */
	uint32_t triggers;     /* 0x84 triggers seen (incl. while not armed) */
	uint32_t loops;        /* 0x88 M4F main-loop iterations */
	uint32_t bad_recs;     /* 0x8C ring records of unknown type */
	uint64_t m4_gtc;       /* 0x90 M4F heartbeat */
	uint32_t drained[2];   /* 0x98 records taken from each ring */
	uint32_t frozen_skip;  /* 0xA0 records drained but not recorded (frozen) */
	uint32_t stale[2];     /* 0xA4 PRU stale episodes */
	uint32_t max_lag[2];   /* 0xAC largest head - tail seen per ring */
	uint32_t anchor_gap[2]; /* 0xB4 largest GTC interval between a PRU's anchors:
				 * the anchor period plus the longest PRU stall */
	uint32_t missed;       /* 0xBC runs past their long threshold that no sweep saw
				 * open there (OBS_PF_MISSED), both rings */
	struct obs_ringctl ring[2]; /* 0xC0 */
	uint32_t unsynced[2];  /* 0xE0 (M4F) records of an anchor epoch whose ANCHOR was
				* dropped: their time is unknown, not recorded */
	uint32_t anchor_lost[2]; /* 0xE8 (M4F) ANCHORs missing between two received */
};

/* ---- PRU ring record (16 B) ------------------------------------------ */

enum obs_pru_type {
	OBS_PT_END = 1,    /* condition went false: w1 now_cyc, w2 dur_cyc, w3 value at start */
	OBS_PT_LONG = 2,   /* condition still true past long_cyc: same fields, dur so far */
	OBS_PT_ANCHOR = 3, /* w1 cyc (counter restarted just before), w2/w3 GTC lo/hi */
};
#define OBS_PF_WASLONG 0x1u /* END of a run that already sent LONG */
#define OBS_PF_MISSED 0x2u  /* END of a run past long_cyc + OBS_PRU_MISS_MARGIN that sent no
			     * LONG: no sweep ran while it crossed (the PRU was held up) */
#define OBS_PRU_MISS_MARGIN 2000u /* PRU cycles (8 us): a closing sweep sees up to one
				   * sweep past the true end, so two sweeps of slack */

/* w0: type | chan << 8 | flags << 16 | epoch << 24. The epoch counts the PRU's
 * ANCHORs (mod 256): a record belongs to the ANCHOR of the same epoch, so one
 * that follows a dropped ANCHOR is known to be unsynced instead of being
 * mapped through the previous one (1 ms off). */
struct obs_prurec {
	uint32_t w0;
	uint32_t w1, w2, w3;
};
#define OBS_PR_TYPE(w0)  ((w0) & 0xFFu)
#define OBS_PR_CHAN(w0)  (((w0) >> 8) & 0x7u)
#define OBS_PR_FLAGS(w0) (((w0) >> 16) & 0xFFu)
#define OBS_PR_EPOCH(w0) ((w0) >> 24)

/* ---- recorder record (32 B) ------------------------------------------- */

enum obs_rec_type {
	OBS_R_RUN = 1,     /* src chan; gtc start; arg dur ticks; u.run.value */
	OBS_R_LONG = 2,    /* src chan; gtc start; arg dur ticks so far */
	OBS_R_TASK = 3,    /* src cpu; gtc since; arg tid; aux policy<<8|prio; u.comm */
	OBS_R_TRIGGER = 4, /* src reason-specific; aux reason; arg reason arg */
	OBS_R_ARM = 5,     /* recorder (re)armed */
	OBS_R_DROPS = 6,   /* src pru; arg total drops now */
	OBS_R_STALE = 7,   /* src pru; arg ticks since its last anchor */
};
#define OBS_SRC(pru, ch) ((uint8_t)(((pru) << 3) | (ch)))

struct obs_rec {
	uint8_t type, src;
	uint16_t aux;
	uint32_t arg;
	uint64_t gtc;
	union {
		struct { uint32_t value, rsvd[3]; } run;
		char comm[16];
	} u;
};

/* ---- per-core page (written by Linux: milan-obs cpustated) ------------- */

#define OBS_CPU_MAGIC 0x55504342u /* "BCPU" */
#define OBS_MAX_CPU 8u

struct obs_cpu {
	uint32_t seq;       /* odd while the slot is written */
	uint32_t tid, pid;  /* task on the core; tid 0 = idle */
	uint8_t policy, prio, cpu, rsvd;
	uint64_t since;     /* GTC when it was switched in */
	uint64_t pub;       /* GTC of the publisher's last look at this core */
	char comm[16];
	uint32_t switches;  /* switches seen on the core */
	uint32_t lost;      /* perf records lost on the core */
	uint32_t rsvd2[2];
};

/* A finished stint of an RT (or by then unknown) task of at least the
 * publisher's stint threshold, logged once the publisher sees its end: the
 * publisher cannot run while its own CPUs are held, so this names, after
 * the fact, what the page could not show at the time. */
struct obs_stint {
	uint32_t tid;
	uint8_t cpu, policy, prio, rsvd; /* policy 0xFF: the task was gone */
	uint64_t since, until;           /* GTC */
	char comm[16];
};
#define OBS_STINTS 16u

struct obs_cpupage {
	uint32_t magic, ncpu, pid, period_us; /* publisher pid, poll period */
	uint64_t pub;                         /* publisher heartbeat (GTC) */
	uint32_t cpus;                        /* the publisher's CPU mask */
	uint32_t stint_min_us;                /* stints logged from this long */
	uint32_t stint_head;                  /* stints logged, free-running */
	uint32_t rsvd[7];
	struct obs_cpu cpu[OBS_MAX_CPU];      /* at +64 */
	struct obs_stint stint[OBS_STINTS];   /* at +576, [stint_head % OBS_STINTS] next */
};

/* ---- PRU data-RAM block (PRU-local 0x0; PRU0 0x30040000, PRU1 0x30042000) */

#define OBS_PRU_MAGIC0 0x3050424Fu /* "OBP0" */
#define OBS_PRU_MAGIC1 0x3150424Fu /* "OBP1" */
#define OBS_PRU_NCH 8u
#define OBS_PRU_NBUCKET 32u

struct obs_pruch {
	/* config (Linux) */
	uint32_t addr, mask, inv, min_cyc; /* cond = ((*addr & mask) != 0) ^ inv */
	uint32_t long_cyc, rsvd[3];        /* 0 = never LONG */
	/* run state (PRU) */
	uint32_t open, start, value, longsent;
	/* statistics since start (PRU) */
	uint32_t runs, max, sum_lo, sum_hi;
};

struct obs_prublk {
	uint32_t magic, cfg_seq, run_seq, stop;     /* 0x00 cfg_seq/stop: Linux */
	uint32_t nch, ring_base, ring_mask, ctl;    /* 0x10 Linux: phys of ring, of its obs_ringctl */
	uint32_t gtc_addr, anchor_cyc, sweeps, anchors; /* 0x20 sweeps/anchors: PRU */
	uint32_t state, head, drops, syscfg;        /* 0x30 PRU (state 1 = running) */
	uint32_t gtc_lo, gtc_hi;                    /* 0x40 PRU: last anchor */
	uint32_t clear;      /* 0x48 Linux sets 1: the PRU zeroes statistics, then this */
	uint32_t rsvd4c[45];
	struct obs_pruch ch[OBS_PRU_NCH];           /* 0x100 */
	uint32_t rsvd300[64];                       /* 0x300 */
	uint32_t hist[OBS_PRU_NCH][OBS_PRU_NBUCKET]; /* 0x400 runs by bit length of dur_cyc */
};

/* ---- M4F command block (M4 DRAM 0x30000; A53 0x05040000) -------------- */

#define OBS_M4_MAGIC 0x344D424Fu /* "OBM4" */

enum obs_m4_state { OBS_M4_IDLE = 0, OBS_M4_RUN = 1, OBS_M4_BADCFG = 2, OBS_M4_FAULT = 3 };

struct obs_m4blk {
	uint32_t magic, cfg_seq, run_seq, stop; /* cfg_seq/stop: Linux; others M4F */
	uint32_t region_phys, gtc_phys, state, faults;
	uint32_t fault_cfsr, fault_bfar, fault_pc, fault_lr; /* the first fault (M4F) */
};

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(struct obs_hdr) <= 0x1000, "hdr");
_Static_assert(__builtin_offsetof(struct obs_hdr, ring) == 0xC0, "hdr ring");
_Static_assert(__builtin_offsetof(struct obs_hdr, trig_req) == 0x50, "hdr req");
_Static_assert(__builtin_offsetof(struct obs_hdr, m4_gtc) == 0x90, "hdr m4");
_Static_assert(__builtin_offsetof(struct obs_hdr, unsynced) == 0xE0, "hdr unsynced");
_Static_assert(sizeof(struct obs_rec) == 32, "rec");
_Static_assert(sizeof(struct obs_prurec) == 16, "prurec");
_Static_assert(sizeof(struct obs_cpu) == 64, "cpu");
_Static_assert(__builtin_offsetof(struct obs_cpupage, cpu) == 64, "cpupage");
_Static_assert(sizeof(struct obs_stint) == 40, "stint");
_Static_assert(sizeof(struct obs_cpupage) <= 0x1000, "cpupage size");
_Static_assert(sizeof(struct obs_pruch) == 64, "pruch");
_Static_assert(__builtin_offsetof(struct obs_prublk, ch) == 0x100, "prublk ch");
_Static_assert(__builtin_offsetof(struct obs_prublk, hist) == 0x400, "prublk hist");
_Static_assert(sizeof(struct obs_prublk) == 0x800, "prublk");
_Static_assert(OBS_OFF_RING1 + OBS_RING_LEN * 16 <= OBS_OFF_REC, "rings");
_Static_assert(OBS_OFF_REC + OBS_REC_LEN * 32 <= OBS_REGION_SIZE, "recorder");
#endif

#endif /* MILAN_OBS_H */
