// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loop_prof.c - milan-mediad -Z: per-pass timing and PMU counters of the loops (loop_prof.h).

#include "loop_prof.h"
#include "loop_prefetch.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <linux/perf_event.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

const char *const prof_ev_name[PROF_EV] = {"cycles", "inst", "L2D-refill", "ld-stall"};

// the events, in prof_ev_name's order: the generic cycles and instructions (CPU_CYCLES 0x11, INST_RETIRED 0x08 on
// arm64), then the Cortex-A53's raw L2D_CACHE_REFILL and LD_DEP_STALL
static const struct {
	uint32_t type;
	uint64_t config;
} EV[PROF_EV] = {
	{PERF_TYPE_HARDWARE, PERF_COUNT_HW_CPU_CYCLES},
	{PERF_TYPE_HARDWARE, PERF_COUNT_HW_INSTRUCTIONS},
	{PERF_TYPE_RAW, 0x17},
	{PERF_TYPE_RAW, 0xe7},
};
#define CALIBRATE_READS 64u
// arm_pmuv3.c's format bits of attr.config1; other PMUs use that field for other things
#define CFG1_LONG 1u            // 64 bits wide: the cycle counter, or two event counters chained
#define CFG1_RDPMC 2u           // read in user space

#if defined(__aarch64__)
static uint64_t counter_hz(void)
{
	uint64_t v;
	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v));
	return v;
}

// The group as user space reads it, under the cycles' page's sequence lock (PMUSERENR_EL0.ER, set by the kernel with
// perf_user_access while the group is on the PMU): the cycle counter, and the lower counter of each pair (loop_prof.h).
// False when the kernel offers no user read now: perf_user_access 0, or the group not on the PMU (index 0). 32 is the
// cycle counter's index there (ARMV8_PMU_CYCLE_IDX + 1).
#define PMU_CYCLE_INDEX 32u
_Static_assert(PROF_EV == 4u, "the cycles and three pairs: counters 0, 2 and 4 below");
static bool counters_read(const struct loop_prof *p, uint64_t *out)
{
	const volatile struct perf_event_mmap_page *pc = p->page;
	if (pc == NULL) {
		return false;
	}
	uint32_t seq;
	do {
		seq = pc->lock;
		atomic_signal_fence(memory_order_seq_cst);
		if (!pc->cap_user_rdpmc || pc->index != PMU_CYCLE_INDEX) {
			return false;
		}
		uint64_t v;
		__asm__ volatile("mrs %0, pmccntr_el0" : "=r"(v));
		out[0] = prof_pmc_count(pc->offset, v, pc->pmc_width);
		__asm__ volatile("mrs %0, pmevcntr0_el0" : "=r"(out[1]));
		__asm__ volatile("mrs %0, pmevcntr2_el0" : "=r"(out[2]));
		__asm__ volatile("mrs %0, pmevcntr4_el0" : "=r"(out[3]));
		atomic_signal_fence(memory_order_seq_cst);
	} while (pc->lock != seq);
	return true;
}
#define USER_READ 1
#else
static uint64_t counter_hz(void)
{
	return 1000000000u;     // prof_ticks: CLOCK_MONOTONIC_RAW in ns
}
static bool counters_read(const struct loop_prof *p, uint64_t *out)
{
	(void)p;
	(void)out;
	return false;
}
#define USER_READ 0
#endif

static void events_close(struct loop_prof *p)
{
	long pg = sysconf(_SC_PAGESIZE);
	if (p->page != NULL) {
		munmap(p->page, (size_t)pg);
		p->page = NULL;
	}
	for (unsigned i = 0; i < PROF_EV; ++i) {
		if (p->fd[i] >= 0) {
			close(p->fd[i]);
			p->fd[i] = -1;
		}
	}
	p->n_ev = 0;
}

