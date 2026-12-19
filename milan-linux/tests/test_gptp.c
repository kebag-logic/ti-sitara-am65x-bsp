// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_gptp.c - the media plane's gPTP time model (gptp_time) and the reader
// of flexptpd's status block (gptp_shm).
//
//   - the model follows a PHC running 36.9 ppm fast, measured once a second
//     with +/-200 ns of read noise: between measurements it stays within
//     250 ns of the PHC;
//   - a 1 ms step of the PHC is detected, and the model is back within 500 ns
//     two measurements later;
//   - the steps flexptpd counts are the model's jumps: each once, whatever its
//     size, with the time that has it, also when it comes during a measurement
//     or the model's own error hides it; a miss with no count is none;
//   - a writer stopped in the middle of publishing a model (the calibrating
//     thread preempted) does not hold up a reader: it reads the model of before
//     at once, as the real-time threads must;
//   - the status block reads back what was written, its path trace whole in
//     layout 3 (63 entries) and in an earlier flexptpd's layout 2; a layout 2
//     count past its 17 entries reads as no path; another layout, or a
//     writer stuck mid-update, reads as nothing;
//   - flexptpd's count of the PHC's steps, in the block's header: read as a
//     step begins and once it is done, with no follow in between; a block
//     flexptpd has not finished making is not taken; its new block, once it
//     restarts, and zeros, once it is gone, are mapped in the same place.

#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/ptp_clock.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include "gptp_shm.h"
#include "gptp_time.h"

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

// ---- the time model ----

#define PHC_RATE (1.0 + 36.9e-6)
#define PHC_BASE 1000000000000000000ll  // the PHC at mono 0
#define NOISE_NS 200

static int64_t phc_at(int64_t mono, int64_t step)
{
	return PHC_BASE + (int64_t)((double)mono * PHC_RATE) + step;
}

static int64_t noise(void)
{
	return (rand() % (2 * NOISE_NS + 1)) - NOISE_NS;
}

// The worst |model - PHC| at 10 points between two measurements.
static int64_t worst_between(const struct gptp_time *g, int64_t from, int64_t step)
{
	int64_t worst = 0;

	for (int k = 1; k <= 10; ++k) {
		int64_t mono = from + k * 100000000ll;
		int64_t err = gptp_at(g, mono) - phc_at(mono, step);

		if (err < 0) {
			err = -err;
		}
		if (err > worst) {
			worst = err;
		}
	}

	return worst;
}

static void test_model(void)
{
	struct gptp_time g;
	gptp_time_init(&g);

	srand(1);

	// 40 measurements, one a second
	int64_t worst = 0;
	int64_t mono = 5000000000ll;

	for (int i = 0; i < 40; ++i, mono += 1000000000ll) {
		gptp_time_feed(&g, mono, phc_at(mono, 0) + noise(), 0);

		// once the window is full, between this measurement and the next
		if (i >= GPTP_RATE_WINDOW) {
			int64_t w = worst_between(&g, mono, 0);
			worst = w > worst ? w : worst;
		}
	}

	char detail[128];
	snprintf(detail, sizeof detail, "worst %lld ns (limit 250), rate %+.3f ppm (PHC %+.3f)",
		 (long long)worst, (gptp_time_rate(&g) - 1.0) * 1e6, (PHC_RATE - 1.0) * 1e6);
	check("model: within 250 ns of a PHC 36.9 ppm fast, between measurements", worst <= 250, detail);

	// the PHC steps by 1 ms
	int64_t step = 1000000;
	uint32_t steps = g.steps;

	gptp_time_feed(&g, mono, phc_at(mono, step) + noise(), 0);
	mono += 1000000000ll;

	snprintf(detail, sizeof detail, "steps %u -> %u, residual %lld ns", steps, g.steps, (long long)g.residual_ns);
	check("model: a 1 ms PHC step is detected", g.steps == steps + 1, detail);

	gptp_time_feed(&g, mono, phc_at(mono, step) + noise(), 0);
	mono += 1000000000ll;
	gptp_time_feed(&g, mono, phc_at(mono, step) + noise(), 0);

	worst = worst_between(&g, mono, step);
	snprintf(detail, sizeof detail, "worst %lld ns (limit 500) two measurements later", (long long)worst);
	check("model: back after the step", worst <= 500, detail);
}

