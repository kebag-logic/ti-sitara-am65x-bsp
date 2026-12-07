/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * Host test of the M4F collector (fw/m4f/collect.c) and the Linux side's
 * hardware-free parts (tools/obs_lib.c), on a region in RAM: what Linux
 * writes, what the PRUs would write, what the recorder must then hold.
 */
#define _GNU_SOURCE /* fmemopen, mkdtemp */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include "collect.h"
#include "obs_lib.h"

static int fails;
#define CHECK(c)                                                                \
	do {                                                                    \
		if (!(c)) {                                                     \
			fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); \
			fails++;                                                \
		}                                                               \
	} while (0)

static uint8_t *R;
static struct obs_hdr *H;
static struct obs_prurec *RING[2];
static struct obs_rec *REC;
static struct obs_cpupage *CPU;

static uint8_t EP[2]; /* each PRU's anchor epoch, as the PRU keeps it */

/* a record as the PRU writes it: stamped with its current epoch */
static void pru_put(unsigned p, uint32_t w0, uint32_t w1, uint32_t w2, uint32_t w3)
{
	struct obs_prurec *q = &RING[p][H->ring[p].head % OBS_RING_LEN];

	*q = (struct obs_prurec){ w0 | (uint32_t)EP[p] << 24, w1, w2, w3 };
	H->ring[p].head++;
}

/* an ANCHOR starts a new epoch */
static void anchor(unsigned p, uint32_t cyc, uint64_t gtc)
{
	EP[p]++;
	pru_put(p, OBS_PT_ANCHOR, cyc, (uint32_t)gtc, (uint32_t)(gtc >> 32));
}

/* the publisher's look at every core at GTC t */
static void pub_all(uint64_t t)
{
	unsigned k;

	for (k = 0; k < OBS_MAX_CPU; ++k)
		CPU->cpu[k].pub = t;
	CPU->pub = t;
}

static const struct obs_rec *last(unsigned back)
{
	return &REC[(H->rec_head - 1 - back) % OBS_REC_LEN];
}

static unsigned count(uint8_t type)
{
	unsigned i, n = 0, m = H->rec_head < OBS_REC_LEN ? H->rec_head : OBS_REC_LEN;

	for (i = 0; i < m; ++i)
		n += REC[i].type == type;
	return n;
}

static const struct obs_chan_def *C0[8], *C1[8];
static const struct obs_chan_def *const *CH[2] = { C0, C1 };
static unsigned N[2];

static void setup(struct obs_ctx *c, struct obs_params *p, uint64_t now)
{
	memset(R, 0x5A, OBS_REGION_SIZE); /* garbage, as reserved RAM may hold */
	memset(R + OBS_OFF_CPU, 0, 0x1000);
	obs_hdr_setup((volatile struct obs_hdr *)H, p, CH, N);
	memset(c, 0, sizeof *c);
	obs_init(c, R, now);
}

static void test_lib(void)
{
	struct obs_params p;
	struct obs_prublk *b = calloc(1, sizeof *b);
	uint32_t h[OBS_PRU_NBUCKET] = { 0 };
	char why[128];
	FILE *f;

	obs_params_default(&p);
	CHECK(obs_chan_find("cpu3.ipi") && obs_chan_find("cpu3.ipi")->addr == 0x018F0200u);
	CHECK(obs_chan_find("usb0.irq_act")->addr == 0x01800318u);
	CHECK(!obs_chan_find("cpu4.timer"));
	obs_hdr_setup((volatile struct obs_hdr *)H, &p, CH, N);
	CHECK(H->magic == OBS_HDR_MAGIC && H->cyc_num == 4 && H->cyc_den == 5);
	/* IRQ and USB channels can trigger, audio ones (long 0) cannot */
	CHECK(H->trig_mask == (0xFFu | 1u << 8 | 1u << 9 | 1u << 10));
	CHECK(H->held_ticks == 50u * 200000u && H->post_ticks == 100u * 200000u);
	CHECK(H->ring[0].head == 0 && H->ring[1].tail == 0);
	obs_pru_setup(b, 1, &p, C1, N[1], 0x9D800000u);
	CHECK(b->ring_base == 0x9D812000u && b->ring_mask == 4095);
	CHECK(b->ctl == 0x9D800000u + 0xC0 + 16);
	CHECK(b->ch[0].min_cyc == 2500 && b->ch[0].long_cyc == 500000);
	CHECK(b->ch[3].long_cyc == 0 && b->ch[4].inv == 1 && b->ch[5].addr == 0);

	h[2] = 98;
	h[10] = 2;
	CHECK(obs_hist_quantile(h, 100, 0.5) == 8);
	CHECK(obs_hist_quantile(h, 100, 0.98) == 8);
	CHECK(obs_hist_quantile(h, 100, 0.99) == 2048);
	CHECK(obs_hist_quantile(h, 0, 0.99) == 0);

	f = fopen("tests/iomem-sample.txt", "r");
	CHECK(f && obs_iomem_check(f, 0x9D800000u, OBS_REGION_SIZE, why, sizeof why) == 0);
	if (f) {
		rewind(f);
		CHECK(obs_iomem_check(f, 0x9E700000u, 0x100000u, why, sizeof why) == -1);
		CHECK(strstr(why, "System RAM") != NULL);
		rewind(f); /* into the R5F's (Device Manager's) memory */
		CHECK(obs_iomem_check(f, 0x9DA00000u, OBS_REGION_SIZE, why, sizeof why) == -1);
		CHECK(strstr(why, "r5f") != NULL);
		fclose(f);
	}
	free(b);
}