// The events as one pinned group on this thread, any CPU, user, kernel and EL2 (exclude_hv 0: a non-VHE kernel counts
// EL2 then, arm_pmuv3.c armv8pmu_set_event_filter), each 64 bits wide, the first with its mmap page for the user read
// (loop_prof.h). 0 or a negative errno.
static int events_open(struct loop_prof *p)
{
	for (unsigned i = 0; i < PROF_EV; ++i) {
		struct perf_event_attr a;
		memset(&a, 0, sizeof a);
		a.size = sizeof a;
		a.type = EV[i].type;
		a.config = EV[i].config;
		a.config1 = CFG1_LONG | (i == 0u ? CFG1_RDPMC : 0u);
		a.read_format = PERF_FORMAT_GROUP;
		a.pinned = i == 0u;
		int fd = (int)syscall(__NR_perf_event_open, &a, 0, -1, i == 0u ? -1 : p->fd[0], PERF_FLAG_FD_CLOEXEC);
		if (fd < 0) {
			int rc = -errno;
			events_close(p);
			return rc;
		}
		p->fd[i] = fd;
	}
	void *m = mmap(NULL, (size_t)sysconf(_SC_PAGESIZE), PROT_READ, MAP_SHARED, p->fd[0], 0);
	if (m == MAP_FAILED) {
		int rc = -errno;
		events_close(p);
		return rc;
	}
	p->page = m;
	p->n_ev = PROF_EV;
	return 0;
}

// one read's cost in ns, over CALIBRATE_READS of them; UINT32_MAX when a read fails
static uint32_t calibrate(struct loop_prof *p)
{
	uint64_t c[PROF_EV];
	uint64_t t = prof_ticks();
	for (unsigned i = 0; i < CALIBRATE_READS; ++i) {
		if (!counters_read(p, c)) {
			return UINT32_MAX;
		}
	}
	int64_t ns = prof_ns(p, prof_ticks() - t) / CALIBRATE_READS;
	return ns > (int64_t)UINT32_MAX - 1 ? UINT32_MAX - 1u : (uint32_t)ns;
}

// a user read on each side of the kernel's own (read() of the group)
struct both {
	uint64_t before[PROF_EV], kernel[PROF_EV], after[PROF_EV];
};
static bool read_both(const struct loop_prof *p, struct both *b)
{
	uint64_t g[1u + PROF_EV];
	if (!counters_read(p, b->before) || read(p->fd[0], g, sizeof g) != (ssize_t)sizeof g || g[0] != PROF_EV ||
	    !counters_read(p, b->after)) {
		return false;
	}
	memcpy(b->kernel, &g[1], sizeof b->kernel);
	return true;
}

// The counters count, and each is the event it is taken for: over a 20 us spin the cycles move, and each event's
// count as the kernel gives it lies between the user reads around the kernel's. 0 or a negative errno.
static int check(const struct loop_prof *p)
{
	struct both a, b;
	if (!read_both(p, &a)) {
		return -EACCES;
	}
	uint64_t until = prof_ticks() + p->hz / 50000u;
	while (prof_ticks() < until) {
	}
	if (!read_both(p, &b)) {
		return -EACCES;
	}
	if (b.kernel[0] <= a.kernel[0]) {
		return -ENODATA;
	}
	for (unsigned i = 0; i < PROF_EV; ++i) {
		uint64_t kernel = b.kernel[i] - a.kernel[i];
		if (kernel < prof_since(i, b.before[i], a.after[i]) || kernel > prof_since(i, b.after[i], a.before[i])) {
			return -ENXIO;
		}
	}
	return 0;
}