// flexptpd's first lock steps the PHC, by days, right after the daemon's first
// measurement: the step must not become a rate. A model that fits a line through
// the step runs about a million times fast, and every deadline set in gPTP time
// then lies days ahead.
static void test_first_step(void)
{
	struct gptp_time g;
	gptp_time_init(&g);

	srand(2);
	int64_t step = 12ll * 86400 * 1000000000ll;
	int64_t mono = 5000000000ll;

	gptp_time_feed(&g, mono, phc_at(mono, 0) + noise(), 0);
	mono += 1000000000ll;
	gptp_time_feed(&g, mono, phc_at(mono, step) + noise(), 0);

	char detail[160];
	int64_t err = gptp_at(&g, mono + 500000000ll) - phc_at(mono + 500000000ll, step);
	snprintf(detail, sizeof detail, "steps %u, rate %+.3f ppm, error 0.5 s on %lld ns", g.steps,
		 (gptp_time_rate(&g) - 1.0) * 1e6, (long long)err);
	check("model: a 12-day step at the second measurement is a step, not a rate",
	      g.steps == 1 && err < 1000000 && err > -1000000, detail);

	// and the second measurement of an unstepped PHC is not taken for a step
	gptp_time_init(&g);
	mono = 5000000000ll;
	gptp_time_feed(&g, mono, phc_at(mono, 0) + noise(), 0);
	mono += 1000000000ll;
	gptp_time_feed(&g, mono, phc_at(mono, 0) + noise(), 0);
	snprintf(detail, sizeof detail, "steps %u, residual %lld ns", g.steps, (long long)g.residual_ns);
	check("model: a PHC 36.9 ppm fast is no step at the second measurement", g.steps == 0, detail);
}

// ---- the jumps: the steps flexptpd counts, once a measurement has them ----

// A model on the page `b`, measured ten times, ten a second, at a count of 2.
static int64_t steady(struct gptp_time *g, struct gptp_shm_block *b)
{
	gptp_time_init(g);
	memset(b, 0, sizeof *b);
	b->steps = 2;
	g->step_page = b;
	g->step_ino = 1;                // a block, not the page of zeros
	srand(3);

	int64_t mono = 5000000000ll;
	for (int i = 0; i < 10; ++i, mono += 100000000ll) {
		gptp_time_feed(g, mono, phc_at(mono, 0) + noise(), 2);
	}
	return mono;
}