static void test_runs_and_freeze(void)
{
	struct obs_params p;
	struct obs_ctx c;
	uint64_t t = 1000000;
	unsigned i, before;

	obs_params_default(&p);
	setup(&c, &p, t);
	CHECK(H->state == OBS_ST_ARMED && H->rec_head == 1 && REC[0].type == OBS_R_ARM);

	/* a record needs its anchor first */
	pru_put(0, OBS_PT_END | 2 << 8, 5, 5, 0);
	obs_step(&c, t);
	CHECK(H->unsynced[0] == 1 && H->bad_recs == 0 && H->rec_head == 1);

	/* END 2400 cycles after the anchor, 1250 cycles long: GTC 4/5 */
	anchor(0, 100, 5000000);
	pru_put(0, OBS_PT_END | 2 << 8, 2500, 1250, 0x40000000u);
	obs_step(&c, t += 1000);
	CHECK(H->rec_head == 2 && last(0)->type == OBS_R_RUN && last(0)->src == 2);
	CHECK(last(0)->gtc == 5000000 + 1920 - 1000 && last(0)->arg == 1000);
	CHECK(last(0)->u.run.value == 0x40000000u && H->ring[0].tail == 3);

	/* stamped before its anchor (cycle count earlier than the anchor's) */
	pru_put(0, OBS_PT_END | 1 << 8, 50, 25, 0);
	obs_step(&c, t += 1000);
	CHECK(last(0)->gtc == 5000000 - 40 - 20);

	/* PRU1 channel 0: src 8; a LONG on a trigger channel freezes after post */
	anchor(1, 0, 6000000);
	pru_put(1, OBS_PT_LONG | 0 << 8, 250000, 250000, 0x4);
	obs_step(&c, t = 6000000 + 200000);
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_RUN && H->trig_src == 8);
	CHECK(H->trig_gtc == t && H->triggers == 1);
	CHECK(REC[H->trig_index].type == OBS_R_LONG || REC[H->trig_index].type == OBS_R_TRIGGER);
	CHECK(count(OBS_R_TRIGGER) == 1);
	obs_step(&c, t + H->post_ticks - 1);
	CHECK(H->state == OBS_ST_POST);
	obs_step(&c, t + H->post_ticks);
	CHECK(H->state == OBS_ST_FROZEN && H->frozen_head == H->rec_head);

	/* frozen: rings still drained, nothing recorded; triggers only counted */
	before = H->rec_head;
	for (i = 0; i < 10; ++i)
		pru_put(0, OBS_PT_END | 3 << 8, 3000, 2600, 0);
	H->trig_req++;
	obs_step(&c, t + H->post_ticks + 10);
	CHECK(H->rec_head == before && H->frozen_skip == 10 && H->ring[0].tail == H->ring[0].head);
	CHECK(H->triggers == 2 && H->trig_ack == H->trig_req && H->reason == OBS_TRIG_RUN);

	/* re-arm, then a Linux trigger */
	H->rearm_req++;
	obs_step(&c, t + H->post_ticks + 20);
	CHECK(H->state == OBS_ST_ARMED && last(0)->type == OBS_R_ARM && H->rearm_ack == H->rearm_req);
	H->trig_req++;
	obs_step(&c, t + H->post_ticks + 30);
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_LINUX && H->trig_arg == H->trig_req);

	/* LONG on an audio channel (not in trig_mask) is recorded, no trigger */
	H->rearm_req++;
	obs_step(&c, t + H->post_ticks + 40);
	pru_put(1, OBS_PT_LONG | 3 << 8, 250010, 250000, 1);
	obs_step(&c, t + H->post_ticks + 50);
	CHECK(H->state == OBS_ST_ARMED && last(0)->type == OBS_R_LONG && last(0)->src == 11);
}