void prof_open(struct loop_prof *p)
{
	for (unsigned i = 0; i < PROF_EV; ++i) {
		p->fd[i] = -1;
	}
	p->page = NULL;
	p->hz = counter_hz();
	if (p->hz == 0u) {
		p->hz = 1000000000u;
	}
	p->ns_q32 = (1000000000ull << 32) / p->hz;
	const char *e = getenv("AVB_LOOP_SLOW_US");
	char *end = NULL;
	unsigned long us = e != NULL ? strtoul(e, &end, 10) : 0ul;
	p->slow_us = e != NULL && *e != '\0' && end != NULL && *end == '\0' && us >= 1ul && us <= 100000ul
			     ? (unsigned)us : PROF_SLOW_US;
	e = getenv("AVB_LOOP_PREFETCH");
	p->pf_on = e == NULL || *e == '\0' || strcmp(e, "0") != 0;
	e = getenv("AVB_LOOP_PREFETCH_MIN_US");
	end = NULL;
	us = e != NULL ? strtoul(e, &end, 10) : 0ul;
	p->pf_min_us = e != NULL && *e != '\0' && end != NULL && *end == '\0' && us <= 1000ul ? (unsigned)us : PF_MIN_US;
	p->pf = PROF_PF_OFF;
	p->over_ns[0] = (int64_t)p->slow_us * 1000;
	p->over_ns[1] = 100000;
	p->over_ns[2] = 150000;
	p->np = 0;
	p->t_end = 0;
	p->c0_ok = p->c_end_ok = false;
	p->err = 0;
	p->read_ns = 0;
	e = getenv("AVB_LOOP_PROF");
	p->pmu_on = e == NULL || strcmp(e, "0") != 0;

	int rc = 0;
	if (p->pmu_on) {
		// a host's PMU has other raw events and no user read here: none there
		rc = USER_READ ? events_open(p) : -EOPNOTSUPP;
		if (rc == 0) {
			rc = check(p);
		}
		if (rc == 0) {
			p->read_ns = calibrate(p);
			rc = p->read_ns == UINT32_MAX ? -EIO : 0;
		}
		if (rc != 0) {
			p->err = -rc;
			p->read_ns = 0;
			events_close(p);
		}
	}
	atomic_store_explicit(&p->mode, p->n_ev > 0u ? PROF_RDPMC : PROF_NONE, memory_order_relaxed);
	atomic_store_explicit(&p->ready, true, memory_order_release);
}

void prof_close(struct loop_prof *p)
{
	events_close(p);
}

void prof_begin(struct loop_prof *p)
{
	if (p == NULL) {
		return;
	}
	p->t0 = prof_ticks();
	p->c0_ok = counters_read(p, p->c0);
	p->stamp[0] = prof_ticks();
	p->np = 1;
	p->gptp_ns = p->late_ns = 0;
}

static void bump(_Atomic uint64_t *v, uint64_t by)
{
	atomic_store_explicit(v, atomic_load_explicit(v, memory_order_relaxed) + by, memory_order_relaxed);
}

static uint32_t ticks32(uint64_t t)
{
	return t > UINT32_MAX ? UINT32_MAX : (uint32_t)t;
}

bool prof_pf_due(struct loop_prof *p, int64_t left_ns)
{
	if (p == NULL || !p->pf_on) {
		return false;
	}
	if (left_ns < (int64_t)p->pf_min_us * 1000) {
		p->pf = PROF_PF_SKIPPED;
		bump(&p->pf_skipped, 1u);
		return false;
	}
	return true;
}

void prof_pf_begin(struct loop_prof *p, struct prof_pf *m)
{
	m->t = prof_ticks();
	uint64_t c[PROF_EV];
	m->c_ok = counters_read(p, c);
	m->c = m->c_ok ? c[0] : 0u;
}

void prof_pf_end(struct loop_prof *p, const struct prof_pf *m, unsigned lines)
{
	uint64_t c[PROF_EV];
	p->pf_cycles_ok = m->c_ok && counters_read(p, c);
	p->pf_cycles = p->pf_cycles_ok ? c[0] - m->c : 0u;
	p->pf_ticks = ticks32(prof_ticks() - m->t);
	p->pf_lines = (uint16_t)(lines < UINT16_MAX ? lines : UINT16_MAX);
	p->pf = PROF_PF_DONE;
	bump(&p->pf_done, 1u);
}