static void test_jumps(void)
{
	static struct gptp_shm_block b;
	struct gptp_time g;
	char detail[128];
	int64_t mono = steady(&g, &b);

	uint32_t jumps;
	gptp_at_jumps(&g, mono, &jumps);
	snprintf(detail, sizeof detail, "jumps %u", jumps);
	check("jumps: the steps counted before the first measurement are none", jumps == 0, detail);

	// each step at one measurement, the next one step later
	static const int64_t moves[] = {10000, -10000, 150000, -150000, 12000000, -60000000};
	int64_t step = 0;
	uint32_t count = 2;
	for (unsigned i = 0; i < sizeof moves / sizeof moves[0]; ++i, mono += 100000000ll) {
		step += moves[i];
		count += 2;
		gptp_time_feed(&g, mono, phc_at(mono, step) + noise(), count);
		int64_t err = gptp_at_jumps(&g, mono, &jumps) - phc_at(mono, step);
		double ppm = (gptp_time_rate(&g) - 1.0) * 1e6;
		char what[96];
		snprintf(what, sizeof what, "jumps: a counted step of %+lld us is one, with its time, and no rate",
			 (long long)moves[i] / 1000);
		snprintf(detail, sizeof detail, "jumps %u, %+lld ns from the PHC, rate %+.1f ppm", jumps, (long long)err, ppm);
		check(what, jumps == i + 1u && llabs(err) <= NOISE_NS && ppm > 30 && ppm < 45, detail);
	}

	gptp_time_feed(&g, mono, phc_at(mono, step) + noise(), count);
	check("jumps: the same count again is none", gptp_time_jumps(&g) == jumps, "");

	mono = steady(&g, &b);
	gptp_time_feed(&g, mono, phc_at(mono, 1000000), 2);
	snprintf(detail, sizeof detail, "steps %u, jumps %u", g.steps, gptp_time_jumps(&g));
	check("jumps: a miss with no count is a step of the model's, and none", g.steps == 1 && gptp_time_jumps(&g) == 0, detail);

	// the PHC ran off the model, and a step brought it back to 1 us
	mono = steady(&g, &b);
	gptp_time_feed(&g, mono, gptp_at(&g, mono) + 1000, 4);
	snprintf(detail, sizeof detail, "residual %lld ns, jumps %u", (long long)g.residual_ns, gptp_time_jumps(&g));
	check("jumps: a counted step that the model's own error hides is one", gptp_time_jumps(&g) == 1, detail);

	mono = steady(&g, &b);
	gptp_time_feed(&g, mono, phc_at(mono, 0), 6);
	check("jumps: two steps between two measurements are one", gptp_time_jumps(&g) == 1, "");

	// milan-mediad started after flexptpd's steps: no rate yet, and 37 us of drift to the second measurement
	memset(&b, 0, sizeof b);
	gptp_time_init(&g);
	gptp_time_feed(&g, 5000000000ll, phc_at(5000000000ll, 0), 0);
	g.step_page = &b;
	g.step_ino = 1;
	gptp_time_feed(&g, 6000000000ll, phc_at(6000000000ll, 0), 2);
	check("jumps: steps before the start are none, the rate yet unknown", gptp_time_jumps(&g) == 0 && g.steps == 0, "");

	// a block mapped with steps in it: only a miss tells that one is new
	mono = steady(&g, &b);
	g.phc_steps_known = false;
	gptp_time_feed(&g, mono, phc_at(mono, 0) + noise(), 8);
	check("jumps: another block's count, the time as it was, is none", gptp_time_jumps(&g) == 0, "");
	g.phc_steps_known = false;
	mono += 100000000ll;
	gptp_time_feed(&g, mono, phc_at(mono, 12000000) + noise(), 2);
	check("jumps: another block's count, the time moved, is one", gptp_time_jumps(&g) == 1, "");
}

// gptp_time_calibrate() itself, its system call answered here (the build wraps ioctl): the PHC read while flexptpd
// steps it.
static struct {
	struct gptp_shm_block b;
	int64_t mono, step;
	int begin, done;                // the read at which the step begins and the one at which it is done, 0: none
	int reads;
} phc;

int __wrap_ioctl(int fd, unsigned long request, void *arg);
int __wrap_ioctl(int fd, unsigned long request, void *arg)
{
	(void)fd;
	(void)request;
	struct ptp_sys_offset_extended *ext = arg;
	phc.reads++;
	if (phc.reads == phc.begin) {
		phc.b.steps++;
	}
	if (phc.reads == phc.done) {
		phc.step += 12000000;
		phc.b.steps++;
	}
	for (unsigned i = 0; i < ext->n_samples; ++i) {
		int64_t mono = phc.mono + 1000 * i, at = phc_at(mono, phc.step);
		ext->ts[i][0] = (struct ptp_clock_time){.sec = mono / 1000000000, .nsec = (uint32_t)(mono % 1000000000)};
		ext->ts[i][1] = (struct ptp_clock_time){.sec = at / 1000000000, .nsec = (uint32_t)(at % 1000000000)};
		ext->ts[i][2] = ext->ts[i][0];
	}
	return 0;
}