static void test_drops_stale_wrap(void)
{
	struct obs_params p;
	struct obs_ctx c;
	uint64_t t = 1u << 20;
	unsigned i, steps;

	obs_params_default(&p);
	setup(&c, &p, t);
	anchor(0, 0, t);
	anchor(1, 0, t);
	obs_step(&c, t);
	H->ring[1].drops = 7;
	obs_step(&c, t + 1);
	CHECK(last(0)->type == OBS_R_DROPS && last(0)->src == 1 && last(0)->arg == 7);

	/* an anchor stamped after the step's now is not stale */
	anchor(0, 0, t + 5000);
	obs_step(&c, t + 2);
	CHECK(H->stale[0] == 0 && count(OBS_R_STALE) == 0);
	/* no anchor for stale_ticks: one STALE episode, cleared by the next anchor */
	obs_step(&c, t + 5000 + H->stale_ticks + 1);
	obs_step(&c, t + 5000 + H->stale_ticks + 2);
	CHECK(H->stale[0] == 1 && H->stale[1] == 1 && count(OBS_R_STALE) == 2);
	anchor(0, 0, t + 5000 + H->stale_ticks + 3);
	obs_step(&c, t + 5000 + H->stale_ticks + 4);
	CHECK(c.stale[0] == 0 && c.stale[1] == 1);

	/* more than a batch and across the ring's end, heads free-running */
	H->ring[0].head = H->ring[0].tail = c.tail[0] = 0xFFFFFF00u;
	for (i = 0; i < 3000; ++i)
		pru_put(0, OBS_PT_END | 1 << 8, 10, 3000, i);
	for (steps = 0; H->ring[0].tail != H->ring[0].head && steps < 100; ++steps)
		obs_step(&c, t + 5000 + H->stale_ticks + 5);
	CHECK(steps == (3000 + OBS_DRAIN_BATCH - 1) / OBS_DRAIN_BATCH);
	CHECK(H->max_lag[0] == 3000 && last(0)->u.run.value == 2999);

	/* recorder wraps: the newest OBS_REC_LEN records stay */
	for (i = 0; i < OBS_REC_LEN; ++i) {
		pru_put(0, OBS_PT_END | 1 << 8, 10, 3000, 100000 + i);
		if (H->ring[0].head - H->ring[0].tail == OBS_RING_LEN)
			while (H->ring[0].tail != H->ring[0].head)
				obs_step(&c, t + 5000 + H->stale_ticks + 6);
	}
	while (H->ring[0].tail != H->ring[0].head)
		obs_step(&c, t + 5000 + H->stale_ticks + 6);
	CHECK(H->bad_recs == 0);
	CHECK(last(0)->u.run.value == 100000 + OBS_REC_LEN - 1);
	CHECK(REC[H->rec_head % OBS_REC_LEN].u.run.value == 100000 + 0);
}

static void set_cpu(unsigned k, uint32_t tid, uint8_t pol, uint8_t prio, uint64_t since,
		    const char *comm)
{
	struct obs_cpu *s = &CPU->cpu[k];

	s->seq++;
	s->tid = tid;
	s->policy = pol;
	s->prio = prio;
	s->since = since;
	memset(s->comm, 0, 16);
	strncpy(s->comm, comm, 15);
	s->seq++;
}

static void test_held(void)
{
	struct obs_params p;
	struct obs_ctx c;
	uint64_t t0 = 50000000;
	unsigned k;

	obs_params_default(&p);
	setup(&c, &p, t0);
	CPU->magic = OBS_CPU_MAGIC;
	CPU->ncpu = 4;
	for (k = 0; k < 4; ++k)
		set_cpu(k, 0, 0, 0, t0 - 100, "idle");
	set_cpu(2, 4242, 1, 99, t0, "hog");
	set_cpu(1, 77, 0, 0, t0, "busy-other");
	pub_all(t0);
	obs_step(&c, t0 + 1);
	CHECK(count(OBS_R_TASK) == 0); /* idle never, the others not yet task_min */
	pub_all(t0 + H->task_min);
	obs_step(&c, t0 + H->task_min + H->cpu_period);
	CHECK(count(OBS_R_TASK) == 2);
	obs_step(&c, t0 + H->task_min + 2 * H->cpu_period);
	CHECK(count(OBS_R_TASK) == 2); /* once per stint */

	/* a torn slot (odd seq) is skipped */
	CPU->cpu[3].seq++;
	pub_all(t0 + H->held_ticks);
	obs_step(&c, t0 + H->held_ticks + 2 * H->cpu_period);
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_HELD && H->trig_src == 2);
	CHECK(H->trig_arg == 4242);
	/* the trigger's snapshot names the hog */
	{
		unsigned i, seen = 0;

		for (i = H->trig_index; i != H->rec_head; ++i) {
			const struct obs_rec *r = &REC[i % OBS_REC_LEN];

			if (r->type == OBS_R_TASK && r->src == 2 && r->arg == 4242 &&
			    !strcmp(r->u.comm, "hog") && r->aux == (1 << 8 | 99))
				seen++;
		}
		CHECK(seen == 1);
	}
	/* one trigger per task stint; SCHED_OTHER never */
	H->rearm_req++;
	obs_step(&c, t0 + H->held_ticks + 3 * H->cpu_period);
	obs_step(&c, t0 + H->held_ticks + 5 * H->cpu_period);
	CHECK(H->state == OBS_ST_ARMED && H->triggers == 1);

	/* a publisher silent for held_ticks: no HELD from its old look, but PAGE,
	 * with its CPU mask: something holds its own CPUs; once per silence */
	CPU->cpu[3].seq++;
	set_cpu(0, 5, 2, 10, t0, "rr-task");
	CPU->cpus = 0x1;
	pub_all(t0);
	obs_step(&c, t0 + 2 * H->held_ticks);
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_PAGE && H->trig_arg == 0x1);
	CHECK(H->triggers == 2);
	H->rearm_req++;
	obs_step(&c, t0 + 2 * H->held_ticks + 3 * H->cpu_period);
	CHECK(H->state == OBS_ST_ARMED && H->triggers == 2);
	/* it runs again: the RR task still on cpu0 since t0 is HELD */
	pub_all(t0 + 2 * H->held_ticks + 3 * H->cpu_period);
	obs_step(&c, t0 + 2 * H->held_ticks + 4 * H->cpu_period);
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_HELD && H->trig_src == 0);
	CHECK(H->trig_arg == 5);

	/* a page whose publisher stopped (magic cleared) never triggers */
	H->rearm_req++;
	obs_step(&c, t0 + 2 * H->held_ticks + 5 * H->cpu_period);
	CPU->magic = 0;
	obs_step(&c, t0 + 10 * H->held_ticks);
	CHECK(H->state == OBS_ST_ARMED && H->triggers == 3);
}

