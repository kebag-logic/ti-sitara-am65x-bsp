/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * milan-obs - Linux side of the PocketBeagle 2 outside observer.
 *
 *   milan-obs start [options]   load PRU0, PRU1 and the M4F through remoteproc
 *                               and start sampling and recording
 *   milan-obs stop              stop them (a faulted M4F is reported, and stopped);
 *                               remoteproc and firmware path as found
 *   milan-obs summary           one line per item, for avb-trace
 *   milan-obs dump [-w S] [-a]  the flight recorder: the S seconds before the
 *                               trigger and after it (-a: all records)
 *   milan-obs trigger | rearm   freeze the recorder now | arm it again
 *   milan-obs cpustated [-p US] [-c CPUS] [-l MS]
 *                               publish the task on each core (foreground),
 *                               every US, running on CPUS; log RT stints of MS+
 *   milan-obs tasks             the task page as published
 *   milan-obs channels          the vetted channel list
 *
 * start options: --pru0 a,b,.. --pru1 a,b,.. (channel names; empty: that PRU
 *   stays offline), --min-us N, --irq-long-us N, --usb-long-us N,
 *   --audio-long-us N, --no-run-trigger, --held-ms N, --page-ms N (0: no
 *   PAGE trigger), --post-ms N, --cpu-period-us N, --allow-auto. start leaves
 *   out a channel whose target is behind runtime PM and not active, or under
 *   runtime PM at all ("auto") unless --allow-auto, or whose timer PPI is not
 *   the arch timer's. Out-of-range options are refused.
 *
 * No kernel driver: the region is no-map reserved memory outside System RAM,
 * which STRICT_DEVMEM lets root map through /dev/mem; O_SYNC makes the mapping
 * uncached, coherent with the PRUs' and the M4F's writes. Neither PB2 kernel
 * has UIO; a UIO node would add only a device-file permission model.
 *
 * Environment: MILAN_OBS_FW_DIR (firmware directory, set as firmware_class
 * path for the run; default: names under /lib/firmware/milan-obs/),
 * MILAN_OBS_RUN (state directory, default /run/milan-obs); for host tests
 * MILAN_OBS_IOMEM, MILAN_OBS_INTERRUPTS, MILAN_OBS_SYSFS.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <inttypes.h>
#include <linux/perf_event.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include "obs_lib.h"

#define RP_M4 "5000000.m4fss"
#define RP_PRU0 "30074000.pru"
#define RP_PRU1 "30078000.pru"
#define FWPATH "/sys/module/firmware_class/parameters/path"
#define DT_REGION "/proc/device-tree/reserved-memory/milan-obs@9d800000/reg"

static const char *run_dir(void)
{
	const char *d = getenv("MILAN_OBS_RUN");

	return d && *d ? d : "/run/milan-obs";
}

static int (*on_die)(int quiet); /* set while start can be rolled back */

static void die(const char *fmt, ...) __attribute__((noreturn, format(printf, 1, 2)));
static void die(const char *fmt, ...)
{
	int (*undo)(int) = on_die;
	va_list ap;

	va_start(ap, fmt);
	fputs("milan-obs: ", stderr);
	vfprintf(stderr, fmt, ap);
	fputc('\n', stderr);
	va_end(ap);
	on_die = NULL;
	if (undo && undo(1) == 0)
		fputs("milan-obs: start rolled back, remoteproc and firmware path as found\n", stderr);
	exit(1);
}

/* ---- /dev/mem --------------------------------------------------------- */

static void *map_phys(uint64_t phys, size_t len)
{
	static int fd = -1;
	uint64_t pg = phys & ~0xFFFull;
	char *p;

	if (fd < 0 && (fd = open("/dev/mem", O_RDWR | O_SYNC | O_CLOEXEC)) < 0)
		die("/dev/mem: %s", strerror(errno));
	p = mmap(NULL, len + (phys - pg), PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)pg);
	if (p == MAP_FAILED)
		die("mmap 0x%" PRIx64 ": %s", phys, strerror(errno));
	return p + (phys - pg);
}

static uint32_t peek(uint32_t phys)
{
	return *(volatile uint32_t *)map_phys(phys, 4);
}

static void poke(uint32_t phys, uint32_t v)
{
	*(volatile uint32_t *)map_phys(phys, 4) = v;
}

static uint64_t cntvct(void)
{
#ifdef __aarch64__
	uint64_t v;

	__asm__ volatile("isb; mrs %0, cntvct_el0" : "=r"(v)::"memory");
	return v;
#else
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
	return (uint64_t)ts.tv_sec * 200000000u + (uint64_t)ts.tv_nsec / 5u;
#endif
}

static uint32_t cntfrq(void)
{
#ifdef __aarch64__
	uint64_t v;

	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v));
	return (uint32_t)v;
#else
	return 200000000u;
#endif
}

