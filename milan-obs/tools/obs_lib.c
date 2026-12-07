/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * obs_lib.c - see obs_lib.h.
 */
#define _POSIX_C_SOURCE 200809L /* strtok_r */
#include <dirent.h>
#include <inttypes.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include "obs_lib.h"

/* AM62x addresses, read and timed on a PocketBeagle 2. GICR ISPENDR0 of cpu
 * k: 0x01890200 + k * 0x20000 (SGI 0-15 and PPI 30 in one register). dwc3 is
 * GIC interrupt 220 (SPI 188): GICD word 6, bit 28. The GIC is always on;
 * DWC3 (USB0, 0x31000000) and McASP0 (0x02B00000) are behind runtime PM. */
#define USB0_DEV 0x31000000u
#define MCASP0_DEV 0x02B00000u
#define GICR_PEND(k) (0x01890200u + (k) * 0x20000u)
#define CPU_CHANS(k)                                                                   \
	{ "cpu" #k ".timer", 0, OBS_CL_IRQ, GICR_PEND(k), 0x40000000u, 0,                  \
	  "arch timer PPI 30 pending on cpu" #k " (IRQs masked or hardirq busy)", 0, 30 },  \
	{ "cpu" #k ".ipi", 0, OBS_CL_IRQ, GICR_PEND(k), 0x0000FFFFu, 0,                    \
	  "an SGI (IPI: reschedule, call function) pending on cpu" #k, 0, 0 }

const struct obs_chan_def obs_chans[] = {
	CPU_CHANS(0), CPU_CHANS(1), CPU_CHANS(2), CPU_CHANS(3),
	{ "usb0.evt", 1, OBS_CL_USB, 0x3100C40Cu, 0x0000FFFCu, 0,
	  "DWC3 events posted and not yet taken by Linux (GEVNTCOUNT0)", USB0_DEV, 0 },
	{ "usb0.irq_pend", 1, OBS_CL_IRQ, 0x01800218u, 1u << 28, 0, "dwc3 interrupt pending (GICD)",
	  0, 0 },
	{ "usb0.irq_act", 1, OBS_CL_IRQ, 0x01800318u, 1u << 28, 0, "dwc3 interrupt active (GICD)",
	  0, 0 },
	{ "mcasp0.xundrn", 1, OBS_CL_AUDIO, 0x02B000C0u, 0x00000001u, 0,
	  "McASP0 XSTAT.XUNDRN set (transmit underrun, until Linux clears it)", MCASP0_DEV, 0 },
	{ "mcasp0.wfifo_empty", 1, OBS_CL_AUDIO, 0x02B01004u, 0x000000FFu, 1,
	  "McASP0 write FIFO empty (WFIFOSTS.WLVL == 0)", MCASP0_DEV, 0 },
};
const unsigned obs_nchans = sizeof obs_chans / sizeof obs_chans[0];

const struct obs_chan_def *obs_chan_find(const char *name)
{
	unsigned i;

	for (i = 0; i < obs_nchans; ++i)
		if (!strcmp(obs_chans[i].name, name))
			return &obs_chans[i];
	return NULL;
}

void obs_params_default(struct obs_params *p)
{
	*p = (struct obs_params){
		.gtc_hz = 200000000u,
		.ncpu = 4,
		.min_us = 10,
		.long_us = { [OBS_CL_IRQ] = 1000, [OBS_CL_USB] = 2000, [OBS_CL_AUDIO] = 0 },
		.run_trigger = 1,
		.held_ms = 50,
		.page_ms = 50,
		.post_ms = 100,
		.cpu_period_us = 1000,
		.task_min_us = 1000,
		.stale_ms = 20,
		.anchor_us = 1000,
		.beat_us = 1000,
	};
}

static uint32_t gcd(uint32_t a, uint32_t b)
{
	while (b) {
		uint32_t t = a % b;

		a = b;
		b = t;
	}
	return a;
}

static uint32_t ticks(const struct obs_params *p, uint64_t us)
{
	uint64_t t = us * p->gtc_hz / 1000000u;

	return t > 0xFFFFFFFFu ? 0xFFFFFFFFu : (uint32_t)t;
}

void obs_hdr_setup(volatile struct obs_hdr *h, const struct obs_params *p,
		   const struct obs_chan_def *const *ch[2], const unsigned n[2])
{
	volatile uint32_t *w = (volatile uint32_t *)h;
	uint32_t g = gcd(p->gtc_hz, OBS_PRU_HZ), mask = 0;
	unsigned i, k;

	for (i = 0; i < sizeof *h / 4; ++i)
		w[i] = 0;
	for (k = 0; k < 2; ++k)
		for (i = 0; i < n[k] && p->run_trigger; ++i)
			if (p->long_us[ch[k][i]->cls])
				mask |= 1u << OBS_SRC(k, i);
	h->version = OBS_VERSION;
	h->size = OBS_REGION_SIZE;
	h->ncpu = p->ncpu;
	h->ring_off[0] = OBS_OFF_RING0;
	h->ring_off[1] = OBS_OFF_RING1;
	h->ring_len = OBS_RING_LEN;
	h->rec_off = OBS_OFF_REC;
	h->rec_len = OBS_REC_LEN;
	h->cpu_off = OBS_OFF_CPU;
	h->cyc_num = p->gtc_hz / g;
	h->cyc_den = OBS_PRU_HZ / g;
	h->trig_mask = mask;
	h->held_ticks = ticks(p, (uint64_t)p->held_ms * 1000u);
	h->post_ticks = ticks(p, (uint64_t)p->post_ms * 1000u);
	h->cpu_period = ticks(p, p->cpu_period_us);
	h->stale_ticks = ticks(p, (uint64_t)p->stale_ms * 1000u);
	h->task_min = ticks(p, p->task_min_us);
	h->beat_ticks = ticks(p, p->beat_us);
	h->page_ticks = ticks(p, (uint64_t)p->page_ms * 1000u);
	h->magic = OBS_HDR_MAGIC; /* last: the M4F checks it */
}

void obs_pru_setup(volatile struct obs_prublk *b, unsigned pru, const struct obs_params *p,
		   const struct obs_chan_def *const *ch, unsigned n, uint32_t region_phys)
{
	uint32_t cyc_us = OBS_PRU_HZ / 1000000u;
	unsigned i;

	b->stop = 0;
	b->clear = 0;
	b->nch = n;
	b->ring_base = region_phys + (pru ? OBS_OFF_RING1 : OBS_OFF_RING0);
	b->ring_mask = OBS_RING_LEN - 1;
	b->ctl = region_phys + OBS_OFF_HDR + (uint32_t)offsetof(struct obs_hdr, ring[pru]);
	b->gtc_addr = OBS_GTC_PHYS;
	b->anchor_cyc = p->anchor_us * cyc_us;
	for (i = 0; i < OBS_PRU_NCH; ++i) {
		volatile struct obs_pruch *c = &b->ch[i];

		if (i >= n) {
			c->addr = c->mask = c->inv = c->min_cyc = c->long_cyc = 0;
			continue;
		}
		c->addr = ch[i]->addr;
		c->mask = ch[i]->mask;
		c->inv = ch[i]->inv;
		c->min_cyc = p->min_us * cyc_us;
		c->long_cyc = p->long_us[ch[i]->cls] * cyc_us;
	}
}

int obs_pm_check(const char *sysfs, uint32_t base, char *why, size_t len)
{
	char dir[256], p[1024], st[32] = "", ctl[32] = "", pre[16];
	struct dirent *e;
	DIR *d;
	FILE *f;

	snprintf(dir, sizeof dir, "%s/bus/platform/devices", sysfs);
	snprintf(pre, sizeof pre, "%x.", base);
	d = opendir(dir);
	if (!d) {
		snprintf(why, len, "%s: not readable", dir);
		return -1;
	}
	while ((e = readdir(d)) && strncmp(e->d_name, pre, strlen(pre)))
		;
	if (!e) {
		closedir(d);
		snprintf(why, len, "no platform device %s*", pre);
		return -1;
	}
	snprintf(p, sizeof p, "%s/%s/power/runtime_status", dir, e->d_name);
	if ((f = fopen(p, "r"))) {
		if (!fgets(st, sizeof st, f))
			st[0] = 0;
		fclose(f);
	}
	snprintf(p, sizeof p, "%s/%s/power/control", dir, e->d_name);
	if ((f = fopen(p, "r"))) {
		if (!fgets(ctl, sizeof ctl, f))
			ctl[0] = 0;
		fclose(f);
	}
	st[strcspn(st, "\n")] = 0;
	ctl[strcspn(ctl, "\n")] = 0;
	snprintf(why, len, "%s runtime_status %s, control %s", e->d_name, *st ? st : "?",
		 *ctl ? ctl : "?");
	closedir(d);
	if (strcmp(st, "active"))
		return -1;
	return strcmp(ctl, "on") ? 1 : 0;
}

int obs_guard(const struct obs_chan_def *c, const char *sysfs, int ppi, int allow_auto, char *why,
	      size_t len)
{
	char pm[200];
	int rc;

	*why = 0;
	if (c->ppi && c->ppi != ppi) {
		snprintf(why, len, "arch_timer is GIC %d, not PPI %u", ppi, c->ppi);
		return 0;
	}
	if (!c->pm_base)
		return 1;
	rc = obs_pm_check(sysfs, c->pm_base, pm, sizeof pm);
	if (rc > 0 && allow_auto) {
		snprintf(why, len, "%s; it may suspend while sampled (--allow-auto)", pm);
		return 1;
	}
	if (rc > 0)
		snprintf(why, len, "%s; it may suspend while sampled (--allow-auto keeps it)", pm);
	else
		snprintf(why, len, "%s", pm);
	return rc == 0;
}

int obs_params_check(const struct obs_params *p, char *why, size_t len)
{
	/* PRU cycles (250 per us) and GTC ticks (200 per us) stay in 32 bits,
	 * with room for the PRU's long + MISS_MARGIN */
	static const struct { const char *name; size_t off; uint32_t max; } b[] = {
		{ "min-us", offsetof(struct obs_params, min_us), 1000000 },
		{ "irq-long-us", offsetof(struct obs_params, long_us[OBS_CL_IRQ]), 10000000 },
		{ "usb-long-us", offsetof(struct obs_params, long_us[OBS_CL_USB]), 10000000 },
		{ "audio-long-us", offsetof(struct obs_params, long_us[OBS_CL_AUDIO]), 10000000 },
		{ "held-ms", offsetof(struct obs_params, held_ms), 20000 },
		{ "page-ms", offsetof(struct obs_params, page_ms), 20000 },
		{ "post-ms", offsetof(struct obs_params, post_ms), 20000 },
		{ "cpu-period-us", offsetof(struct obs_params, cpu_period_us), 1000000 },
	};

	for (size_t i = 0; i < sizeof b / sizeof b[0]; ++i) {
		uint32_t v = *(const uint32_t *)((const char *)p + b[i].off);

		if (v > b[i].max) {
			snprintf(why, len, "--%s %u: at most %u", b[i].name, v, b[i].max);
			return -1;
		}
	}
	if (p->cpu_period_us < 100) {
		snprintf(why, len, "--cpu-period-us %u: at least 100", p->cpu_period_us);
		return -1;
	}
	return 0;
}

int obs_parse_cpus(const char *s, uint32_t *mask)
{
	char *e;

	*mask = 0;
	if (!*s)
		return -1;
	while (*s) {
		unsigned long a = strtoul(s, &e, 10), b = a;

		if (e == s)
			return -1;
		if (*e == '-') {
			s = e + 1;
			b = strtoul(s, &e, 10);
			if (e == s)
				return -1;
		}
		if (b < a || b > 31)
			return -1;
		for (; a <= b; ++a)
			*mask |= 1u << a;
		if (*e == ',' && e[1])
			++e;
		else if (*e)
			return -1;
		s = e;
	}
	return 0;
}

int obs_arch_timer_hwirq(FILE *f)
{
	char line[512];

	while (fgets(line, sizeof line, f)) {
		char *t, *s, *prev = NULL;

		if (!strstr(line, "arch_timer"))
			continue;
		/* "  11:  <counts per cpu>  GICv3  30 Level  arch_timer" */
		for (t = strtok_r(line, " \t\n", &s); t; prev = t, t = strtok_r(NULL, " \t\n", &s))
			if (prev && !strncmp(prev, "GIC", 3) && *t >= '0' && *t <= '9')
				return atoi(t);
	}
	return -1;
}

int obs_iomem_check(FILE *f, uint64_t base, uint64_t size, char *why, size_t len)
{
	char line[256];
	uint64_t end = base + size - 1;
	int inside = 0;

	while (fgets(line, sizeof line, f)) {
		uint64_t a, b;
		char *name = strstr(line, " : ");

		if (!name || sscanf(line, " %" SCNx64 "-%" SCNx64, &a, &b) != 2)
			continue;
		name += 3;
		name[strcspn(name, "\n")] = 0;
		if (a > end || b < base)
			continue;
		if (!strcmp(name, "reserved")) {
			if (a <= base && b >= end)
				inside = 1;
		} else if (!strstr(name, ".m4fss ")) { /* only the M4F's own carve-out */
			snprintf(why, len, "overlaps %" PRIx64 "-%" PRIx64 " %s", a, b, name);
			return -1;
		}
	}
	if (!inside) {
		snprintf(why, len, "not inside one reserved range");
		return -1;
	}
	return 0;
}

uint64_t obs_hist_quantile(const volatile uint32_t *hist, uint32_t runs, double q)
{
	uint64_t need = (uint64_t)(q * runs + 0.999999), acc = 0;
	unsigned b;

	if (!runs)
		return 0;
	for (b = 0; b < OBS_PRU_NBUCKET; ++b) {
		acc += hist[b];
		if (acc >= need)
			return 2ull << b; /* bucket b holds [2^b, 2^(b+1)) */
	}
	return 1ull << 32;
}

int obs_m4_stopped(const volatile struct obs_m4blk *m, char *why, size_t len)
{
	uint32_t st = m->state;

	if (m->magic != OBS_M4_MAGIC) {
		snprintf(why, len, "no M4F block (magic 0x%08" PRIx32 ")", m->magic);
		return -1;
	}
	if (st == OBS_M4_IDLE) {
		snprintf(why, len, "idle");
		return 0;
	}
	if (st == OBS_M4_FAULT) {
		snprintf(why, len,
			 "faulted (%" PRIu32 "): cfsr=0x%08" PRIx32 " bfar=0x%08" PRIx32
			 " pc=0x%08" PRIx32 " lr=0x%08" PRIx32,
			 m->faults, m->fault_cfsr, m->fault_bfar, m->fault_pc, m->fault_lr);
		return 1;
	}
	snprintf(why, len, "state %" PRIu32 " after the stop request", st);
	return -1;
}

const char *obs_state_name(uint32_t s)
{
	static const char *const n[] = { "off", "armed", "post-trigger", "frozen" };

	return s < 4 ? n[s] : "?";
}

const char *obs_reason_name(uint32_t r)
{
	static const char *const n[] = { "none", "linux", "run", "held", "page" };

	return r < 5 ? n[r] : "?";
}

const char *obs_policy_name(unsigned policy)
{
	static const char *const n[] = { "OTHER", "FIFO", "RR", "BATCH", "ISO", "IDLE", "DEADLINE" };

	return policy < 7 ? n[policy] : "?";
}

void obs_rec_format(char *out, size_t len, const struct obs_rec *r, const char *const names[16],
		    uint64_t ref_gtc, uint32_t gtc_hz)
{
	double ms = ((double)(int64_t)(r->gtc - ref_gtc)) * 1e3 / gtc_hz;
	double us = (double)r->arg * 1e6 / gtc_hz;
	const char *nm = names && r->src < 16 && names[r->src] ? names[r->src] : "?";
	char comm[17];

	switch (r->type) {
	case OBS_R_RUN:
	case OBS_R_LONG:
		snprintf(out, len, "%+12.3f ms %-4s %-18s %10.2f us%s value=0x%08x",
			 ms, r->type == OBS_R_RUN ? "run" : "LONG", nm, us,
			 r->type != OBS_R_RUN		? ""
			 : (r->aux & OBS_PF_WASLONG) ? " (ended long)"
			 : (r->aux & OBS_PF_MISSED)  ? " (LONG missed)"
						     : "",
			 r->u.run.value);
		break;
	case OBS_R_TASK:
		memcpy(comm, r->u.comm, 16);
		comm[16] = 0;
		snprintf(out, len, "%+12.3f ms task cpu%-2u tid %-7" PRIu32 " %-16s %s %u (since)",
			 ms, r->src, r->arg, comm, obs_policy_name(r->aux >> 8), r->aux & 0xFFu);
		break;
	case OBS_R_TRIGGER:
		if (r->aux == OBS_TRIG_PAGE)
			snprintf(out, len, "%+12.3f ms TRIGGER page: the publisher did not run for page-ms"
				 " on CPUs 0x%" PRIx32 " (RT work, or runqueue starvation;"
				 " stints name RT work)", ms, r->arg);
		else
			snprintf(out, len, "%+12.3f ms TRIGGER %s src=%u arg=%" PRIu32, ms,
				 obs_reason_name(r->aux), r->src, r->arg);
		break;
	case OBS_R_ARM:
		snprintf(out, len, "%+12.3f ms armed", ms);
		break;
	case OBS_R_DROPS:
		snprintf(out, len, "%+12.3f ms pru%u ring drops now %" PRIu32, ms, r->src, r->arg);
		break;
	case OBS_R_STALE:
		snprintf(out, len, "%+12.3f ms pru%u STALE: no anchor for %.1f us", ms, r->src, us);
		break;
	default:
		snprintf(out, len, "%+12.3f ms type %u ?", ms, r->type);
	}
}

uint64_t obs_raw_to_gtc(uint64_t t_ns, uint64_t raw_ns, uint64_t cnt, uint32_t hz)
{
	uint64_t d = t_ns >= raw_ns ? t_ns - raw_ns : raw_ns - t_ns;
	uint64_t ticks = d / 1000000000u * hz + d % 1000000000u * hz / 1000000000u;

	return t_ns >= raw_ns ? cnt + ticks : cnt - ticks;
}

uint32_t obs_rec_torn(uint32_t first, uint32_t n, uint32_t head_now, uint32_t len)
{
	int32_t skip = (int32_t)(head_now + 1u - len - first); /* indices free-run */

	if (skip <= 0)
		return 0;
	return (uint32_t)skip > n ? n : (uint32_t)skip;
}

void obs_stint_format(char *out, size_t len, const struct obs_stint *t, uint64_t ref_gtc,
		      uint32_t gtc_hz)
{
	double ms = ((double)(int64_t)(t->since - ref_gtc)) * 1e3 / gtc_hz;
	double held = ((double)(int64_t)(t->until - t->since)) * 1e3 / gtc_hz;
	char comm[17];

	memcpy(comm, t->comm, 16);
	comm[16] = 0;
	snprintf(out, len, "%+12.3f ms stint cpu%-2u tid %-7" PRIu32 " %-16s %s %u held %.3f ms",
		 ms, t->cpu, t->tid, comm, t->policy == 0xFF ? "?" : obs_policy_name(t->policy),
		 t->prio, held);
}

void obs_rec_get(const volatile struct obs_rec *q, struct obs_rec *out)
{
	const volatile uint32_t *w = (const volatile uint32_t *)&q->u; /* offset 16 */
	uint32_t c[4];

	out->type = q->type, out->src = q->src, out->aux = q->aux;
	out->arg = q->arg, out->gtc = q->gtc;
	for (unsigned j = 0; j < 4; ++j)
		c[j] = w[j];
	memcpy(&out->u, c, sizeof c); /* both in process memory */
}

void obs_stint_get(const volatile struct obs_stint *v, struct obs_stint *t)
{
	const volatile uint32_t *w = (const volatile uint32_t *)v->comm; /* offset 24 */
	uint32_t c[4];

	t->tid = v->tid, t->cpu = v->cpu, t->policy = v->policy, t->prio = v->prio;
	t->rsvd = 0, t->since = v->since, t->until = v->until;
	for (unsigned j = 0; j < 4; ++j)
		c[j] = w[j];
	memcpy(t->comm, c, sizeof c); /* both in process memory */
}

static void reverse_recs(struct obs_rec *a, uint32_t n)
{
	for (uint32_t i = 0; i < n / 2; ++i) {
		struct obs_rec t = a[i];

		a[i] = a[n - 1 - i];
		a[n - 1 - i] = t;
	}
}

uint32_t obs_copy_records(const volatile struct obs_hdr *h, const volatile struct obs_rec *rec,
			  struct obs_rec *out, uint32_t *first, uint64_t since)
{
	uint32_t st = h->state, len = h->rec_len;
	uint32_t head = st == OBS_ST_FROZEN ? h->frozen_head : h->rec_head;
	uint32_t held, n, s;

	*first = head;
	if (len == 0 || len > OBS_REC_LEN)
		return 0;
	held = head < len ? head : len;
	for (n = 0; n < held;) {
		struct obs_rec *o = &out[n++];

		obs_rec_get(&rec[(head - n) % len], o);
		if (since && o->type != OBS_R_TASK && o->gtc < since)
			break;
	}
	reverse_recs(out, n);
	*first = head - n;
	if (st != OBS_ST_FROZEN) {
		s = obs_rec_torn(*first, n, h->rec_head, len);
		memmove(out, out + s, (n - s) * sizeof *out); /* process memory */
		n -= s;
		*first += s;
	}
	return n;
}

uint32_t obs_copy_stints(const volatile struct obs_cpupage *cp, struct obs_stint out[OBS_STINTS])
{
	uint32_t head = cp->stint_head, first = head > OBS_STINTS ? head - OBS_STINTS : 0;
	uint32_t n = head - first, s;

	for (uint32_t i = 0; i < n; ++i)
		obs_stint_get(&cp->stint[(first + i) % OBS_STINTS], &out[i]);
	s = obs_rec_torn(first, n, cp->stint_head, OBS_STINTS);
	memmove(out, out + s, (n - s) * sizeof *out); /* process memory */
	return n - s;
}

int obs_hdr_check(const volatile struct obs_hdr *h, char *why, size_t len)
{
	if (h->magic != OBS_HDR_MAGIC) {
		snprintf(why, len, "no recorder in the region");
		return -1;
	}
	if (h->version != OBS_VERSION) {
		snprintf(why, len, "the region holds ABI v%" PRIu32 ", this tool reads v%u:"
			 " milan-obs stop, then start", h->version, OBS_VERSION);
		return -1;
	}
	return 0;
}