/* PAGE has its own threshold (--page-ms), apart from HELD's; 0 turns it off */
static void test_page(void)
{
	struct obs_params p;
	struct obs_ctx c;
	uint64_t t0 = 50000000;
	unsigned k;

	obs_params_default(&p);
	p.page_ms = 200;
	setup(&c, &p, t0);
	CHECK(H->page_ticks == 200u * 200000u && H->held_ticks == 50u * 200000u);
	CPU->magic = OBS_CPU_MAGIC;
	CPU->ncpu = 4;
	CPU->cpus = 0x1;
	for (k = 0; k < 4; ++k)
		set_cpu(k, 0, 0, 0, t0 - 100, "idle");
	pub_all(t0);
	obs_step(&c, t0 + 1);
	obs_step(&c, t0 + 2 * H->held_ticks);
	CHECK(H->state == OBS_ST_ARMED && H->triggers == 0); /* silent past held, not page */
	obs_step(&c, t0 + H->page_ticks + H->cpu_period);
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_PAGE && H->trig_arg == 0x1);

	p.page_ms = 0;
	setup(&c, &p, t0);
	CHECK(H->page_ticks == 0);
	CPU->magic = OBS_CPU_MAGIC;
	pub_all(t0);
	obs_step(&c, t0 + 1);
	obs_step(&c, t0 + 100 * H->held_ticks);
	CHECK(H->state == OBS_ST_ARMED && H->triggers == 0);
}