static double mono_s(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void msleep(unsigned ms)
{
	struct timespec ts = { ms / 1000, (long)(ms % 1000) * 1000000L };

	nanosleep(&ts, NULL);
}

#define BARRIER() __atomic_thread_fence(__ATOMIC_SEQ_CST)

/* ---- the region ------------------------------------------------------- */

static uint32_t region_phys(void)
{
	uint8_t reg[16];
	char why[128];
	uint32_t base = OBS_REGION_PHYS_DEFAULT;
	FILE *f = fopen(DT_REGION, "rb");

	if (f) { /* the overlay's own reserved-memory node */
		if (fread(reg, 1, 16, f) == 16)
			base = (uint32_t)reg[4] << 24 | reg[5] << 16 | reg[6] << 8 | reg[7];
		fclose(f);
	}
	f = fopen(getenv("MILAN_OBS_IOMEM") ? getenv("MILAN_OBS_IOMEM") : "/proc/iomem", "r");
	if (!f)
		die("/proc/iomem: %s", strerror(errno));
	if (obs_iomem_check(f, base, OBS_REGION_SIZE, why, sizeof why))
		die("region 0x%08x: %s; refusing to use it", base, why);
	fclose(f);
	return base;
}

static volatile uint8_t *region(uint32_t *phys)
{
	uint32_t p = region_phys();

	if (phys)
		*phys = p;
	return map_phys(p, OBS_REGION_SIZE);
}

/* ---- state files ------------------------------------------------------ */

static void path(char *out, size_t len, const char *name)
{
	snprintf(out, len, "%s/%s", run_dir(), name);
}

static int read_file(const char *p, char *buf, size_t len)
{
	FILE *f = fopen(p, "r");
	size_t n;

	if (!f)
		return -1;
	n = fread(buf, 1, len - 1, f);
	fclose(f);
	buf[n] = 0;
	while (n && (buf[n - 1] == '\n' || buf[n - 1] == ' '))
		buf[--n] = 0;
	return 0;
}

static int write_file(const char *p, const char *s)
{
	int fd = open(p, O_WRONLY | O_CLOEXEC), rc = 0;

	if (fd < 0)
		return -1;
	if (write(fd, s, strlen(s)) < 0)
		rc = -1;
	close(fd);
	return rc;
}

/* the run's channel names, for summary and dump: "<src> <name>" lines */
static void load_names(char *store, size_t len, const char *names[16])
{
	char p[256], *s, *line;

	memset(names, 0, 16 * sizeof *names);
	path(p, sizeof p, "channels");
	if (read_file(p, store, len))
		return;
	for (line = strtok_r(store, "\n", &s); line; line = strtok_r(NULL, "\n", &s)) {
		unsigned src;
		char *nm = strchr(line, ' ');

		if (nm && sscanf(line, "%u", &src) == 1 && src < 16)
			names[src] = nm + 1;
	}
}

/* ---- remoteproc ------------------------------------------------------- */

struct rproc {
	const char *name;
	char dir[64];
};

static void rp_find(struct rproc *r)
{
	char p[128], n[64];
	int i;

	for (i = 0; i < 16; ++i) {
		snprintf(p, sizeof p, "/sys/class/remoteproc/remoteproc%d/name", i);
		if (read_file(p, n, sizeof n) == 0 && !strcmp(n, r->name)) {
			snprintf(r->dir, sizeof r->dir, "/sys/class/remoteproc/remoteproc%d", i);
			return;
		}
	}
	die("no remoteproc named %s", r->name);
}

static void rp_get(const struct rproc *r, const char *attr, char *buf, size_t len)
{
	char p[128];

	snprintf(p, sizeof p, "%s/%s", r->dir, attr);
	if (read_file(p, buf, len))
		die("%s: %s", p, strerror(errno));
}

static int rp_set(const struct rproc *r, const char *attr, const char *v)
{
	char p[128];

	snprintf(p, sizeof p, "%s/%s", r->dir, attr);
	return write_file(p, v);
}

/* ---- start / stop ----------------------------------------------------- */

static struct rproc rp[3] = { { RP_M4, "" }, { RP_PRU0, "" }, { RP_PRU1, "" } };
static const char *const fw_name[3] = { "obs-m4f.elf", "obs-pru0.elf", "obs-pru1.elf" };

static int wait_u32(volatile uint32_t *w, uint32_t v, unsigned ms)
{
	double t0 = mono_s();

	while (*w != v)
		if (mono_s() - t0 > ms / 1e3)
			return -1;
		else
			msleep(1);
	return 0;
}

static void rp_start(int i)
{
	char fw[256], st[32];
	const char *dir = getenv("MILAN_OBS_FW_DIR");

	snprintf(fw, sizeof fw, "%s%s", dir && *dir ? "" : "milan-obs/", fw_name[i]);
	if (rp_set(&rp[i], "firmware", fw) || rp_set(&rp[i], "state", "start"))
		die("%s: start %s failed: %s", rp[i].name, fw, strerror(errno));
	rp_get(&rp[i], "state", st, sizeof st);
	if (strcmp(st, "running"))
		die("%s: state %s after start", rp[i].name, st);
}

/* PRUSS data RAM is reachable while the PRUs are halted; M4 DRAM only while
 * the M4F runs: m4blk() may be touched only then. Each is mapped once. */
static volatile struct obs_prublk *prublk(unsigned pru)
{
	static volatile struct obs_prublk *b[2];

	if (!b[pru])
		b[pru] = map_phys(pru ? OBS_PRU1_DRAM : OBS_PRU0_DRAM, sizeof *b[pru]);
	return b[pru];
}

static volatile struct obs_m4blk *m4blk(void)
{
	static volatile struct obs_m4blk *m;

	if (!m)
		m = map_phys(OBS_M4_DRAM, sizeof *m);
	return m;
}

static void pru_run(unsigned pru, uint32_t phys, const struct obs_params *p,
		    const struct obs_chan_def *const *ch, unsigned n)
{
	volatile struct obs_prublk *b = prublk(pru);
	uint32_t seq;

	b->magic = 0;
	BARRIER();
	rp_start((int)(1 + pru));
	if (wait_u32(&b->magic, pru ? OBS_PRU_MAGIC1 : OBS_PRU_MAGIC0, 1000))
		die("pru%u: no magic (0x%08x)", pru, b->magic);
	obs_pru_setup(b, pru, p, ch, n, phys);
	seq = b->cfg_seq + 1;
	BARRIER();
	b->cfg_seq = seq;
	if (wait_u32(&b->run_seq, seq, 1000) || b->state != 1)
		die("pru%u: did not start (state %u)", pru, b->state);
}

static void m4_run(uint32_t phys)
{
	volatile struct obs_m4blk *m;
	uint32_t seq;

	rp_start(0);
	m = m4blk();
	/* The loader zeroes the command block (its segment has no file data), and
	 * the M4F reads cfg_seq before it writes magic: one bump is seen. */
	if (wait_u32(&m->magic, OBS_M4_MAGIC, 1000))
		die("m4f: no magic (0x%08x)", m->magic);
	m->region_phys = phys;
	m->gtc_phys = OBS_GTC_PHYS;
	m->stop = 0;
	seq = m->cfg_seq + 1;
	BARRIER();
	m->cfg_seq = seq;
	if (wait_u32(&m->run_seq, seq, 1000) || m->state != OBS_M4_RUN)
		die("m4f: did not start (state %u)", m->state);
}

static int stop_all(int quiet);

static void parse_list(const char *arg, unsigned pru, const struct obs_chan_def *out[8],
		       unsigned *n)
{
	char buf[512], *s, *t;

	snprintf(buf, sizeof buf, "%s", arg);
	*n = 0;
	for (t = strtok_r(buf, ",", &s); t; t = strtok_r(NULL, ",", &s)) {
		const struct obs_chan_def *c = obs_chan_find(t);

		if (!c)
			die("unknown channel %s (milan-obs channels)", t);
		if (c->pru != pru)
			die("channel %s belongs to pru%u", t, c->pru);
		if (*n == OBS_PRU_NCH)
			die("pru%u: at most %u channels", pru, OBS_PRU_NCH);
		out[(*n)++] = c;
	}
}

/* The arch timer's GIC interrupt, from /proc/interrupts: the cpuN.timer mask
 * is PPI 30, which holds when the kernel runs at EL2 without VHE or at EL1. */
static int arch_timer_ppi(void)
{
	const char *pi = getenv("MILAN_OBS_INTERRUPTS");
	FILE *f = fopen(pi && *pi ? pi : "/proc/interrupts", "r");
	int irq;

	if (!f)
		return -1;
	irq = obs_arch_timer_hwirq(f);
	fclose(f);
	return irq;
}

/* Leaves out what a PRU must not read now: a target behind runtime PM that is
 * not active (a PRU load from a gated target can wedge the PRU and hold the
 * PRUSS's bus port), a timer channel whose PPI is not the arch timer's. */
static void guard_channels(unsigned pru, const struct obs_chan_def *ch[8], unsigned *n, int ppi,
			   int allow_auto)
{
	const char *sysfs = getenv("MILAN_OBS_SYSFS");
	unsigned i, k = 0;
	char why[256];

	for (i = 0; i < *n; ++i) {
		int keep = obs_guard(ch[i], sysfs && *sysfs ? sysfs : "/sys", ppi, allow_auto, why,
				     sizeof why);

		if (!keep || *why)
			fprintf(stderr, "milan-obs: pru%u: %s%s: %s\n", pru, ch[i]->name,
				keep ? "" : " left out", why);
		if (keep)
			ch[k++] = ch[i];
	}
	*n = k;
}

/* What start changes, as found, before it changes it (stop restores it). */
static void save_found(const char *f)
{
	char v[256];
	unsigned k;
	FILE *fp;

	mkdir(run_dir(), 0755);
	fp = fopen(f, "w");
	if (!fp)
		die("%s: %s", f, strerror(errno));
	read_file(FWPATH, v, sizeof v);
	fprintf(fp, "fwpath=%s\n", v);
	for (k = 0; k < 3; ++k) {
		rp_get(&rp[k], "firmware", v, sizeof v);
		fprintf(fp, "fw%u=%s\n", k, v);
	}
	fprintf(fp, "syscfg=0x%08x\n", peek(OBS_PRUSS_SYSCFG));
	fclose(fp);
}

/* The run's channels by recorder src, for summary and dump. */
static void write_channels(const struct obs_chan_def *const *ch[2], const unsigned n[2],
			   const struct obs_params *p)
{
	char f[256];
	unsigned k, i;
	FILE *fp;

	path(f, sizeof f, "channels");
	fp = fopen(f, "w");
	if (!fp)
		die("%s: %s", f, strerror(errno));
	for (k = 0; k < 2; ++k)
		for (i = 0; i < n[k]; ++i)
			fprintf(fp, "%u %s\n", OBS_SRC(k, i), ch[k][i]->name);
	fprintf(fp, "anchor_us %u\n", p->anchor_us);
	fclose(fp);
}

/* Statistics and recorder from here on: the starts' own kernel messages are
 * out by now (on a serial console they hold IRQs off for milliseconds, which
 * the PRUs see). */
static void clear_and_rearm(volatile struct obs_hdr *h, const unsigned n[2])
{
	uint32_t req = h->rearm_req + 1;
	unsigned k;

	msleep(200);
	for (k = 0; k < 2; ++k)
		if (n[k])
			prublk(k)->clear = 1;
	h->rearm_req = req;
	if (wait_u32(&h->rearm_ack, req, 500))
		die("m4f: no re-arm");
	for (k = 0; k < 2; ++k)
		if (n[k] && wait_u32(&prublk(k)->clear, 0, 500))
			die("pru%u: statistics not cleared", k);
}

static int cmd_start(int argc, char **argv)
{
	static const struct option lo[] = {
		{ "pru0", 1, 0, '0' }, { "pru1", 1, 0, '1' }, { "min-us", 1, 0, 'm' },
		{ "irq-long-us", 1, 0, 'i' }, { "usb-long-us", 1, 0, 'u' },
		{ "audio-long-us", 1, 0, 'a' }, { "no-run-trigger", 0, 0, 'n' },
		{ "held-ms", 1, 0, 'H' }, { "post-ms", 1, 0, 'P' }, { "cpu-period-us", 1, 0, 'c' },
		{ "page-ms", 1, 0, 'G' }, { "allow-auto", 0, 0, 'A' }, { 0, 0, 0, 0 } };
	const char *l0 = "cpu0.timer,cpu0.ipi,cpu1.timer,cpu1.ipi,cpu2.timer,cpu2.ipi,cpu3.timer,cpu3.ipi";
	const char *l1 = "usb0.evt,usb0.irq_pend,usb0.irq_act,mcasp0.xundrn,mcasp0.wfifo_empty";
	const struct obs_chan_def *c0[8], *c1[8];
	const struct obs_chan_def *const *ch[2] = { c0, c1 };
	const char *dir = getenv("MILAN_OBS_FW_DIR");
	volatile struct obs_hdr *h;
	struct obs_params p;
	unsigned n[2], k, i;
	char f[256], v[256];
	uint32_t phys;
	volatile uint8_t *r;
	int o, ppi, allow_auto = 0;

	obs_params_default(&p);
	while ((o = getopt_long(argc, argv, "", lo, NULL)) != -1) {
		switch (o) {
		case '0': l0 = optarg; break;
		case '1': l1 = optarg; break;
		case 'm': p.min_us = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'i': p.long_us[OBS_CL_IRQ] = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'u': p.long_us[OBS_CL_USB] = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'a': p.long_us[OBS_CL_AUDIO] = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'n': p.run_trigger = 0; break;
		case 'H': p.held_ms = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'P': p.post_ms = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'c': p.cpu_period_us = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'G': p.page_ms = (uint32_t)strtoul(optarg, 0, 0); break;
		case 'A': allow_auto = 1; break;
		default: return 2;
		}
	}
	if (obs_params_check(&p, v, sizeof v))
		die("%s", v);
	parse_list(l0, 0, c0, &n[0]);
	parse_list(l1, 1, c1, &n[1]);
	ppi = arch_timer_ppi();
	guard_channels(0, c0, &n[0], ppi, allow_auto);
	guard_channels(1, c1, &n[1], ppi, allow_auto);
	if (!n[0] && !n[1])
		die("no channel on either PRU");
	p.gtc_hz = cntfrq();
	p.ncpu = (uint32_t)sysconf(_SC_NPROCESSORS_CONF);
	if (p.ncpu > OBS_MAX_CPU)
		p.ncpu = OBS_MAX_CPU;

	path(f, sizeof f, "found");
	if (access(f, F_OK) == 0)
		die("already started (%s); milan-obs stop first", f);
	r = region(&phys);
	h = (volatile struct obs_hdr *)r;
	for (k = 0; k < 3; ++k) {
		rp_find(&rp[k]);
		rp_get(&rp[k], "state", v, sizeof v);
		if (strcmp(v, "offline"))
			die("%s is %s, not offline: not ours to take", rp[k].name, v);
	}
	save_found(f);
	on_die = stop_all;
	write_channels(ch, n, &p);
	if (dir && *dir && write_file(FWPATH, dir))
		die("%s: %s", FWPATH, strerror(errno));
	for (i = 0; i < 0x1000 / 4; ++i) /* no stale task page */
		((volatile uint32_t *)(r + OBS_OFF_CPU))[i] = 0;
	obs_hdr_setup(h, &p, ch, n);
	BARRIER();
	m4_run(phys);
	for (k = 0; k < 2; ++k) /* an empty list leaves that PRU offline */
		if (n[k])
			pru_run(k, phys, &p, ch[k], n[k]);
		else
			prublk(k)->magic = 0; /* summary: no stale block */
	clear_and_rearm(h, n);
	printf("started: region 0x%08x, pru0 %u ch, pru1 %u ch, recorder %s\n", phys, n[0], n[1],
	       obs_state_name(h->state));
	on_die = NULL;
	return 0;
}

/* The cores are stopped first (stop_rc), then the found state is put back
 * (put_rc). "found" goes only once every restore step worked, whatever the
 * cores said: a core that did not stop cleanly is reported, but the paths it
 * was loaded from are restored all the same. */
static int stop_all(int quiet)
{
	char f[256], buf[1024], *s, *line;
	unsigned k;
	int stop_rc = 0, put_rc = 0;

	path(f, sizeof f, "found");
	if (read_file(f, buf, sizeof buf)) {
		if (!quiet)
			fprintf(stderr, "milan-obs: not started (%s)\n", f);
		return quiet ? 0 : 1;
	}
	for (k = 0; k < 3; ++k)
		rp_find(&rp[k]);
	for (k = 1; k < 3; ++k) { /* PRUs first: the M4F drains their last records */
		volatile struct obs_prublk *b = prublk(k - 1);
		char st[32];

		rp_get(&rp[k], "state", st, sizeof st);
		if (strcmp(st, "running"))
			continue;
		b->stop = 1;
		if (wait_u32(&b->state, 0, 500))
			fprintf(stderr, "milan-obs: pru%u did not stop cleanly\n", k - 1), stop_rc = 1;
		rp_set(&rp[k], "state", "stop");
	}
	{
		volatile struct obs_m4blk *m;
		char st[32], why[160];
		double t0;

		rp_get(&rp[0], "state", st, sizeof st);
		if (!strcmp(st, "running")) {
			msleep(5);
			m = m4blk();
			m->stop = 1;
			/* a faulted core has stopped stepping already: no wait for idle */
			for (t0 = mono_s(); m->state != OBS_M4_IDLE && m->state != OBS_M4_FAULT &&
					    mono_s() - t0 < 0.5;)
				msleep(1);
			switch (obs_m4_stopped(m, why, sizeof why)) {
			case 0:
				break;
			case 1: /* remoteproc stop resets it below */
				fprintf(stderr, "milan-obs: m4f %s\n", why);
				break;
			default:
				fprintf(stderr, "milan-obs: m4f did not stop cleanly: %s\n", why);
				stop_rc = 1;
			}
			rp_set(&rp[0], "state", "stop");
		}
	}
	for (line = strtok_r(buf, "\n", &s); line; line = strtok_r(NULL, "\n", &s)) {
		char *v = strchr(line, '=');

		if (!v)
			continue;
		*v++ = 0;
		if (!strcmp(line, "fwpath")) {
			if (write_file(FWPATH, *v ? v : "\n")) /* an empty write is ignored */
				put_rc = 1;
		} else if (!strncmp(line, "fw", 2) && line[2] >= '0' && line[2] <= '2' && !line[3]) {
			if (rp_set(&rp[line[2] - '0'], "firmware", v))
				put_rc = 1;
		} else if (!strcmp(line, "syscfg")) {
			poke(OBS_PRUSS_SYSCFG, (uint32_t)strtoul(v, 0, 0));
		}
	}
	if (put_rc == 0)
		unlink(f);
	if (!quiet)
		printf("stopped%s%s\n", stop_rc ? ", a core not cleanly" : "",
		       put_rc ? ", a restore step failed: found state kept in place" : "");
	return stop_rc | put_rc;
}

/* ---- summary / dump --------------------------------------------------- */

static void summary_m4(void)
{
	static const char *const st[] = { "idle", "run", "bad-config", "FAULT" };
	volatile struct obs_m4blk *m;
	char v[32];

	rp_find(&rp[0]);
	rp_get(&rp[0], "state", v, sizeof v);
	if (strcmp(v, "running")) { /* its RAM is unreachable then */
		printf("m4 %s\n", v);
		return;
	}
	m = m4blk();
	printf("m4 state=%s faults=%" PRIu32, m->state < 4 ? st[m->state] : "?", m->faults);
	if (m->faults)
		printf(" cfsr=0x%08" PRIx32 " bfar=0x%08" PRIx32 " pc=0x%08" PRIx32 " lr=0x%08" PRIx32,
		       m->fault_cfsr, m->fault_bfar, m->fault_pc, m->fault_lr);
	putchar('\n');
}

static void summary_pru(unsigned pru, const char *const names[16], uint32_t anchor_us)
{
	volatile struct obs_prublk *b = prublk(pru);
	double secs = (double)b->anchors * anchor_us / 1e6, cyc_us = OBS_PRU_HZ / 1e6;
	unsigned i;

	if (b->magic != (pru ? OBS_PRU_MAGIC1 : OBS_PRU_MAGIC0))
		return;
	printf("pru%u state=%" PRIu32 " sweeps=%" PRIu32 " anchors=%" PRIu32 " sweep_us=%.2f head=%" PRIu32
	       " drops=%" PRIu32 "\n",
	       pru, b->state, b->sweeps, b->anchors, b->sweeps ? secs * 1e6 / b->sweeps : 0.0, b->head,
	       b->drops);
	for (i = 0; i < b->nch && i < OBS_PRU_NCH; ++i) {
		volatile struct obs_pruch *c = &b->ch[i];
		uint64_t sum = (uint64_t)c->sum_hi << 32 | c->sum_lo;
		const char *nm = names[OBS_SRC(pru, i)];

		printf("chan %s runs=%" PRIu32 " max_us=%.2f mean_us=%.2f p99_us<=%.1f"
		       " p999_us<=%.1f open=%" PRIu32 "\n",
		       nm ? nm : "?", c->runs, c->max / cyc_us, c->runs ? sum / cyc_us / c->runs : 0.0,
		       obs_hist_quantile(b->hist[i], c->runs, 0.99) / cyc_us,
		       obs_hist_quantile(b->hist[i], c->runs, 0.999) / cyc_us, c->open);
	}
}

static int cmd_summary(void)
{
	volatile uint8_t *r = region(NULL);
	volatile struct obs_hdr *h = (volatile struct obs_hdr *)r;
	volatile struct obs_cpupage *cp = (volatile struct obs_cpupage *)(r + OBS_OFF_CPU);
	uint32_t hz = cntfrq(), anchor_us = 1000;
	uint64_t m4 = h->m4_gtc, pub = cp->pub, now = cntvct(); /* now last: ages >= 0 */
	const char *names[16];
	char store[1024], p[256], b[1024], *a;

	if (h->magic != OBS_HDR_MAGIC) {
		puts("recorder none");
		return 0;
	}
	if (obs_hdr_check(h, b, sizeof b)) {
		printf("recorder unreadable: %s\n", b);
		return 1;
	}
	load_names(store, sizeof store, names);
	path(p, sizeof p, "channels");
	if (read_file(p, b, sizeof b) == 0 && (a = strstr(b, "anchor_us ")))
		anchor_us = (uint32_t)strtoul(a + 10, 0, 0);
	printf("recorder state=%s records=%" PRIu32 " triggers=%" PRIu32 " reason=%s m4_age_ms=%.1f",
	       obs_state_name(h->state), h->rec_head, h->triggers, obs_reason_name(h->reason),
	       (double)(int64_t)(now - m4) * 1e3 / hz);
	printf(" drained=%" PRIu32 "/%" PRIu32 " max_lag=%" PRIu32 "/%" PRIu32
	       " drops=%" PRIu32 "/%" PRIu32,
	       h->drained[0], h->drained[1], h->max_lag[0], h->max_lag[1], h->ring[0].drops,
	       h->ring[1].drops);
	printf(" stale=%" PRIu32 "/%" PRIu32 " bad=%" PRIu32 " anchor_gap_us=%.1f/%.1f missed=%" PRIu32,
	       h->stale[0], h->stale[1], h->bad_recs, h->anchor_gap[0] * 1e6 / hz,
	       h->anchor_gap[1] * 1e6 / hz, h->missed);
	printf(" anchor_lost=%" PRIu32 "/%" PRIu32 " unsynced=%" PRIu32 "/%" PRIu32 "\n",
	       h->anchor_lost[0], h->anchor_lost[1], h->unsynced[0], h->unsynced[1]);
	summary_m4();
	if (cp->magic == OBS_CPU_MAGIC)
		printf("cpustate pid=%" PRIu32 " cpus=0x%" PRIx32 " age_ms=%.1f stints=%" PRIu32 "\n", cp->pid,
		       cp->cpus, (double)(int64_t)(now - pub) * 1e3 / hz, cp->stint_head);
	summary_pru(0, names, anchor_us);
	summary_pru(1, names, anchor_us);
	return 0;
}

/* A CLOCK_MONOTONIC_RAW and CLOCK_MONOTONIC reading paired with CNTVCT. RAW
 * advances with the counter at a fixed rate; MONOTONIC is slewed by NTP or
 * phc2sys, so a GTC stamp converted with it is off by the slew since. */
struct clockpair {
	uint64_t cnt;
	double raw, mono;
};

static void clockpair(struct clockpair *c)
{
	struct timespec a, b;

	clock_gettime(CLOCK_MONOTONIC_RAW, &a);
	c->cnt = cntvct();
	clock_gettime(CLOCK_MONOTONIC, &b);
	c->raw = a.tv_sec + a.tv_nsec * 1e-9;
	c->mono = b.tv_sec + b.tv_nsec * 1e-9;
}

static int cmd_dump(int argc, char **argv)
{
	volatile uint8_t *r = region(NULL);
	volatile struct obs_hdr *h = (volatile struct obs_hdr *)r;
	volatile struct obs_cpupage *cp = (volatile struct obs_cpupage *)(r + OBS_OFF_CPU);
	uint32_t hz = cntfrq(), n, i, base, first, stop, all = 0, post;
	struct obs_rec *x = malloc(OBS_REC_LEN * sizeof *x);
	struct obs_stint st[OBS_STINTS];
	struct clockpair now;
	uint64_t ref, lo, hi;
	double window = 1.0;
	const char *names[16];
	char store[1024], line[256];
	int o;

	while ((o = getopt(argc, argv, "w:a")) != -1) {
		if (o == 'w')
			window = atof(optarg);
		else if (o == 'a')
			all = 1;
		else
			return 2;
	}
	if (obs_hdr_check(h, store, sizeof store))
		die("%s", store);
	if (!x)
		die("out of memory");
	if (window < 0 || window > 3600)
		die("-w %g: 0 to 3600 s", window);
	load_names(store, sizeof store, names);
	clockpair(&now);
	post = h->state >= OBS_ST_POST;
	if (post) { /* around the trigger */
		ref = h->trig_gtc;
		lo = ref - (uint64_t)(window * hz);
		hi = ref + (uint64_t)(window * hz);
	} else { /* the last window seconds */
		ref = hi = now.cnt;
		lo = now.cnt - (uint64_t)(window * hz);
	}
	/* back from the head only as far as the window, and 1 s more: an END is
	 * stamped at its run's start, so recorder order is not quite time order */
	n = obs_copy_records(h, (volatile struct obs_rec *)(r + OBS_OFF_REC), x, &base,
			     all || lo < hz ? 0 : lo - hz);
	printf("# recorder %s, %" PRIu32 " records copied, %" PRIu32 " written; ms from %s\n",
	       obs_state_name(h->state), n, base + n, post ? "the trigger" : "now");
	if (post) {
		double ago = (double)(int64_t)(now.cnt - h->trig_gtc) / hz;

		printf("# trigger %s src=%" PRIu32 " arg=%" PRIu32 " at CLOCK_MONOTONIC_RAW %.6f s"
		       " (CLOCK_MONOTONIC %.6f s, as slewed now)\n",
		       obs_reason_name(h->reason), h->trig_src, h->trig_arg, now.raw - ago, now.mono - ago);
	}
	/* the window in recorder order: from the first to the last record
	 * stamped inside it (TASK records carry their switch-in time) */
	first = n;
	stop = 0;
	for (i = 0; i < n; ++i) {
		if (x[i].type == OBS_R_TASK || x[i].gtc < lo || x[i].gtc > hi)
			continue;
		if (first == n)
			first = i;
		stop = i + 1;
	}
	if (all) {
		first = 0;
		stop = n;
	}
	for (i = 0; i < n; ++i) {
		int32_t since_trig = (int32_t)(base + i - h->trig_index);
		/* the trigger, the per-core snapshot taken with it, the window */
		int snap = post && since_trig > 0 && since_trig <= (int32_t)h->ncpu && x[i].type == OBS_R_TASK;

		if (x[i].type != OBS_R_TRIGGER && !snap && (i < first || i >= stop))
			continue;
		obs_rec_format(line, sizeof line, &x[i], names, ref, hz);
		puts(line);
	}
	free(x);
	/* the task page's log of long RT stints, written once each ended: when
	 * RT work kept the publisher off its CPUs, it names the tasks; a PAGE
	 * with no stint to cover it was runqueue starvation or something else */
	n = obs_copy_stints(cp, st);
	for (i = 0; i < n; ++i) {
		if (!all && (st[i].until < lo || st[i].since > hi))
			continue;
		obs_stint_format(line, sizeof line, &st[i], ref, hz);
		puts(line);
	}
	return 0;
}

static int cmd_tasks(void)
{
	volatile struct obs_cpupage *cp = (volatile struct obs_cpupage *)(region(NULL) + OBS_OFF_CPU);
	struct obs_stint st[OBS_STINTS];
	uint32_t hz = cntfrq(), i, n;
	uint64_t now;
	char line[256];
	unsigned k;

	if (cp->magic != OBS_CPU_MAGIC) {
		puts("no task page (milan-obs cpustated not running)");
		return 1;
	}
	now = cntvct();
	for (k = 0; k < cp->ncpu && k < OBS_MAX_CPU; ++k) {
		volatile struct obs_cpu *s = &cp->cpu[k];
		char comm[17];

		for (unsigned j = 0; j < 16; ++j)
			comm[j] = s->comm[j];
		comm[16] = 0;
		printf("cpu%u tid %-7" PRIu32 " %-16s %-5s %3u for %10.3f ms switches %" PRIu32 " lost %" PRIu32
		       "\n",
		       k, s->tid, comm, obs_policy_name(s->policy), s->prio,
		       (double)(int64_t)(now - s->since) * 1e3 / hz, s->switches, s->lost);
	}
	n = obs_copy_stints(cp, st);
	for (i = 0; i < n; ++i) {
		obs_stint_format(line, sizeof line, &st[i], now, hz);
		puts(line);
	}
	return 0;
}

static int cmd_req(int trig)
{
	volatile struct obs_hdr *h = (volatile struct obs_hdr *)region(NULL);
	char why[160];

	if (obs_hdr_check(h, why, sizeof why))
		die("%s", why);
	if (trig)
		h->trig_req = h->trig_req + 1;
	else
		h->rearm_req = h->rearm_req + 1;
	return 0;
}

/* ---- cpustated: the task on each core, from perf's switch records ------- */

struct task_info {
	uint32_t tid;
	uint8_t policy, prio, gone;
	char comm[16];
	uint64_t seen; /* CLOCK_MONOTONIC_RAW ns of the /proc read */
};
#define TCACHE 1024
static struct task_info tcache[TCACHE];
static struct {
	uint32_t tid;
	char comm[16];
} ccache[TCACHE]; /* names from perf's COMM records: kept after the task is gone */

/* A thread's comm, policy and RT priority from /proc, cached for a second
 * unless force: a forked child is "sh" and SCHED_OTHER until it execs and
 * takes its policy, so a stint's first look can be stale. A thread already
 * gone keeps the name its COMM record gave, policy unknown (0xFF). */
static const struct task_info *task_lookup(uint32_t tid, uint64_t now, int force)
{
	struct task_info *t = &tcache[tid % TCACHE];
	char p[64], b[512], *e, *f;
	int i;

	if (!force && t->tid == tid && now - t->seen < 1000000000u)
		return t;
	memset(t, 0, sizeof *t);
	t->tid = tid;
	t->seen = now;
	snprintf(p, sizeof p, "/proc/%u/stat", tid);
	if (!tid || read_file(p, b, sizeof b) || !(f = strchr(b, '(')) || !(e = strrchr(b, ')'))) {
		t->gone = tid != 0;
		t->policy = tid ? 0xFF : 0;
		if (tid && ccache[tid % TCACHE].tid == tid)
			memcpy(t->comm, ccache[tid % TCACHE].comm, sizeof t->comm);
		else
			snprintf(t->comm, sizeof t->comm, "%s", tid ? "?" : "idle");
		return t;
	}
	snprintf(t->comm, sizeof t->comm, "%.*s", (int)(e - f - 1), f + 1);
	/* after ") ": state is field 3; rt_priority 40, policy 41 */
	for (i = 3, f = e + 2; *f && i < 40; ++f)
		if (*f == ' ')
			++i;
	t->prio = (uint8_t)strtoul(f, &f, 10);
	t->policy = (uint8_t)strtoul(f, NULL, 10);
	return t;
}

static volatile sig_atomic_t quit;
static void on_sig(int s)
{
	(void)s;
	quit = 1;
}

/* the records cpustated asks for, with sample_id_all: TID, TIME */
struct swrec { /* PERF_RECORD_SWITCH_CPU_WIDE */
	struct perf_event_header h;
	uint32_t np_pid, np_tid;
	uint32_t pid, tid;
	uint64_t time;
};
struct commrec { /* PERF_RECORD_COMM; comm is NUL-padded to 8 bytes */
	struct perf_event_header h;
	uint32_t pid, tid;
	char comm[16];
};
struct lostrec { /* PERF_RECORD_LOST */
	struct perf_event_header h;
	uint64_t id, lost;
};

struct pcpu {
	struct perf_event_mmap_page *mp;
	uint32_t tid;   /* the task on the core */
	uint64_t in;    /* CLOCK_MONOTONIC_RAW ns of its switch-in */
	uint8_t fresh;  /* its /proc look was redone past 2 ms */
};

/* The record at tail (copied: it may wrap the buffer end); 0 when none. */
static size_t perf_rec(const struct perf_event_mmap_page *m, size_t pg, size_t size, uint64_t tail,
		       void *out, size_t outlen)
{
	const uint8_t *data = (const uint8_t *)m + pg;
	struct perf_event_header eh;
	size_t off = tail & (size - 1), n, first; /* perf data pages are a power of two */

	memcpy(&eh, data + off, sizeof eh); /* 8-byte aligned records: never split */
	n = eh.size < outlen ? eh.size : outlen;
	first = n < size - off ? n : size - off;
	memcpy(out, data + off, first);
	if (first < n)
		memcpy((uint8_t *)out + first, data, n - first);
	if (n < outlen)
		memset((uint8_t *)out + n, 0, outlen - n);
	return eh.size;
}

/* A stint that ended: logged when it was long and RT (or its task is gone). */
static void stint_end(volatile struct obs_cpupage *cp, unsigned k, const struct pcpu *c,
		      uint64_t out_ns, uint64_t min_ns, uint64_t raw_ns, uint64_t cnt, uint32_t hz)
{
	const struct task_info *t;
	volatile struct obs_stint *d;
	uint32_t i = cp->stint_head;

	if (!c->tid || !c->in || out_ns - c->in < min_ns)
		return;
	t = task_lookup(c->tid, raw_ns, 0);
	if (!t->gone && t->policy != 1 && t->policy != 2 && t->policy != 6)
		return;
	d = &cp->stint[i % OBS_STINTS];
	d->tid = c->tid;
	d->cpu = (uint8_t)k;
	d->policy = t->policy;
	d->prio = t->prio;
	d->since = obs_raw_to_gtc(c->in, raw_ns, cnt, hz);
	d->until = obs_raw_to_gtc(out_ns, raw_ns, cnt, hz);
	for (unsigned j = 0; j < 16; ++j)
		d->comm[j] = t->comm[j];
	BARRIER();
	cp->stint_head = i + 1;
}

static int cmd_cpustated(int argc, char **argv)
{
	volatile uint8_t *r = region(NULL);
	volatile struct obs_cpupage *cp = (volatile struct obs_cpupage *)(r + OBS_OFF_CPU);
	unsigned ncpu = (unsigned)sysconf(_SC_NPROCESSORS_CONF), k, period_us = 1000, stint_ms = 10;
	size_t pg = (size_t)sysconf(_SC_PAGESIZE), npages = 8, size = npages * pg;
	struct pcpu pc[OBS_MAX_CPU] = { 0 };
	uint32_t hz = cntfrq(), mask = 0;
	const char *cpus = NULL;
	cpu_set_t set;
	int o;

	while ((o = getopt(argc, argv, "p:c:l:")) != -1) {
		if (o == 'p')
			period_us = (unsigned)strtoul(optarg, 0, 0);
		else if (o == 'c')
			cpus = optarg;
		else if (o == 'l')
			stint_ms = (unsigned)strtoul(optarg, 0, 0);
		else
			return 2;
	}
	/* the publisher's own CPUs: given, or as inherited (the system cgroup's) */
	if (cpus) {
		if (obs_parse_cpus(cpus, &mask))
			die("cpustated: bad CPU list %s", cpus);
		CPU_ZERO(&set);
		for (k = 0; k < 32; ++k)
			if (mask >> k & 1u)
				CPU_SET(k, &set);
		if (sched_setaffinity(0, sizeof set, &set))
			die("cpustated: cannot run on CPUs %s: %s", cpus, strerror(errno));
	}
	mask = 0;
	if (sched_getaffinity(0, sizeof set, &set))
		die("cpustated: sched_getaffinity: %s", strerror(errno));
	if (ncpu > OBS_MAX_CPU)
		ncpu = OBS_MAX_CPU;
	for (k = 0; k < 32 && k < CPU_SETSIZE; ++k)
		if (CPU_ISSET(k, &set))
			mask |= 1u << k;
	for (k = 0; k < ncpu; ++k) {
		struct perf_event_attr a = { 0 };
		int fd;

		a.size = sizeof a;
		a.type = PERF_TYPE_SOFTWARE;
		a.config = PERF_COUNT_SW_DUMMY;
		a.sample_type = PERF_SAMPLE_TID | PERF_SAMPLE_TIME;
		a.sample_id_all = 1;
		a.context_switch = 1;
		a.comm = 1;
		a.use_clockid = 1;
		a.clockid = CLOCK_MONOTONIC_RAW;
		fd = (int)syscall(SYS_perf_event_open, &a, -1, (int)k, -1, PERF_FLAG_FD_CLOEXEC);
		if (fd < 0)
			die("perf_event_open cpu%u: %s", k, strerror(errno));
		pc[k].mp = mmap(NULL, (npages + 1) * pg, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
		if (pc[k].mp == MAP_FAILED)
			die("perf mmap cpu%u: %s", k, strerror(errno));
		cp->cpu[k].cpu = (uint8_t)k;
	}
	signal(SIGTERM, on_sig);
	signal(SIGINT, on_sig);
	cp->ncpu = ncpu;
	cp->pid = (uint32_t)getpid();
	cp->period_us = period_us;
	cp->cpus = mask;
	cp->stint_min_us = stint_ms * 1000u;
	BARRIER();
	cp->magic = OBS_CPU_MAGIC;
	while (!quit) {
		struct timespec raw;
		uint64_t cnt, raw_ns;

		clock_gettime(CLOCK_MONOTONIC_RAW, &raw);
		cnt = cntvct();
		raw_ns = (uint64_t)raw.tv_sec * 1000000000u + (uint64_t)raw.tv_nsec;
		/* names first, from every core's buffer: a task's exec may be in
		 * another core's buffer than its stints */
		for (k = 0; k < ncpu; ++k) {
			uint64_t head = __atomic_load_n(&pc[k].mp->data_head, __ATOMIC_ACQUIRE);
			uint64_t tail = pc[k].mp->data_tail;
			struct commrec cr;
			size_t sz;

			for (; tail < head; tail += sz) {
				const uint8_t *data = (const uint8_t *)pc[k].mp + pg;
				const struct perf_event_header *h = (const void *)(data + (tail & (size - 1)));
				sz = h->size;
				if (!sz)
					break;
				if (h->type == PERF_RECORD_COMM) {
					perf_rec(pc[k].mp, pg, size, tail, &cr, sizeof cr);
					ccache[cr.tid % TCACHE].tid = cr.tid;
					memcpy(ccache[cr.tid % TCACHE].comm, cr.comm, 16);
					ccache[cr.tid % TCACHE].comm[15] = 0;
					tcache[cr.tid % TCACHE].tid = 0; /* look again: it exec'd */
				}
			}
		}
		for (k = 0; k < ncpu; ++k) {
			struct perf_event_mmap_page *m = pc[k].mp;
			uint64_t head = __atomic_load_n(&m->data_head, __ATOMIC_ACQUIRE), tail = m->data_tail;
			uint32_t nsw = 0, lost = 0, found = 0;
			const struct task_info *t = NULL;
			volatile struct obs_cpu *s = &cp->cpu[k];
			union {
				struct swrec sw;
				struct lostrec lr;
			} u;
			size_t sz;

			for (; tail < head; tail += sz) {
				if (!(sz = perf_rec(m, pg, size, tail, &u, sizeof u)))
					break;
				if (u.sw.h.type == PERF_RECORD_SWITCH_CPU_WIDE) {
					/* out: the next task is in from now; in: this one */
					uint32_t tid = u.sw.h.misc & PERF_RECORD_MISC_SWITCH_OUT ? u.sw.np_tid
												: u.sw.tid;

					++nsw;
					found = 1;
					if (tid != pc[k].tid || !pc[k].in) {
						stint_end(cp, k, &pc[k], u.sw.time, stint_ms * 1000000ull, raw_ns,
							  cnt, hz);
						pc[k].tid = tid;
						pc[k].in = u.sw.time;
					}
				} else if (u.lr.h.type == PERF_RECORD_LOST) {
					lost += (uint32_t)u.lr.lost;
				}
			}
			__atomic_store_n(&m->data_tail, tail, __ATOMIC_RELEASE);
			/* a stint past 2 ms is read again once: its first look may
			 * predate its exec or its sched_setscheduler() */
			if (found) {
				t = task_lookup(pc[k].tid, raw_ns, 0);
				pc[k].fresh = 0;
			} else if (!pc[k].fresh && pc[k].in && raw_ns - pc[k].in >= 2000000u) {
				t = task_lookup(pc[k].tid, raw_ns, 1);
				pc[k].fresh = 1;
			}
			s->seq = s->seq + 1;
			BARRIER();
			if (t) {
				uint64_t in = pc[k].in < raw_ns ? pc[k].in : raw_ns; /* <= pub */

				s->tid = pc[k].tid;
				s->pid = pc[k].tid; /* the thread is what holds the core */
				s->policy = t->policy;
				s->prio = t->prio;
				s->since = obs_raw_to_gtc(in, raw_ns, cnt, hz);
				for (unsigned j = 0; j < 16; ++j)
					s->comm[j] = t->comm[j];
			}
			s->switches = s->switches + nsw;
			s->lost = s->lost + lost;
			s->pub = cnt;
			BARRIER();
			s->seq = s->seq + 1;
		}
		cp->pub = cnt;
		{
			struct timespec ts = { 0, (long)period_us * 1000L };

			nanosleep(&ts, NULL);
		}
	}
	cp->magic = 0;
	return 0;
}

static int cmd_channels(void)
{
	unsigned i;

	for (i = 0; i < obs_nchans; ++i)
		printf("%-20s pru%u 0x%08x mask 0x%08x%s  %s\n", obs_chans[i].name, obs_chans[i].pru,
		       obs_chans[i].addr, obs_chans[i].mask, obs_chans[i].inv ? " inv" : "    ",
		       obs_chans[i].what);
	return 0;
}

int main(int argc, char **argv)
{
	const char *c = argc > 1 ? argv[1] : "";

	if (!strcmp(c, "start"))
		return cmd_start(argc - 1, argv + 1);
	if (!strcmp(c, "stop"))
		return stop_all(0);
	if (!strcmp(c, "summary"))
		return cmd_summary();
	if (!strcmp(c, "dump"))
		return cmd_dump(argc - 1, argv + 1);
	if (!strcmp(c, "trigger"))
		return cmd_req(1);
	if (!strcmp(c, "rearm"))
		return cmd_req(0);
	if (!strcmp(c, "tasks"))
		return cmd_tasks();
	if (!strcmp(c, "cpustated"))
		return cmd_cpustated(argc - 1, argv + 1);
	if (!strcmp(c, "channels"))
		return cmd_channels();
	fprintf(stderr, "usage: milan-obs "
			"start|stop|summary|dump|trigger|rearm|cpustated|tasks|channels\n");
	return 2;
}
