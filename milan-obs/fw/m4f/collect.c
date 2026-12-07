/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * collect.c - the M4F collector/recorder.
 *
 * Each step drains both PRU rings, puts their records on the GTC (from the
 * ring's ANCHOR of the same epoch), appends them to the flight recorder and
 * acts on triggers. The recorder is a ring that always holds the newest
 * OBS_REC_LEN records. A trigger writes a TRIGGER record and snapshots every
 * core's task; recording goes on for post_ticks, then the recorder is frozen,
 * so it keeps what led up to the trigger, until Linux re-arms it. Triggers:
 *   LINUX  Linux bumped trig_req;
 *   RUN    a LONG record, or an END flagged OBS_PF_MISSED, on a channel in
 *          trig_mask;
 *   HELD   the task page shows an RT task on one core for held_ticks;
 *   PAGE   the task page's publisher has not run for page_ticks: RT work or
 *          runqueue starvation on its own CPUs, which the page cannot show
 *          while it lasts.
 * Rings are drained while frozen, so the PRUs never see a full ring because
 * of it.
 */
#include "collect.h"

/* now - t; negative when t was stamped after now was read */
static int64_t age(uint64_t now, uint64_t t)
{
	return (int64_t)(now - t);
}

static void put(struct obs_ctx *c, const struct obs_rec *r)
{
	volatile struct obs_hdr *h = c->hdr;
	volatile struct obs_rec *d;
	uint32_t i;

	if (c->state == OBS_ST_FROZEN) {
		h->frozen_skip = h->frozen_skip + 1;
		return;
	}
	d = &c->rec[c->rec_head % c->rec_len];
	d->type = r->type;
	d->src = r->src;
	d->aux = r->aux;
	d->arg = r->arg;
	d->gtc = r->gtc;
	for (i = 0; i < sizeof r->u.comm; ++i) /* the whole union */
		d->u.comm[i] = r->u.comm[i];
	h->rec_head = ++c->rec_head; /* after the record: readers trust head */
}

static int read_cpu(volatile struct obs_cpu *s, struct obs_cpu *o)
{
	unsigned tries, i;

	for (tries = 0; tries < 4; ++tries) {
		uint32_t seq = s->seq;

		if (seq & 1u)
			continue;
		o->tid = s->tid;
		o->pid = s->pid;
		o->policy = s->policy;
		o->prio = s->prio;
		o->since = s->since;
		o->pub = s->pub;
		for (i = 0; i < sizeof o->comm; ++i)
			o->comm[i] = s->comm[i];
		if (s->seq == seq)
			return 1;
	}
	return 0;
}

static void put_task(struct obs_ctx *c, unsigned k, const struct obs_cpu *s)
{
	struct obs_rec r = { .type = OBS_R_TASK, .src = (uint8_t)k };
	unsigned i;

	r.aux = (uint16_t)(s->policy << 8 | s->prio);
	r.arg = s->tid;
	r.gtc = s->since;
	for (i = 0; i < sizeof r.u.comm; ++i)
		r.u.comm[i] = s->comm[i];
	put(c, &r);
}

static int cpu_page_ok(struct obs_ctx *c)
{
	return c->cpu->magic == OBS_CPU_MAGIC;
}

static void snapshot_cpus(struct obs_ctx *c)
{
	unsigned k;
	struct obs_cpu s;

	if (!cpu_page_ok(c))
		return;
	for (k = 0; k < c->ncpu && k < OBS_MAX_CPU; ++k)
		if (read_cpu(&c->cpu->cpu[k], &s))
			put_task(c, k, &s);
}

static void trigger(struct obs_ctx *c, uint64_t now, uint32_t reason, uint32_t src, uint32_t arg)
{
	volatile struct obs_hdr *h = c->hdr;
	struct obs_rec r = { .type = OBS_R_TRIGGER };

	h->triggers = ++c->triggers;
	if (c->state != OBS_ST_ARMED)
		return;
	h->state = c->state = OBS_ST_POST;
	h->reason = reason;
	h->trig_src = src;
	h->trig_arg = arg;
	h->trig_gtc = now;
	h->trig_index = c->rec_head;
	r.src = (uint8_t)src;
	r.aux = (uint16_t)reason;
	r.arg = arg;
	r.gtc = now;
	put(c, &r);
	snapshot_cpus(c);
	c->post_end = now + c->post_ticks;
}

static void arm(struct obs_ctx *c, uint64_t now)
{
	volatile struct obs_hdr *h = c->hdr;
	struct obs_rec r = { .type = OBS_R_ARM };
	unsigned k;

	h->state = c->state = OBS_ST_ARMED;
	h->reason = OBS_TRIG_NONE;
	h->trig_src = 0;
	h->trig_arg = 0;
	h->trig_gtc = 0;
	h->frozen_head = 0;
	r.gtc = now;
	put(c, &r);
	c->next_cpu = now; /* re-announce every core's task */
	for (k = 0; k < OBS_MAX_CPU; ++k)
		c->last_tid[k] = 0xFFFFFFFFu;
}

/* x * num / den without a 64-bit division (num, den < 2^16) */
static uint64_t scale(uint32_t x, uint32_t num, uint32_t den)
{
	return (uint64_t)(x / den) * num + (x % den) * num / den;
}

/* PRU cycles to GTC ticks; a record may be stamped before its anchor. */
static uint64_t cyc_at(struct obs_ctx *c, unsigned p, uint32_t cyc)
{
	uint32_t d = cyc - c->anc_cyc[p];

	if (d & 0x80000000u)
		return c->anc_gtc[p] - scale(-d, c->cyc_num, c->cyc_den);
	return c->anc_gtc[p] + scale(d, c->cyc_num, c->cyc_den);
}

static void anchor(struct obs_ctx *c, unsigned p, uint8_t epoch, uint32_t cyc, uint64_t gtc)
{
	volatile struct obs_hdr *h = c->hdr;

	if (c->have_anchor[p]) {
		uint8_t lost = (uint8_t)(epoch - c->epoch[p] - 1u);
		uint64_t gap = gtc - c->anc_gtc[p];

		if (lost) /* the gap spans dropped ANCHORs: no PRU stall to read in it */
			h->anchor_lost[p] = h->anchor_lost[p] + lost;
		else if (gap > c->anchor_gap[p])
			h->anchor_gap[p] = c->anchor_gap[p] = gap > 0xFFFFFFFFu ? 0xFFFFFFFFu : (uint32_t)gap;
	}
	c->anc_gtc[p] = gtc;
	c->anc_cyc[p] = cyc;
	c->epoch[p] = epoch;
	c->have_anchor[p] = 1;
	c->stale[p] = 0;
}

static void ring_record(struct obs_ctx *c, unsigned p, uint64_t now, uint32_t w0, uint32_t w1,
			uint32_t w2, uint32_t w3)
{
	volatile struct obs_hdr *h = c->hdr;
	uint32_t type = OBS_PR_TYPE(w0), flags = OBS_PR_FLAGS(w0), src, arg;
	uint64_t end, dur;
	struct obs_rec r;

	if (type == OBS_PT_ANCHOR) {
		anchor(c, p, (uint8_t)OBS_PR_EPOCH(w0), w1, (uint64_t)w3 << 32 | w2);
		return;
	}
	if (type != OBS_PT_END && type != OBS_PT_LONG) {
		h->bad_recs = h->bad_recs + 1;
		return;
	}
	src = OBS_SRC(p, OBS_PR_CHAN(w0));
	dur = scale(w2, c->cyc_num, c->cyc_den);
	arg = dur > 0xFFFFFFFFu ? 0xFFFFFFFFu : (uint32_t)dur;
	if (type == OBS_PT_END && (flags & OBS_PF_MISSED))
		h->missed = h->missed + 1;
	if (!c->have_anchor[p] || OBS_PR_EPOCH(w0) != c->epoch[p]) {
		/* its ANCHOR was dropped (or none yet): no time base to record it
		 * by, but its duration needs none, and a ring that overflowed is
		 * exactly when a trigger is wanted */
		h->unsynced[p] = h->unsynced[p] + 1;
	} else {
		end = cyc_at(c, p, w1);
		r = (struct obs_rec){ .type = type == OBS_PT_END ? OBS_R_RUN : OBS_R_LONG,
				      .src = src, .aux = (uint16_t)flags };
		r.arg = arg;
		r.gtc = end - dur;
		r.u.run.value = w3;
		put(c, &r);
	}
	/* a missed LONG triggers at its END: late, rather than never */
	if ((type == OBS_PT_LONG || (flags & OBS_PF_MISSED)) && (c->trig_mask >> src & 1u))
		trigger(c, now, OBS_TRIG_RUN, src, arg);
}

static void drain(struct obs_ctx *c, unsigned p, uint64_t now)
{
	volatile struct obs_hdr *h = c->hdr;
	volatile struct obs_ringctl *ctl = &h->ring[p];
	uint32_t head = ctl->head, tail = c->tail[p], lag = head - tail, drops = ctl->drops, n;
	struct obs_rec r;

	if (lag > c->max_lag[p])
		h->max_lag[p] = c->max_lag[p] = lag;
	if (lag > c->ring_mask + 1u) { /* cannot happen with a sane PRU: resync */
		h->bad_recs = h->bad_recs + 1;
		tail = head;
	}
	for (n = 0; tail != head && n < OBS_DRAIN_BATCH; ++n, ++tail) {
		volatile struct obs_prurec *q = &c->ring[p][tail & c->ring_mask];

		ring_record(c, p, now, q->w0, q->w1, q->w2, q->w3);
	}
	if (tail != c->tail[p]) {
		ctl->tail = c->tail[p] = tail;
		h->drained[p] = c->drained[p] += n;
	}
	if (drops != c->drops[p]) {
		c->drops[p] = drops;
		r = (struct obs_rec){ .type = OBS_R_DROPS, .src = (uint8_t)p, .arg = drops, .gtc = now };
		put(c, &r);
	}
	if (c->have_anchor[p] && !c->stale[p] && c->stale_ticks &&
	    age(now, c->anc_gtc[p]) > (int64_t)c->stale_ticks) {
		c->stale[p] = 1;
		h->stale[p] = h->stale[p] + 1;
		r = (struct obs_rec){ .type = OBS_R_STALE, .src = (uint8_t)p, .gtc = now };
		r.arg = (uint32_t)(now - c->anc_gtc[p]);
		put(c, &r);
	}
}

static int rt_policy(unsigned policy)
{
	return policy == 1 || policy == 2 || policy == 6; /* FIFO, RR, DEADLINE */
}

static void sample_cpus(struct obs_ctx *c, uint64_t now)
{
	unsigned k, seen = 0;
	uint64_t pub = 0;
	struct obs_cpu s;

	if (!cpu_page_ok(c))
		return;
	for (k = 0; k < c->ncpu && k < OBS_MAX_CPU; ++k) {
		if (!read_cpu(&c->cpu->cpu[k], &s))
			continue;
		if (!seen++ || age(s.pub, pub) > 0) /* the publisher's newest look */
			pub = s.pub;
		/* a task's stint once it has lasted task_min; the short ones and
		 * idle only in a trigger's snapshot, or the recorder would be all
		 * context switches */
		if (s.tid && (s.tid != c->last_tid[k] || s.since != c->last_since[k]) &&
		    age(now, s.since) >= (int64_t)c->task_min) {
			c->last_tid[k] = s.tid;
			c->last_since[k] = s.since;
			put_task(c, k, &s);
		}
		/* an RT task on the core for held_ticks, by a fresh look */
		if (c->held_ticks && s.tid && rt_policy(s.policy) &&
		    age(now, s.since) >= (int64_t)c->held_ticks &&
		    age(now, s.pub) < (int64_t)c->held_ticks && c->held_fired[k] != s.since) {
			c->held_fired[k] = s.since;
			trigger(c, now, OBS_TRIG_HELD, k, s.tid);
		}
	}
	/* the publisher itself kept off its CPUs for page_ticks */
	if (seen && c->page_ticks && age(now, pub) >= (int64_t)c->page_ticks && c->page_fired != pub) {
		c->page_fired = pub;
		trigger(c, now, OBS_TRIG_PAGE, 0, c->cpu->cpus);
	}
}

void obs_init(struct obs_ctx *c, volatile void *region, uint64_t now)
{
	volatile uint8_t *b = region;
	volatile struct obs_hdr *h = region;
	unsigned p;

	c->hdr = h;
	c->ring[0] = (volatile struct obs_prurec *)(b + h->ring_off[0]);
	c->ring[1] = (volatile struct obs_prurec *)(b + h->ring_off[1]);
	c->rec = (volatile struct obs_rec *)(b + h->rec_off);
	c->cpu = (volatile struct obs_cpupage *)(b + h->cpu_off);
	c->ncpu = h->ncpu;
	c->ring_mask = h->ring_len - 1u;
	c->rec_len = h->rec_len;
	c->cyc_num = h->cyc_num;
	c->cyc_den = h->cyc_den;
	c->trig_mask = h->trig_mask;
	c->held_ticks = h->held_ticks;
	c->post_ticks = h->post_ticks;
	c->cpu_period = h->cpu_period;
	c->stale_ticks = h->stale_ticks;
	c->task_min = h->task_min;
	c->beat_ticks = h->beat_ticks;
	c->page_ticks = h->page_ticks;
	c->rec_head = h->rec_head;
	c->triggers = h->triggers;
	c->loops = h->loops;
	c->next_beat = now;
	c->page_fired = 0;
	for (p = 0; p < 2; ++p) {
		c->have_anchor[p] = 0;
		c->stale[p] = 0;
		c->anchor_gap[p] = h->anchor_gap[p];
		c->drops[p] = h->ring[p].drops;
		c->tail[p] = h->ring[p].tail;
		c->max_lag[p] = h->max_lag[p];
		c->drained[p] = h->drained[p];
	}
	h->trig_ack = c->trig_ack = h->trig_req;
	h->rearm_ack = c->rearm_ack = h->rearm_req;
	arm(c, now);
}

void obs_step(struct obs_ctx *c, uint64_t now)
{
	volatile struct obs_hdr *h = c->hdr;
	uint32_t req;

	drain(c, 0, now);
	drain(c, 1, now);
	req = h->rearm_req;
	if (req != c->rearm_ack) {
		h->rearm_ack = c->rearm_ack = req;
		arm(c, now);
	}
	req = h->trig_req;
	if (req != c->trig_ack) {
		h->trig_ack = c->trig_ack = req;
		trigger(c, now, OBS_TRIG_LINUX, 0, req);
	}
	if (age(now, c->next_cpu) >= 0) {
		c->next_cpu = now + c->cpu_period;
		sample_cpus(c, now);
	}
	if (c->state == OBS_ST_POST && age(now, c->post_end) >= 0) {
		h->frozen_head = c->rec_head;
		h->state = c->state = OBS_ST_FROZEN;
	}
	++c->loops;
	if (age(now, c->next_beat) >= 0) {
		c->next_beat = now + c->beat_ticks;
		h->m4_gtc = now;
		h->loops = c->loops;
	}
}