static void test_missed_and_gap(void)
{
	struct obs_params p;
	struct obs_ctx c;
	uint64_t t = 1000000;
	char out[200];
	const char *names[16] = { 0 };

	obs_params_default(&p);
	setup(&c, &p, t);

	/* anchors 1 ms apart, then 7 ms: the PRU was held up for 6 ms */
	anchor(0, 0, 2000000);
	anchor(0, 0, 2200000);
	anchor(0, 0, 3600000);
	obs_step(&c, t = 3600000);
	CHECK(H->anchor_gap[0] == 1400000 && H->anchor_gap[1] == 0);

	/* an ANCHOR dropped on a full ring: the records of its epoch have no time
	 * base (not mapped through the previous anchor, 1 ms off) and are
	 * counted, not recorded; the next ANCHOR resyncs, and the 2 ms across the
	 * drop is a lost anchor, not a PRU stall */
	EP[0]++;
	{
		uint32_t before = H->rec_head;

		pru_put(0, OBS_PT_END | 2 << 8, 384, 1000, 0);
		obs_step(&c, t += 1000);
		CHECK(H->unsynced[0] == 1 && H->rec_head == before);
	}
	anchor(0, 0, 4000000);
	pru_put(0, OBS_PT_END | 2 << 8, 500, 250, 0);
	obs_step(&c, t = 4000000 + 1000);
	CHECK(H->anchor_lost[0] == 1 && H->anchor_gap[0] == 1400000 && H->unsynced[0] == 1);
	CHECK(last(0)->type == OBS_R_RUN && last(0)->gtc == 4000000 + 400 - 200);

	/* an END past long_cyc that sent no LONG (cpu2.timer, src 4) triggers late */
	pru_put(0, OBS_PT_END | 4 << 8 | OBS_PF_MISSED << 16, 1000, 1467720, 0x40000000u);
	obs_step(&c, t += 1000);
	CHECK(H->missed == 1 && last(1)->type == OBS_R_RUN && (last(1)->aux & OBS_PF_MISSED));
	CHECK(H->state == OBS_ST_POST && H->reason == OBS_TRIG_RUN && H->trig_src == 4);
	CHECK(H->trig_arg == 1467720u / 5 * 4 && count(OBS_R_TRIGGER) == 1);
	obs_rec_format(out, sizeof out, last(1), names, last(1)->gtc, 200000000);
	CHECK(strstr(out, "(LONG missed)") != NULL);

	/* a plain END or one on a channel outside trig_mask (audio, src 11): no trigger */
	H->rearm_req++;
	obs_step(&c, t += 1000);
	anchor(1, 0, t);
	pru_put(1, OBS_PT_END | 3 << 8 | OBS_PF_MISSED << 16, 1000, 600000, 1);
	pru_put(0, OBS_PT_END | 4 << 8, 2000, 600000, 0x40000000u);
	obs_step(&c, t += 1000);
	CHECK(H->missed == 2 && H->state == OBS_ST_ARMED && H->triggers == 1);

	/* its ANCHOR lost: a LONG on a trigger channel (cpu1.timer, src 2) is not
	 * recorded but still triggers, its length needing no time base */
	EP[0]++;
	{
		uint32_t before = H->rec_head, uns = H->unsynced[0];

		pru_put(0, OBS_PT_LONG | 2 << 8, 3000, 250000, 0x40000000u);
		obs_step(&c, t += 1000);
		CHECK(H->unsynced[0] == uns + 1 && H->state == OBS_ST_POST && H->trig_src == 2);
		CHECK(H->trig_arg == 200000 && H->triggers == 2 && H->rec_head == before + 1);
		CHECK(last(0)->type == OBS_R_TRIGGER);
	}
}

/* the heartbeat and loop count reach DDR once per beat, not every step */
static void test_beat(void)
{
	struct obs_params p;
	struct obs_ctx c;
	uint64_t t = 7000000;

	obs_params_default(&p);
	setup(&c, &p, t);
	obs_step(&c, t);
	CHECK(H->m4_gtc == t && H->loops == 1);
	obs_step(&c, t + 4000); /* 20 us later */
	obs_step(&c, t + 8000);
	CHECK(H->m4_gtc == t && H->loops == 1 && c.loops == 3);
	obs_step(&c, t + H->beat_ticks);
	CHECK(H->m4_gtc == t + H->beat_ticks && H->loops == 4);
}

static void put_file(const char *dir, const char *name, const char *text)
{
	char p[512];
	FILE *f;

	snprintf(p, sizeof p, "%s/%s", dir, name);
	f = fopen(p, "w");
	if (f) {
		fputs(text, f);
		fclose(f);
	}
}

static void fake_dev(const char *root, const char *dev, const char *status, const char *control)
{
	char d[512];

	snprintf(d, sizeof d, "%s/bus/platform/devices/%s/power", root, dev);
	for (char *q = d + strlen(root) + 1; (q = strchr(q, '/')); ++q) {
		*q = 0;
		mkdir(d, 0755);
		*q = '/';
	}
	mkdir(d, 0755);
	put_file(d, "runtime_status", status);
	put_file(d, "control", control);
}

/* start's guards: a PRU target behind runtime PM must be active; the timer
 * channel's PPI must be the arch timer's; the publisher's CPU list */