static void test_calibrate(void)
{
	static const struct {
		const char *what;
		int begin, done;
		int calls;              // of gptp_time_calibrate() from the step on, 0.1 s apart
		uint32_t jumps;
	} cases[] = {
		{"calibrate: a step begun and done during a read is one jump", 1, 1, 3, 1},
		{"calibrate: a step over two reads is one jump", 1, 2, 3, 1},
		{"calibrate: a step over two calls puts the first off and is one jump", 1, 5, 3, 1},
	};
	for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
		struct gptp_time g;
		gptp_time_init(&g);
		memset(&phc, 0, sizeof phc);
		g.phc_fd = 0;           // never used: the call is wrapped
		g.step_page = &phc.b;
		g.step_ino = 1;
		phc.mono = 5000000000ll;
		for (int k = 0; k < 10; ++k, phc.mono += 100000000ll) {
			gptp_time_calibrate(&g);
		}
		phc.reads = 0;
		phc.begin = cases[i].begin;
		phc.done = cases[i].done;
		bool mixed = false;
		for (int k = 0; k < cases[i].calls; ++k, phc.mono += 100000000ll) {
			gptp_time_calibrate(&g);
			// the model has the step's time and its jump, or neither
			uint32_t jumps;
			int64_t moved = gptp_at_jumps(&g, phc.mono, &jumps) - phc_at(phc.mono, 0);
			mixed = mixed || (moved > 6000000) != (jumps == 1u);
		}
		char detail[128];
		snprintf(detail, sizeof detail, "jumps %u, reads %d%s", gptp_time_jumps(&g), phc.reads,
			 mixed ? ", a time without its jump" : "");
		check(cases[i].what, gptp_time_jumps(&g) == cases[i].jumps && !mixed, detail);
	}

	// flexptpd stopped for good in a step: the second call measures all the same
	struct gptp_time g;
	gptp_time_init(&g);
	memset(&phc, 0, sizeof phc);
	g.phc_fd = 0;
	g.step_page = &phc.b;
	g.step_ino = 1;
	phc.mono = 5000000000ll;
	gptp_time_calibrate(&g);
	phc.b.steps = 3;
	gptp_time_calibrate(&g);
	phc.mono += 1000000000ll;
	gptp_time_calibrate(&g);
	check("calibrate: a flexptpd stopped in a step puts off one call only", g.phc_steps == 3u, "");
}

// Readers at full speed while the writer publishes: each time must be the one of its jumps. Model k is k ms ahead.
#define RACES 200000
struct racer {
	const struct gptp_time *g;
	_Atomic bool stop;
	unsigned long reads, torn;
};

static void *read_all(void *arg)
{
	struct racer *r = arg;
	while (!atomic_load_explicit(&r->stop, memory_order_relaxed)) {
		uint32_t jumps;
		int64_t t = gptp_at_jumps(r->g, 0, &jumps);
		r->torn += t != PHC_BASE + (int64_t)jumps * 1000000;
		r->reads++;
	}
	return NULL;
}

static void test_reader_race(void)
{
	static struct gptp_shm_block b;
	struct gptp_time g;
	gptp_time_init(&g);
	g.step_page = &b;
	g.step_ino = 1;
	gptp_time_feed(&g, 0, PHC_BASE, 0);

	struct racer r = {.g = &g};
	pthread_t t;
	pthread_create(&t, NULL, read_all, &r);
	for (uint32_t k = 1; k <= RACES; ++k) {
		gptp_time_feed(&g, 0, PHC_BASE + (int64_t)k * 1000000, 2u * k);
	}
	atomic_store(&r.stop, true);
	pthread_join(t, NULL);

	char detail[128];
	snprintf(detail, sizeof detail, "%lu of %lu reads", r.torn, r.reads);
	check("model: a time never comes with another model's jumps", r.torn == 0 && gptp_time_jumps(&g) == RACES, detail);
}

// ---- a reader while the writer is stopped mid-publish ----

struct reader {
	const struct gptp_time *g;
	int64_t mono;
	int64_t value;
	_Atomic int done;
};

static void *read_once(void *arg)
{
	struct reader *r = arg;

	r->value = gptp_at(r->g, r->mono);
	atomic_store(&r->done, 1);
	return NULL;
}

