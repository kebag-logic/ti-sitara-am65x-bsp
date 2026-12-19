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
	const struct gptp_model m = {.mono_ref = mono, .phc_ref = phc, .rate = rate, .jumps = jumps};

	latch(g);
	g->model[0] = m;
	latch(g);
	g->model[1] = m;
}

void gptp_time_feed(struct gptp_time *g, int64_t mono, int64_t phc)
{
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
	// times fast and put every deadline days ahead. When flexptpd has counted a
	// step since the last measurement, a miss is that step: no allowance, so a
	// second step soon after another is not taken for a rate either.
	bool rated = g->n_points >= 2;
	bool counted = gptp_phc_steps(g) != g->phc_steps;
	int64_t limit = GPTP_STEP_NS;
	if (!rated && g->n_points == 1 && !counted) {
		const struct gptp_point *last = &g->points[(g->head + GPTP_RATE_WINDOW - 1) % GPTP_RATE_WINDOW];
		int64_t dt = mono - last->mono;
		limit += (dt > 0 ? dt : -dt) / 1000000 * GPTP_UNRATED_PPM;
	}
	bool step = g->n_points >= 1 && (g->residual_ns > limit || g->residual_ns < -limit);
	uint32_t jumps = g->model[0].jumps;
	if (step) {
		g->steps++;
		jumps += counted;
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

	// flexptpd's count before the PHC is read: a step that comes in after this
	// load, seen by the read or not, is then still new to the next measurement
	uint32_t phc_steps = gptp_phc_steps(g);

	// CLOCK_MONOTONIC_RAW before, PHC, after; the narrowest window wins
	struct ptp_sys_offset_extended ext;
	memset(&ext, 0, sizeof ext);
	ext.n_samples = CAL_SAMPLES;
	ext.clockid = CLOCK_MONOTONIC_RAW;

	if (ioctl(g->phc_fd, PTP_SYS_OFFSET_EXTENDED, &ext) != 0) {
		return -errno;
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
	gptp_time_feed(g, best_mono, best_phc);
	g->phc_steps = phc_steps;
	return 0;
}

// The last stretch of a wait that gptp_sleep_until() spins rather than sleeps: about a sleep's own overshoot
#define GPTP_SPIN_NS 20000

int64_t gptp_sleep_until(const struct gptp_time *g, int64_t t)
{
	struct timespec mono;
	clock_gettime(CLOCK_MONOTONIC, &mono);

	int64_t ahead = t - gptp_now(g);
	if (ahead <= 0) {
		return ahead;
	}

	struct timespec ts = ns_ts(ts_ns(&mono) + ahead);
	while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {
		// a signal woke it early: sleep on to the same instant
	}

	// Over the sleep gPTP time may have advanced less than the monotonic clock: the model's rate, a re-anchoring
	// that moved it back, the reads between the two clocks. What is left of the wait is slept again and its last
	// GPTP_SPIN_NS spun, so the sleep never ends before t. A gPTP time further from t than at the start went back
	// past the whole wait (a step): it returns at once, and the caller finds t still ahead
	for (int64_t left = t - gptp_now(g); left > 0 && left <= ahead; left = t - gptp_now(g)) {
		if (left > GPTP_SPIN_NS) {
			clock_gettime(CLOCK_MONOTONIC, &mono);
			ts = ns_ts(ts_ns(&mono) + left - GPTP_SPIN_NS);
			while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {
			}
		}
	}

	return ahead;
}