static void test_guards(void)
{
	char root[] = "/tmp/obs-sysfs-XXXXXX", why[256], cmd[64];
	const char *irqs = "           CPU0       CPU1\n"
			   " 11:    5915800  912799593    GICv3  30 Level     arch_timer\n"
			   "IPI0:     40351      24387       Rescheduling interrupts\n";
	uint32_t m;
	FILE *f;

	CHECK(mkdtemp(root) != NULL);
	fake_dev(root, "31000000.usb", "active\n", "on\n");
	fake_dev(root, "2b00000.audio-controller", "suspended\n", "auto\n");
	fake_dev(root, "f900000.dwc3-usb", "active\n", "auto\n");
	CHECK(obs_pm_check(root, 0x31000000u, why, sizeof why) == 0);
	CHECK(obs_pm_check(root, 0x02B00000u, why, sizeof why) == -1 && strstr(why, "suspended"));
	CHECK(obs_pm_check(root, 0x0F900000u, why, sizeof why) == 1 && strstr(why, "auto"));
	CHECK(obs_pm_check(root, 0x12340000u, why, sizeof why) == -1 && strstr(why, "no platform"));
	/* the channel guard: McASP on runtime PM "auto" is dropped unless asked */
	{
		struct obs_chan_def mc = *obs_chan_find("mcasp0.xundrn");

		mc.pm_base = 0x0F900000u; /* the "active", "auto" device */
		CHECK(obs_guard(&mc, root, 30, 0, why, sizeof why) == 0 && strstr(why, "--allow-auto"));
		CHECK(obs_guard(&mc, root, 30, 1, why, sizeof why) == 1 && strstr(why, "auto"));
		mc.pm_base = 0x02B00000u; /* suspended: dropped even when asked */
		CHECK(obs_guard(&mc, root, 30, 1, why, sizeof why) == 0 && strstr(why, "suspended"));
		mc.pm_base = 0x31000000u; /* active, on */
		CHECK(obs_guard(&mc, root, 30, 0, why, sizeof why) == 1);
		CHECK(obs_guard(obs_chan_find("cpu1.timer"), root, 30, 0, why, sizeof why) == 1);
		CHECK(obs_guard(obs_chan_find("cpu1.timer"), root, 27, 0, why, sizeof why) == 0 &&
		      strstr(why, "PPI 30"));
	}
	snprintf(cmd, sizeof cmd, "rm -rf %s", root);
	CHECK(system(cmd) == 0);
	CHECK(obs_chan_find("usb0.evt")->pm_base == 0x31000000u);
	CHECK(obs_chan_find("mcasp0.xundrn")->pm_base == 0x02B00000u);
	CHECK(obs_chan_find("usb0.irq_pend")->pm_base == 0 && obs_chan_find("cpu1.timer")->ppi == 30);

	f = fmemopen((void *)irqs, strlen(irqs), "r");
	CHECK(f && obs_arch_timer_hwirq(f) == 30);
	if (f)
		fclose(f);
	f = fmemopen((void *)"IPI0: 1 2 Rescheduling\n", 23, "r");
	CHECK(f && obs_arch_timer_hwirq(f) == -1);
	if (f)
		fclose(f);

	CHECK(obs_parse_cpus("0", &m) == 0 && m == 0x1);
	CHECK(obs_parse_cpus("0-1", &m) == 0 && m == 0x3);
	CHECK(obs_parse_cpus("0,2-3", &m) == 0 && m == 0xD);
	CHECK(obs_parse_cpus("", &m) == -1 && obs_parse_cpus("1-", &m) == -1);
	CHECK(obs_parse_cpus("3-1", &m) == -1 && obs_parse_cpus("0,", &m) == -1);
	CHECK(obs_parse_cpus("32", &m) == -1 && obs_parse_cpus("x", &m) == -1);
}

static void test_format(void)
{
	struct obs_rec r = { .type = OBS_R_TASK, .src = 2, .aux = 1 << 8 | 99, .arg = 4242, .gtc = 1000 };
	const char *names[16] = { "cpu0.timer" };
	char out[200];

	strcpy(r.u.comm, "hog");
	obs_rec_format(out, sizeof out, &r, names, 1000 + 200000, 200000000);
	CHECK(strstr(out, "-1.000 ms task cpu2") && strstr(out, "hog") && strstr(out, "FIFO 99"));
	r = (struct obs_rec){ .type = OBS_R_RUN, .src = 0, .arg = 2000, .gtc = 1000 };
	obs_rec_format(out, sizeof out, &r, names, 1000, 200000000);
	CHECK(strstr(out, "run  cpu0.timer") && strstr(out, "10.00 us"));
	r = (struct obs_rec){ .type = OBS_R_TRIGGER, .aux = OBS_TRIG_PAGE, .arg = 0x1, .gtc = 1000 };
	obs_rec_format(out, sizeof out, &r, names, 1000, 200000000);
	CHECK(strstr(out, "TRIGGER page") && strstr(out, "CPUs 0x1 (RT work, or runqueue"));
	{
		struct obs_stint t = { .tid = 7019, .cpu = 0, .policy = 1, .prio = 99,
				       .since = 1000, .until = 1000 + 40000000 };

		strcpy(t.comm, "obs-hog");
		obs_stint_format(out, sizeof out, &t, 1000 + 2000000, 200000000);
		CHECK(strstr(out, "-10.000 ms stint cpu0") && strstr(out, "obs-hog") &&
		      strstr(out, "FIFO 99 held 200.000 ms"));
		t.policy = 0xFF;
		obs_stint_format(out, sizeof out, &t, 1000, 200000000);
		CHECK(strstr(out, " ? 99 held") != NULL);
	}
	CHECK(!strcmp(obs_reason_name(OBS_TRIG_PAGE), "page"));
}