void prof_end(struct loop_prof *p)
{
	if (p == NULL) {
		return;
	}
	uint64_t t = prof_ticks();
	uint64_t c[PROF_EV];
	bool ok = counters_read(p, c);
	prof_account(p, t, c, ok);
}

void prof_account(struct loop_prof *p, uint64_t t_end, const uint64_t *c, bool c_ok)
{
	int64_t late = p->late_ns > 0 ? p->late_ns : 0;
	int64_t total = late + prof_ns(p, t_end - p->t0);
	bump(&p->passes, 1u);
	for (unsigned k = 0; k < PROF_OVER; ++k) {
		if (total > p->over_ns[k]) {
			bump(&p->over[k], 1u);
		}
	}
	bool spin_ok = p->c0_ok && p->c_end_ok && p->t_end != 0u;
	if (p->n_ev > 0u && c_ok && p->c_end_ok && p->t_end != 0u) {
		// the core's clock as this thread saw it: its cycles over its time, spin and pass
		bump(&p->cycles, c[0] - p->c_end[0]);
		bump(&p->cycle_ticks, t_end - p->t_end);
	}
	if (total > p->over_ns[0]) {
		uint32_t h = atomic_load_explicit(&p->head, memory_order_relaxed);
		uint32_t tl = atomic_load_explicit(&p->tail, memory_order_acquire);
		if (h - tl >= PROF_RING) {
			bump(&p->drops, 1u);
		} else {
			struct prof_rec *r = &p->ring[h % PROF_RING];
			r->pass = atomic_load_explicit(&p->passes, memory_order_relaxed);
			r->gptp_ns = p->gptp_ns;
			r->late_ns = late;
			uint64_t prev = p->t0;
			unsigned np = p->np < PROF_PHASES ? p->np : PROF_PHASES - 1u;
			for (unsigned i = 0; i < PROF_PHASES; ++i) {
				uint64_t at = i < np ? p->stamp[i] : i == np ? t_end : prev;
				r->phase[i] = ticks32(at - prev);
				prev = at;
			}
			r->spin_ticks = p->t_end != 0u ? ticks32(p->t0 - p->t_end) : 0u;
			r->have = (uint8_t)((p->c0_ok && c_ok ? 1u : 0u) | (spin_ok ? 2u : 0u) |
					    (p->pf == PROF_PF_DONE && p->pf_cycles_ok ? 4u : 0u));
			r->pf = p->pf;
			r->pf_lines = p->pf == PROF_PF_DONE ? p->pf_lines : 0u;
			r->pf_ticks = p->pf == PROF_PF_DONE ? p->pf_ticks : 0u;
			r->pf_cycles = (r->have & 4u) ? p->pf_cycles : 0u;
			for (unsigned i = 0; i < PROF_EV; ++i) {
				r->work[i] = i < p->n_ev && (r->have & 1u) ? prof_since(i, c[i], p->c0[i]) : 0u;
				r->spin[i] = i < p->n_ev && (r->have & 2u) ? prof_since(i, p->c0[i], p->c_end[i]) : 0u;
			}
			atomic_store_explicit(&p->head, h + 1u, memory_order_release);
		}
	}
	p->pf = PROF_PF_OFF;
	p->t_end = t_end;
	p->c_end_ok = c_ok;
	if (c_ok) {
		memcpy(p->c_end, c, sizeof p->c_end[0] * p->n_ev);
	}
}

bool prof_take(struct loop_prof *p, struct prof_rec *r)
{
	uint32_t tl = atomic_load_explicit(&p->tail, memory_order_relaxed);
	uint32_t h = atomic_load_explicit(&p->head, memory_order_acquire);
	if (tl == h) {
		return false;
	}
	*r = p->ring[tl % PROF_RING];
	atomic_store_explicit(&p->tail, tl + 1u, memory_order_release);
	return true;
}

static double us_of(const struct loop_prof *p, uint64_t ticks)
{
	return (double)prof_ns(p, ticks) / 1000.0;
}