// gPTP time is read by the talker, the listeners and the playout, each SCHED_FIFO on an isolated core, and
// written once a second by an ordinary thread. That writer can be preempted half way through a publish; the
// readers must not wait for it, since a reader that spins keeps its core from everything below its priority
// (on the bridge: the USB controller's interrupt thread beside the playout).
static void test_writer_stopped(void)
{
	struct gptp_time g;
	gptp_time_init(&g);
	int64_t mono = 0;

	for (int i = 0; i < 4; ++i, mono += 1000000000ll) {
		gptp_time_feed(&g, mono, phc_at(mono, 0), 0);
	}
	int64_t at = mono + 500000000ll;
	int64_t before = gptp_at(&g, at);

	// the writer's first step of a publish (its sequence count made odd), and no more: as far as it gets
	// before it is preempted
	atomic_fetch_add_explicit(&g.seq, 1u, memory_order_release);

	struct reader r = {.g = &g, .mono = at};
	pthread_t t;
	pthread_create(&t, NULL, read_once, &r);
	struct timespec wait = {0, 100000000};
	nanosleep(&wait, NULL);
	int done = atomic_load(&r.done);

	// the writer's last step, so a reader that waited for it ends and the test with it
	atomic_fetch_add_explicit(&g.seq, 1u, memory_order_release);
	pthread_join(t, NULL);

	char detail[128];
	snprintf(detail, sizeof detail, "%s within 100 ms, %+lld ns from the model of before", done ? "read" : "NOT read",
		 (long long)(r.value - before));
	check("model: a writer stopped mid-publish does not hold up a reader", done && r.value == before, detail);
}

// ---- the status block ----

static struct gptp_shm_block *make_block(const char *name)
{
	char path[80];
	snprintf(path, sizeof path, "/%s", name);

	int fd = shm_open(path, O_RDWR | O_CREAT | O_TRUNC, 0600);
	if (fd < 0 || ftruncate(fd, sizeof(struct gptp_shm_block)) != 0) {
		perror("shm");
		exit(2);
	}