/* perf times onto the GTC: either side of the clock pair, any distance */
static void test_raw_to_gtc(void)
{
	const uint64_t raw = 199000000000000ull, cnt = 39800000000000ull;

	CHECK(obs_raw_to_gtc(raw, raw, cnt, 200000000) == cnt);
	CHECK(obs_raw_to_gtc(raw - 10900000, raw, cnt, 200000000) == cnt - 2180000);
	/* written after the pair was read (once logged as ended 92 s early) */
	CHECK(obs_raw_to_gtc(raw + 1000000, raw, cnt, 200000000) == cnt + 200000);
	CHECK(obs_raw_to_gtc(raw - 100000000000ull, raw, cnt, 200000000) == cnt - 20000000000ull);
	CHECK(obs_raw_to_gtc(raw - 1, raw, cnt, 200000000) == cnt); /* 0.2 tick */
}

/* a live dump drops the copies the M4F may have overwritten meanwhile */
static void test_torn(void)
{
	CHECK(obs_rec_torn(0, 100, 100, OBS_REC_LEN) == 0);      /* not wrapped yet */
	CHECK(obs_rec_torn(0, 100, 150, OBS_REC_LEN) == 0);      /* 50 newer, room left */
	CHECK(obs_rec_torn(10, 8, 18, 8) == 1);                  /* 18 goes where 10 was */
	CHECK(obs_rec_torn(10, 8, 20, 8) == 3);
	CHECK(obs_rec_torn(10, 8, 40, 8) == 8);                  /* all of it */
	CHECK(obs_rec_torn(0xFFFFFFFCu, 8, 4, 8) == 1);          /* across the u32 wrap */
}

/* option bounds: a value whose ticks or cycles would wrap 32 bits is refused */
static void test_params(void)
{
	struct obs_params p;
	char why[128];

	obs_params_default(&p);
	CHECK(obs_params_check(&p, why, sizeof why) == 0);
	p.page_ms = 20000;
	CHECK(obs_params_check(&p, why, sizeof why) == 0);
	p.page_ms = 20001;
	CHECK(obs_params_check(&p, why, sizeof why) == -1 && strstr(why, "--page-ms 20001"));
	obs_params_default(&p);
	p.long_us[OBS_CL_USB] = 10000001;
	CHECK(obs_params_check(&p, why, sizeof why) == -1 && strstr(why, "--usb-long-us"));
	obs_params_default(&p);
	p.cpu_period_us = 99;
	CHECK(obs_params_check(&p, why, sizeof why) == -1 && strstr(why, "at least 100"));
	obs_params_default(&p);
	p.min_us = 1000001;
	CHECK(obs_params_check(&p, why, sizeof why) == -1 && strstr(why, "--min-us"));
}

/* the stop decision: idle and faulted are both stopped, anything else not */
static void test_m4_stopped(void)
{
	struct obs_m4blk m = { .magic = OBS_M4_MAGIC, .state = OBS_M4_IDLE };
	char why[160];

	CHECK(obs_m4_stopped(&m, why, sizeof why) == 0);
	m = (struct obs_m4blk){ .magic = OBS_M4_MAGIC, .state = OBS_M4_FAULT, .faults = 1,
				.fault_cfsr = 0x8200, .fault_bfar = 0x9D900000u,
				.fault_pc = 0x1234, .fault_lr = 0x5679 };
	CHECK(obs_m4_stopped(&m, why, sizeof why) == 1 && strstr(why, "cfsr=0x00008200") &&
	      strstr(why, "bfar=0x9d900000") && strstr(why, "pc=0x00001234"));
	m = (struct obs_m4blk){ .magic = OBS_M4_MAGIC, .state = OBS_M4_RUN };
	CHECK(obs_m4_stopped(&m, why, sizeof why) == -1 && strstr(why, "state 1"));
	m.state = OBS_M4_BADCFG;
	CHECK(obs_m4_stopped(&m, why, sizeof why) == -1);
	m = (struct obs_m4blk){ .magic = 0, .state = OBS_M4_IDLE };
	CHECK(obs_m4_stopped(&m, why, sizeof why) == -1 && strstr(why, "no M4F block"));
}

/* the region readers: every field, comm included, in recorder order; the
 * copy stops at the window; torn copies of a live recorder are dropped */