// "cycles N (C/us) inst N (IPC x) L2D-refill N ..." for n counters over us microseconds
static size_t counts(const struct loop_prof *p, const uint64_t *v, double us, char *buf, size_t len)
{
	size_t o = 0;
	o += (size_t)snprintf(buf + o, len - o, "cycles %" PRIu64 " (%.0f/us)", v[0], us > 0.0 ? (double)v[0] / us : 0.0);
	if (p->n_ev > 1u && o < len) {
		o += (size_t)snprintf(buf + o, len - o, " inst %" PRIu64 " (IPC %.2f)", v[1],
				      v[0] > 0u ? (double)v[1] / (double)v[0] : 0.0);
	}
	for (unsigned i = 2; i < p->n_ev && o < len; ++i) {
		o += (size_t)snprintf(buf + o, len - o, " %s %" PRIu64, prof_ev_name[i], v[i]);
	}
	return o < len ? o : len - 1u;
}

size_t prof_format(const struct loop_prof *p, const char *loop, const struct prof_rec *r, char *buf, size_t len)
{
	if (len == 0u) {
		return 0;
	}
	uint64_t work = 0;
	for (unsigned i = 0; i < PROF_PHASES; ++i) {
		work += r->phase[i];
	}
	double late = (double)r->late_ns / 1000.0;
	size_t o = 0;
	int64_t s = r->gptp_ns / 1000000000, ns = r->gptp_ns % 1000000000;
	o += (size_t)snprintf(buf + o, len - o, "%s slow pass %" PRIu64 " at gPTP %" PRId64 ".%09" PRId64 ": %.1f us = late %.1f",
			      loop, r->pass, s, ns < 0 ? -ns : ns, late + us_of(p, work), late);
	for (unsigned i = 0; i < PROF_PHASES && o < len; ++i) {
		o += (size_t)snprintf(buf + o, len - o, "%s %s %.1f", i == 0u ? " +" : "",
				      p->names != NULL ? p->names[i] : "phase", us_of(p, r->phase[i]));
	}
	if (o < len) {
		o += (size_t)snprintf(buf + o, len - o, "; work %.1f us: ", us_of(p, work));
	}
	if (o < len) {
		o += (r->have & 1u) ? counts(p, r->work, us_of(p, work), buf + o, len - o)
				    : (size_t)snprintf(buf + o, len - o, "no counts");
	}
	if (o < len) {
		o += (size_t)snprintf(buf + o, len - o, "; spin before %.1f us: ", us_of(p, r->spin_ticks));
	}
	if (o < len) {
		o += (r->have & 2u) ? counts(p, r->spin, us_of(p, r->spin_ticks), buf + o, len - o)
				    : (size_t)snprintf(buf + o, len - o, "no counts");
	}
	// the prefetch in that spin (loop_prefetch.h)
	if (o < len && r->pf == PROF_PF_DONE) {
		o += (size_t)snprintf(buf + o, len - o, "; prefetch in it %.2f us, %u lines", us_of(p, r->pf_ticks),
				      (unsigned)r->pf_lines);
		if (o < len && (r->have & 4u)) {
			o += (size_t)snprintf(buf + o, len - o, ", %" PRIu64 " cycles", r->pf_cycles);
		}
	} else if (o < len && r->pf == PROF_PF_SKIPPED) {
		o += (size_t)snprintf(buf + o, len - o, "; prefetch skipped (under %u us left)", p->pf_min_us);
	}
	return o < len ? o : len - 1u;
}

static size_t cut(int n, size_t len)
{
	return n < 0 ? 0u : (size_t)n < len ? (size_t)n : len - 1u;
}