	void *p = mmap(NULL, sizeof(struct gptp_shm_block), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	close(fd);

	if (p == MAP_FAILED) {
		perror("mmap");
		exit(2);
	}

	return p;
}

// ---- flexptpd's count of the PHC's steps ----

static void test_step_watch(void)
{
	char name[64], path[80], detail[160];
	snprintf(name, sizeof name, "flexptpd-test-steps-%d", (int)getpid());
	snprintf(path, sizeof path, "/%s", name);
	shm_unlink(path);

	struct gptp_time g;
	gptp_time_init(&g);
	check("steps: no watch reads 0", gptp_phc_steps(&g) == 0u, "gptp_time_init() alone");

	int rc = gptp_time_watch(&g, name);
	const void *page = g.step_page;
	snprintf(detail, sizeof detail, "gptp_time_watch %d, reads %u", rc, gptp_phc_steps(&g));
	check("steps: a watch with no block yet reads 0", rc == 0 && page != NULL && gptp_phc_steps(&g) == 0u, detail);

	// flexptpd sizes its block, then writes the header, its magic last
	struct gptp_shm_block *b = make_block(name);
	b->steps = 7u;
	bool moved = gptp_time_watch_follow(&g);
	snprintf(detail, sizeof detail, "follow %d, reads %u", moved, gptp_phc_steps(&g));
	check("steps: a block not yet made (no magic) is not taken", !moved && gptp_phc_steps(&g) == 0u, detail);
	memcpy(b->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC);
	moved = gptp_time_watch_follow(&g);
	snprintf(detail, sizeof detail, "follow %d, reads %u, page %s", moved, gptp_phc_steps(&g),
		 g.step_page == page ? "in place" : "moved");
	check("steps: the block once made: mapped in place of the zeros, its count read",
	      moved && gptp_phc_steps(&g) == 7u && g.step_page == page, detail);

	// a step as flexptpd makes it: one more as it begins, one more once done
	__atomic_add_fetch(&b->steps, 1u, __ATOMIC_RELEASE);
	uint32_t during = gptp_phc_steps(&g);
	__atomic_add_fetch(&b->steps, 1u, __ATOMIC_RELEASE);
	snprintf(detail, sizeof detail, "%u while it is made, %u after", during, gptp_phc_steps(&g));
	check("steps: a step read at once, odd while it is made, with no follow in between",
	      during == 8u && gptp_phc_steps(&g) == 9u, detail);
	check("steps: the same block at the next follow: nothing to map", !gptp_time_watch_follow(&g), "");

	// flexptpd restarted: its block removed and made anew, another file, counting from 0
	munmap(b, sizeof *b);
	shm_unlink(path);
	b = make_block(name);
	memcpy(b->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC);
	moved = gptp_time_watch_follow(&g);
	snprintf(detail, sizeof detail, "follow %d, reads %u, page %s", moved, gptp_phc_steps(&g),
		 g.step_page == page ? "in place" : "moved");
	check("steps: flexptpd's new block once it restarted: mapped in place, its count read (9 -> 0, a change)",
	      moved && gptp_phc_steps(&g) == 0u && g.step_page == page, detail);
	b->steps = 4u;
	during = gptp_phc_steps(&g);

	// flexptpd stopped: its block removed
	munmap(b, sizeof *b);
	shm_unlink(path);
	moved = gptp_time_watch_follow(&g);
	snprintf(detail, sizeof detail, "%u before; follow %d, reads %u, page %s", during, moved, gptp_phc_steps(&g),
		 g.step_page == page ? "in place" : "moved");
	check("steps: the block gone: zeros in place", during == 4u && moved && gptp_phc_steps(&g) == 0u &&
	      g.step_page == page, detail);

	gptp_time_close(&g);
}

// ---- what flexptpd shows of gPTP time ----

static void test_own(void)
{
	char name[64], path[80];
	snprintf(name, sizeof name, "flexptpd-test-own-%d", (int)getpid());
	snprintf(path, sizeof path, "/%s", name);
	shm_unlink(path);

	struct gptp_time g;
	gptp_time_init(&g);
	check("own identity: 0 with no watch", gptp_own_identity(&g) == 0u, "");
	gptp_time_watch(&g, name);
	check("own identity: 0 with no block", gptp_own_identity(&g) == 0u, "");

	struct gptp_shm_block *b = make_block(name);
	memcpy(b->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC);
	gptp_time_watch_follow(&g);
	b->seq = 2;
	b->status.own_identity = 0x044707fffe2dbffcull;
	check("own identity: the block's", gptp_own_identity(&g) == 0x044707fffe2dbffcull, "");
	b->magic[0] ^= 1u;
	check("own identity: 0 from a block of another layout", gptp_own_identity(&g) == 0u, "");
	b->magic[0] ^= 1u;
	b->seq = 3;
	check("own identity: 0 while the writer is mid-copy", gptp_own_identity(&g) == 0u, "");

	munmap(b, sizeof *b);
	shm_unlink(path);
	gptp_time_close(&g);
}

static void test_shm(void)
{
	char name[64];
	snprintf(name, sizeof name, "flexptpd-test-gptp-%d", (int)getpid());

	struct gptp_shm_block *b = make_block(name);

	memcpy(b->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC);
	b->layout = GPTP_SHM_LAYOUT;
	b->size = sizeof(struct gptp_status);
	b->seq = 2;
	b->status.port_state = GPTP_PORT_SLAVE;
	b->status.as_capable = 1;
	b->status.gm_identity = 0x0a0000fffe000001ull;
	b->status.own_identity = 0x044707fffe2dbffcull;
	b->status.mean_link_delay_ns = 203;

	struct gptp_shm g;
	gptp_shm_open(&g, name);

	struct gptp_status st;
	int ok = gptp_shm_read(&g, &st) &&
		 st.gm_identity == 0x0a0000fffe000001ull &&
		 st.mean_link_delay_ns == 203 &&
		 st.port_state == GPTP_PORT_SLAVE;
	check("status block: reads back what was written", ok, "SLAVE, the bench grandmaster, 203 ns");

	// no grandmaster: we are our own time base
	b->status.gm_identity = 0;
	ok = gptp_shm_read(&g, &st) && gptp_status_grandmaster(&st) == 0x044707fffe2dbffcull;
	check("status block: no grandmaster reads as our own identity", ok, "");

	// the path trace: layout 3 holds 63 entries, the most one GET_AS_PATH carries
	b->status.path_trace_n = GPTP_PATH_MAX;
	for (unsigned k = 0; k < GPTP_PATH_MAX; ++k) {
		b->status.path_trace[k] = 0x0a0000fffe0c0000ull + k;
	}
	ok = gptp_shm_read(&g, &st) && st.path_trace_n == GPTP_PATH_MAX && st.path_trace[62] == 0x0a0000fffe0c003eull;
	check("status block: layout 3's path trace reads whole, 63 entries", ok, "");

	// layout 2, an earlier flexptpd's, mapped afresh: 17 entries at most
	gptp_shm_close(&g);
	b->layout = 2;
	b->size = GPTP_SHM_LAYOUT_2_BYTES;
	b->status.path_trace_n = 3;
	ok = gptp_shm_read(&g, &st) && st.path_trace_n == 3 && st.path_trace[2] == 0x0a0000fffe0c0002ull;
	check("status block: layout 2's path trace reads too", ok, "");
	b->status.path_trace_n = 18;
	ok = gptp_shm_read(&g, &st) && st.path_trace_n == 0;
	check("status block: a layout 2 count past its 17 entries reads as no path, never a cut one", ok, "");
	gptp_shm_close(&g);
	b->layout = GPTP_SHM_LAYOUT;
	b->size = sizeof(struct gptp_status);
	b->status.path_trace_n = 0;

	// a writer stuck mid-update
	b->seq = 3;
	check("status block: an odd seq reads as nothing", !gptp_shm_read(&g, &st), "");

	// another layout, mapped afresh
	gptp_shm_close(&g);
	b->seq = 4;
	b->layout = GPTP_SHM_LAYOUT + 1;
	check("status block: another layout reads as nothing", !gptp_shm_read(&g, &st), "");

	gptp_shm_close(&g);
	munmap(b, sizeof *b);

	char path[80];
	snprintf(path, sizeof path, "/%s", name);
	shm_unlink(path);
}

// ---- the sleep until a gPTP time ----

// gptp_sleep_until() measures the wait in gPTP time and sleeps it on CLOCK_MONOTONIC. A gPTP time that advances less
// than the monotonic clock over the wait (the model's rate, a re-anchoring that moved it back, the reads between) ends
// that sleep before `t`; a talker woken so sends a slot's PDUs before the time they are stamped for. Here the model
// runs gPTP time 2 % slower than CLOCK_MONOTONIC_RAW, so a 50 ms wait slept as measured ends 1 ms early, well past
// the host's sleep overshoot. The sleep must still return at `t` or after it.
static void test_sleep_not_early(void)
{
	struct gptp_time g;
	struct timespec ts;
	gptp_time_init(&g);

	clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
	g.phc_fd = 0;                   // gptp_now() reads the model, not this descriptor; never closed here
	g.calibrated = true;
	for (unsigned i = 0; i < 2; ++i) {
		g.model[i].mono_ref = ts_ns(&ts);
		g.model[i].phc_ref = PHC_BASE;
		g.model[i].rate = 0.98;
	}

	int64_t earliest = INT64_MAX;
	for (int i = 0; i < 10; ++i) {
		int64_t t = gptp_now(&g) + 50000000ll;

		gptp_sleep_until(&g, t, 0);
		int64_t d = gptp_now(&g) - t;
		earliest = d < earliest ? d : earliest;
	}

	char detail[128];
	snprintf(detail, sizeof detail, "10 waits of 50 ms on a gPTP time 2 %% slow: the earliest return %+lld ns from t",
		 (long long)earliest);
	check("sleep: never returns before t", earliest >= 0, detail);
}

// A time base that jumped before the sleep began: no sleep, though t is now far ahead.
static void test_sleep_jump(void)
{
	struct gptp_time g;
	struct timespec ts;
	gptp_time_init(&g);
	clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
	g.phc_fd = 0;
	g.calibrated = true;
	for (unsigned i = 0; i < 2; ++i) {
		g.model[i].mono_ref = ts_ns(&ts);
		g.model[i].phc_ref = PHC_BASE;
		g.model[i].jumps = 1;
	}
	int64_t before = gptp_now(&g);
	gptp_sleep_until(&g, before + 200000000ll, 0);
	int64_t took = gptp_now(&g) - before;
	char detail[64];
	snprintf(detail, sizeof detail, "a wait of 200 ms returned after %lld us", (long long)took / 1000);
	check("sleep: none on a time base that jumped since t was set", took < 100000000ll, detail);
}

int main(void)
{
	test_model();
	test_first_step();
	test_jumps();
	test_calibrate();
	test_reader_race();
	test_sleep_jump();
	test_writer_stopped();
	test_shm();
	test_step_watch();
	test_own();
	test_sleep_not_early();

	printf("test_gptp: %s (%d failures)\n", failures == 0 ? "PASS" : "FAIL", failures);
	return failures == 0 ? 0 : 1;
}