static void test_readers(void)
{
	static struct obs_rec out[OBS_REC_LEN];
	struct obs_stint st[OBS_STINTS], t;
	struct obs_rec q = { .type = OBS_R_TASK, .src = 3, .aux = 0x2A63, .arg = 0xDEADBEEFu,
			     .gtc = 0x0123456789ABCDEFull };
	char why[160];
	uint32_t first, n, i;

	strcpy(q.u.comm, "irq/233-dwc3");
	q.u.comm[15] = 'Z';
	obs_rec_get(&q, &out[0]);
	CHECK(memcmp(&q, &out[0], sizeof q) == 0);
	q = (struct obs_rec){ .type = OBS_R_RUN, .u.run = { 7, { 8, 9, 10 } } };
	obs_rec_get(&q, &out[0]);
	CHECK(memcmp(&q, &out[0], sizeof q) == 0);

	/* the stint log at +576 + 40 i: every slot copied whole, oldest first */
	memset(CPU, 0, sizeof *CPU);
	for (i = 0; i < 20; ++i) {
		struct obs_stint *d = &CPU->stint[i % OBS_STINTS];

		*d = (struct obs_stint){ .tid = 100 + i, .cpu = (uint8_t)(i & 3), .policy = 1,
					 .prio = (uint8_t)i, .since = 1000ull * i,
					 .until = 0x100000000ull + i };
		for (unsigned j = 0; j < 16; ++j) /* all 16 bytes, no NUL */
			d->comm[j] = (char)('a' + (i + j) % 26);
		CPU->stint_head = i + 1;
		if (i == 2) {
			CHECK(obs_copy_stints(CPU, st) == 3 && st[0].tid == 100 && st[2].tid == 102);
			obs_stint_get(&CPU->stint[1], &t);
			CHECK(memcmp(&t, &CPU->stint[1], sizeof t) == 0);
		}
	}
	/* full: the oldest slot is the one cpustated writes next, so it is left out */
	n = obs_copy_stints(CPU, st);
	CHECK(n == OBS_STINTS - 1 && st[0].tid == 105 && st[n - 1].tid == 119);
	CHECK(memcmp(&st[5], &CPU->stint[(5 + 5) % OBS_STINTS], sizeof st[5]) == 0);

	/* records 0..99, gtc 1000 apart; a TASK record carries an older stamp */
	memset(R, 0, sizeof *H);
	H->magic = OBS_HDR_MAGIC;
	H->version = OBS_VERSION;
	H->rec_len = OBS_REC_LEN;
	H->state = OBS_ST_FROZEN;
	for (i = 0; i < 100; ++i)
		REC[i] = (struct obs_rec){ .type = OBS_R_RUN, .arg = i, .gtc = 10000 + 1000ull * i };
	REC[90].type = OBS_R_TASK;
	REC[90].gtc = 5;
	H->rec_head = H->frozen_head = 100;
	n = obs_copy_records(H, REC, out, &first, 0);
	CHECK(n == 100 && first == 0 && out[0].arg == 0 && out[99].arg == 99);
	n = obs_copy_records(H, REC, out, &first, 10000 + 1000 * 80);
	CHECK(n == 21 && first == 79 && out[0].arg == 79 && out[20].arg == 99); /* 79: the one older */
	H->frozen_head = 95; /* frozen: the head at the freeze, not rec_head */
	n = obs_copy_records(H, REC, out, &first, 0);
	CHECK(n == 95 && out[94].arg == 94);

	/* live and wrapped: what the M4F wrote meanwhile is left out */
	H->state = OBS_ST_ARMED;
	H->rec_len = 8;
	H->rec_head = 40;
	n = obs_copy_records(H, REC, out, &first, 0);
	CHECK(n == 7 && first == 33 && out[0].arg == 33 % 8); /* 40 goes where 32 was */
	H->rec_len = OBS_REC_LEN + 1; /* bigger than the copy has room for */
	CHECK(obs_copy_records(H, REC, out, &first, 0) == 0);

	CHECK(obs_hdr_check(H, why, sizeof why) == 0);
	H->version = 2;
	CHECK(obs_hdr_check(H, why, sizeof why) == -1 && strstr(why, "ABI v2"));
	H->magic = 0;
	CHECK(obs_hdr_check(H, why, sizeof why) == -1 && strstr(why, "no recorder"));
}

int main(void)
{
	R = aligned_alloc(4096, OBS_REGION_SIZE);
	H = (struct obs_hdr *)R;
	RING[0] = (struct obs_prurec *)(R + OBS_OFF_RING0);
	RING[1] = (struct obs_prurec *)(R + OBS_OFF_RING1);
	REC = (struct obs_rec *)(R + OBS_OFF_REC);
	CPU = (struct obs_cpupage *)(R + OBS_OFF_CPU);
	for (unsigned i = 0; i < 8; ++i)
		C0[i] = &obs_chans[i];
	for (unsigned i = 0; i < 5; ++i)
		C1[i] = &obs_chans[8 + i];
	N[0] = 8;
	N[1] = 5;
	test_lib();
	test_runs_and_freeze();
	test_drops_stale_wrap();
	test_held();
	test_page();
	test_missed_and_gap();
	test_beat();
	test_guards();
	test_format();
	test_params();
	test_m4_stopped();
	test_readers();
	test_torn();
	test_raw_to_gtc();
	free(R);
	printf("test_collect: %s (%d failures)\n", fails ? "FAIL" : "ok", fails);
	return fails != 0;
}
