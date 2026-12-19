// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// gptp_time.c - see gptp_time.h.

#define _GNU_SOURCE
#include "gptp_time.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/ethtool.h>
#include <linux/ptp_clock.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#define CAL_SAMPLES 9
#define CAL_TRIES 3                     // a step of the PHC takes microseconds, as long as one try

void gptp_time_init(struct gptp_time *g)
{
	memset(g, 0, sizeof *g);
	g->phc_fd = -1;
	g->phc_index = -1;
	g->model[0].rate = 1.0;
	g->model[1].rate = 1.0;
}

int gptp_time_open(struct gptp_time *g, const char *ifname)
{
	gptp_time_init(g);

	struct ethtool_ts_info info = {.cmd = ETHTOOL_GET_TS_INFO};
	struct ifreq ifr;
	memset(&ifr, 0, sizeof ifr);

	if (strlen(ifname) >= sizeof ifr.ifr_name) {
		return -ENAMETOOLONG;
	}
	strcpy(ifr.ifr_name, ifname);
	ifr.ifr_data = (char *)&info;

	int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (fd < 0) {
		return -errno;
	}

	int rc = ioctl(fd, SIOCETHTOOL, &ifr);
	close(fd);

	if (rc != 0 || info.phc_index < 0) {
		return 0;                       // no PHC: gPTP time is CLOCK_TAI
	}

	char path[32];
	snprintf(path, sizeof path, "/dev/ptp%d", info.phc_index);

	g->phc_fd = open(path, O_RDONLY | O_CLOEXEC);
	if (g->phc_fd < 0) {
		return -errno;
	}

	g->phc_index = info.phc_index;
	return 0;
}

void gptp_time_close(struct gptp_time *g)
{
	if (g->phc_fd >= 0) {
		close(g->phc_fd);
	}
	g->phc_fd = -1;
	if (g->step_page != NULL) {
		munmap((void *)g->step_page, (size_t)sysconf(_SC_PAGESIZE));
	}
	g->step_page = NULL;
}