size_t prof_describe(const struct loop_prof *p, const char *loop, char *buf, size_t len)
{
	if (len == 0u) {
		return 0;
	}
	double us = (double)p->read_ns / 1000.0;
	switch (atomic_load_explicit(&p->mode, memory_order_relaxed)) {
	case PROF_RDPMC:
		return cut(snprintf(buf, len, "%s loop PMU: %s %s %s %s, read in user space (perf_user_access 1), %.2f us a read; "
				    "64 bits wide: no overflow interrupt, no re-arm", loop, prof_ev_name[0], prof_ev_name[1],
				    prof_ev_name[2], prof_ev_name[3], us), len);
	default:
		return cut(snprintf(buf, len, "%s loop PMU: no counters (%s%s): the passes are timed only", loop,
				    !p->pmu_on ? "AVB_LOOP_PROF=0" : p->err != 0 ? strerror(p->err) : "not opened",
				    p->err == EACCES ? "; they need sysctl kernel.perf_user_access=1" : ""), len);
	}
}

size_t prof_settings(const struct loop_prof *p, const char *loop, char *buf, size_t len)
{
	if (len == 0u) {
		return 0;
	}
	size_t o = cut(snprintf(buf, len, "%s loop: passes over %u us go to " PROF_FILE, loop, p->slow_us), len);
	return o + (p->pf_on ? cut(snprintf(buf + o, len - o, "; prefetch on (AVB_LOOP_PREFETCH=1), with %u us or more of the "
					    "spin left", p->pf_min_us), len - o)
			     : cut(snprintf(buf + o, len - o, "; prefetch off (AVB_LOOP_PREFETCH=0)"), len - o));
}

size_t prof_summary(const struct loop_prof *p, const char *loop, const struct prof_sum *s, char *buf, size_t len)
{
	if (len == 0u) {
		return 0;
	}
	size_t o = cut(snprintf(buf, len, "%s prof: %" PRIu64 " passes, over %u us %" PRIu64 ", 100 us %" PRIu64 ", 150 us %" PRIu64,
				loop, s->passes, p->slow_us, s->over[0], s->over[1], s->over[2]), len);
	if (s->cycle_ticks > 0u) {
		o += cut(snprintf(buf + o, len - o, "; %.0f cycles/us", (double)s->cycles / us_of(p, s->cycle_ticks)), len - o);
	}
	if (p->pf_on) {
		o += cut(snprintf(buf + o, len - o, "; prefetch %" PRIu64 " skip %" PRIu64, s->pf_done, s->pf_skipped), len - o);
	}
	o += cut(snprintf(buf + o, len - o, "; other syscalls %" PRIu64, s->syscalls), len - o);
	o += cut(snprintf(buf + o, len - o, "; file +%" PRIu64 " lost %" PRIu64, s->written, s->lost), len - o);
	if (s->file_err != 0) {
		o += cut(snprintf(buf + o, len - o, " (%s)", strerror(s->file_err)), len - o);
	}
	return o;
}

void prof_file_close(struct prof_file *f)
{
	if (f->fd >= 0) {
		close(f->fd);
		f->fd = -1;
	}
}

bool prof_file_line(struct prof_file *f, const char *line)
{
	char b[PROF_LINE + 1u];
	size_t n = strnlen(line, PROF_LINE);
	memcpy(b, line, n);
	b[n++] = '\n';
	if (f->fd >= 0 && f->size + n > f->max) {
		char old[256];
		prof_file_close(f);
		if ((size_t)snprintf(old, sizeof old, "%s.1", f->path) >= sizeof old || rename(f->path, old) != 0) {
			f->err = errno != 0 ? errno : ENAMETOOLONG;
			return false;
		}
	}
	if (f->fd < 0) {
		struct stat st;
		f->fd = open(f->path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
		if (f->fd < 0 || fstat(f->fd, &st) != 0) {
			f->err = errno;
			prof_file_close(f);
			return false;
		}
		f->size = (uint64_t)st.st_size;
	}
	ssize_t w = write(f->fd, b, n);
	f->size += w > 0 ? (uint64_t)w : 0u;
	f->err = w == (ssize_t)n ? 0 : w < 0 ? errno : ENOSPC;
	return f->err == 0;
}