int gptp_time_watch(struct gptp_time *g, const char *name)
{
	if (name[0] == '/') {
		name++;
	}
	if (strlen(name) >= sizeof g->step_name) {
		return -ENAMETOOLONG;
	}
	void *p = mmap(NULL, (size_t)sysconf(_SC_PAGESIZE), PROT_READ, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (p == MAP_FAILED) {
		return -errno;
	}
	strcpy(g->step_name, name);
	g->step_page = p;
	g->step_dev = 0;
	g->step_ino = 0;
	g->phc_steps_known = false;
	gptp_time_watch_follow(g);
	return 0;
}

// Each mapping replaces the page in place (MAP_FIXED), in one call under the
// process's mapping lock: a load of the real-time path in the meantime reads
// the old page or the new one, never none.
bool gptp_time_watch_follow(struct gptp_time *g)
{
	if (g->step_page == NULL) {
		return false;
	}
	void *at = (void *)g->step_page;
	size_t len = (size_t)sysconf(_SC_PAGESIZE);
	char path[80];
	snprintf(path, sizeof path, "/%s", g->step_name);

	struct stat st;
	int fd = shm_open(path, O_RDONLY | O_CLOEXEC, 0);
	if (fd >= 0 && (fstat(fd, &st) != 0 || (size_t)st.st_size < offsetof(struct gptp_shm_block, status))) {
		close(fd);
		fd = -1;
	}
	if (fd >= 0 && (uint64_t)st.st_dev == g->step_dev && (uint64_t)st.st_ino == g->step_ino) {
		close(fd);
		return false;                   // the block mapped already
	}
	// a block flexptpd has not finished making (its magic comes last) is not
	// one yet: the next tick takes it
	bool mapped = false;
	if (fd >= 0) {
		char magic[sizeof GPTP_SHM_MAGIC];
		mapped = pread(fd, magic, sizeof magic, 0) == (ssize_t)sizeof magic &&
			 memcmp(magic, GPTP_SHM_MAGIC, sizeof magic) == 0 &&
			 mmap(at, len, PROT_READ, MAP_SHARED | MAP_FIXED, fd, 0) != MAP_FAILED;
		close(fd);
	}
	if (mapped) {
		g->step_dev = (uint64_t)st.st_dev;
		g->step_ino = (uint64_t)st.st_ino;
		// with no step in it yet, all that come are new to the model
		g->phc_steps = 0;
		g->phc_steps_known = gptp_phc_steps(g) == 0u;
		return true;
	}
	if (g->step_dev == 0u && g->step_ino == 0u) {
		return false;                   // zeros, and still no block
	}
	// the block is gone: zeros again
	if (mmap(at, len, PROT_READ, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0) == MAP_FAILED) {
		return false;
	}
	g->step_dev = 0;
	g->step_ino = 0;
	g->phc_steps_known = false;
	return true;
}

// A few tries, never a wait: the caller is the real-time path.
uint64_t gptp_own_identity(const struct gptp_time *g)
{
	const struct gptp_shm_block *b = g->step_page;
	if (b == NULL || memcmp(b->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC) != 0) {
		return 0;
	}
	const _Atomic uint32_t *seq = (const _Atomic uint32_t *)&b->seq;
	for (int i = 0; i < 4; ++i) {
		uint32_t before = atomic_load_explicit(seq, memory_order_acquire);
		uint64_t own = b->status.own_identity;
		atomic_thread_fence(memory_order_acquire);
		if ((before & 1u) == 0u && atomic_load_explicit(seq, memory_order_relaxed) == before) {
			return own;
		}
	}
	return 0;
}

// Send the readers to the other copy of the model: every write before it is seen before the count moves, and
// the count moves before any write after it.
static void latch(struct gptp_time *g)
{
	atomic_thread_fence(memory_order_release);
	atomic_store_explicit(&g->seq, atomic_load_explicit(&g->seq, memory_order_relaxed) + 1u, memory_order_relaxed);
	atomic_thread_fence(memory_order_release);
}

// Publish a new model to the real-time path: readers on copy 1 while copy 0 is written, then on copy 0 while
// copy 1 is.
static void publish(struct gptp_time *g, int64_t mono, int64_t phc, double rate, uint32_t jumps)
{
	for (unsigned i = 0; i < 2; ++i) {
		struct gptp_model *m = &g->model[i];
		latch(g);
		atomic_store_explicit(&m->mono_ref, mono, memory_order_relaxed);
		atomic_store_explicit(&m->phc_ref, phc, memory_order_relaxed);
		atomic_store_explicit(&m->rate, rate, memory_order_relaxed);
		atomic_store_explicit(&m->jumps, jumps, memory_order_relaxed);
	}
}

// The steps finished or begun at a count: flexptpd counts one as it begins a step, one as it is done.
static uint32_t steps_of(uint32_t phc_steps)
{
	return phc_steps / 2u + phc_steps % 2u;
}

void gptp_time_feed(struct gptp_time *g, int64_t mono, int64_t phc, uint32_t phc_steps)
{
	// The PHC stepped since the last measurement, by flexptpd's count
	bool counted = g->phc_steps_known && steps_of(phc_steps) != steps_of(g->phc_steps);

	// how far the model was off at this point
	if (g->calibrated) {
		g->residual_ns = phc - gptp_at(g, mono);
	} else {
		g->residual_ns = 0;
	}

	// a clock step: what came before says nothing about the rate now. Once a
	// rate has been measured, a miss of GPTP_STEP_NS is one. Before that, the
	// model knows the PHC only within the oscillators' difference since the
	// last point, tens of ppm, so the miss allowed is GPTP_UNRATED_PPM of that
	// time on top. A step at the second point is flexptpd's first lock, which
	// moves the PHC by days: fitted as a rate, gPTP time would run a million
	// times fast and put every deadline days ahead. A step flexptpd counted is
	// one whatever the miss: the model's own error can hide it.
	bool rated = g->n_points >= 2;
	int64_t limit = GPTP_STEP_NS;
	if (!rated && g->n_points == 1) {
		const struct gptp_point *last = &g->points[(g->head + GPTP_RATE_WINDOW - 1) % GPTP_RATE_WINDOW];
		int64_t dt = mono - last->mono;
		limit += (dt > 0 ? dt : -dt) / 1000000 * GPTP_UNRATED_PPM;
	}
	bool missed = g->n_points >= 1 && (g->residual_ns > limit || g->residual_ns < -limit);

	// The first count read from a block says nothing of when its steps came.
	// With any in it, a miss is taken for one of them: flexptpd started anew,
	// and stepped before its block was mapped.
	if (!g->phc_steps_known && steps_of(phc_steps) != 0u && missed) {
		counted = true;
	}
	g->phc_steps = phc_steps;
	g->phc_steps_known = g->step_page != NULL && g->step_ino != 0u;

	uint32_t jumps = gptp_time_jumps(g) + (counted ? 1u : 0u);
	if (missed || counted) {
		g->steps++;
		g->n_points = 0;
		g->head = 0;
	}

	g->points[g->head].mono = mono;
	g->points[g->head].phc = phc;
	g->head = (g->head + 1) % GPTP_RATE_WINDOW;
	if (g->n_points < GPTP_RATE_WINDOW) {
		g->n_points++;
	}

	// a least-squares line through the window, anchored at this point: its
	// slope is the rate, and the anchor carries less of one read's noise than
	// the point itself. The rate before, while there is only this point.
	double rate = g->model[0].rate;
	int64_t anchor = phc;

	if (g->n_points >= 2) {
		// x: seconds before this point; y: ns of PHC before it
		double sx = 0;
		double sy = 0;

		for (unsigned i = 0; i < g->n_points; ++i) {
			sx += (double)(g->points[i].mono - mono) / 1e9;
			sy += (double)(g->points[i].phc - phc);
		}

		double mx = sx / g->n_points;
		double my = sy / g->n_points;
		double sxx = 0;
		double sxy = 0;

		for (unsigned i = 0; i < g->n_points; ++i) {
			double dx = (double)(g->points[i].mono - mono) / 1e9 - mx;
			double dy = (double)(g->points[i].phc - phc) - my;

			sxx += dx * dx;
			sxy += dx * dy;
		}

		if (sxx > 0) {
			double slope = sxy / sxx;       // PHC ns per second of CLOCK_MONOTONIC_RAW

			rate = slope / 1e9;
			anchor = phc + (int64_t)(my - slope * mx);
		}
	}

	publish(g, mono, anchor, rate, jumps);
	g->calibrated = true;
}

int gptp_time_calibrate(struct gptp_time *g)
{
	if (g->phc_fd < 0) {
		return 0;
	}

	// CLOCK_MONOTONIC_RAW before, PHC, after; the narrowest window wins. The
	// measurement belongs to a count that is even, so no step is under way, and
	// the same before and after: the PHC has every step counted by then, and
	// none after
	struct ptp_sys_offset_extended ext;
	uint32_t phc_steps, phc_steps_after;
	unsigned tries = 0;
	do {
		memset(&ext, 0, sizeof ext);
		ext.n_samples = CAL_SAMPLES;
		ext.clockid = CLOCK_MONOTONIC_RAW;

		phc_steps = gptp_phc_steps(g);
		atomic_thread_fence(memory_order_seq_cst);
		if (ioctl(g->phc_fd, PTP_SYS_OFFSET_EXTENDED, &ext) != 0) {
			return -errno;
		}
		atomic_thread_fence(memory_order_seq_cst);
		phc_steps_after = gptp_phc_steps(g);
	} while ((phc_steps != phc_steps_after || (phc_steps & 1u) != 0u) && ++tries < CAL_TRIES);

	// A step under way puts the measurement off to the next call. The same one
	// still under way then is a flexptpd stopped in it, and puts off nothing
	if (tries == CAL_TRIES && (phc_steps != phc_steps_after || phc_steps != g->stuck_steps)) {
		g->stuck_steps = phc_steps_after;
		return 0;
	}

	int64_t best_spread = INT64_MAX;
	int64_t best_mono = 0;
	int64_t best_phc = 0;

	for (unsigned i = 0; i < ext.n_samples; ++i) {
		int64_t before = (int64_t)ext.ts[i][0].sec * 1000000000 + ext.ts[i][0].nsec;
		int64_t phc = (int64_t)ext.ts[i][1].sec * 1000000000 + ext.ts[i][1].nsec;
		int64_t after = (int64_t)ext.ts[i][2].sec * 1000000000 + ext.ts[i][2].nsec;

		if (after - before < best_spread) {
			best_spread = after - before;
			best_mono = before + (after - before) / 2;
			best_phc = phc;
		}
	}

	g->spread_ns = best_spread;
	gptp_time_feed(g, best_mono, best_phc, phc_steps);
	return 0;
}

// The last stretch of a wait that gptp_sleep_until() spins rather than sleeps: about a sleep's own overshoot
#define GPTP_SPIN_NS 20000

int64_t gptp_sleep_until(const struct gptp_time *g, int64_t t, uint32_t jumps)
{
	struct timespec mono;
	clock_gettime(CLOCK_MONOTONIC, &mono);

	uint32_t now_jumps;
	int64_t ahead = t - gptp_now_jumps(g, &now_jumps);
	if (ahead <= 0 || now_jumps != jumps) {
		return ahead;
	}

	struct timespec ts = ns_ts(ts_ns(&mono) + ahead);
	while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {
		// a signal woke it early: sleep on to the same instant
	}

	// Over the sleep gPTP time may have advanced less than the monotonic clock: the model's rate, a re-anchoring
	// that moved it back, the reads between the two clocks. What is left of the wait is slept again and its last
	// GPTP_SPIN_NS spun, so the sleep never ends before t, unless the time base jumped: the caller finds t still
	// ahead
	for (;;) {
		int64_t left = t - gptp_now_jumps(g, &now_jumps);
		if (left <= 0 || now_jumps != jumps || left > ahead + GPTP_SLEW_NS) {
			break;
		}
		if (left > GPTP_SPIN_NS) {
			clock_gettime(CLOCK_MONOTONIC, &mono);
			ts = ns_ts(ts_ns(&mono) + left - GPTP_SPIN_NS);
			while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {
			}
		}
	}

	return ahead;
}
