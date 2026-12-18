// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loops.c - the parts of milan-mediad -Z (loop.h) a host can run:
//   - audio_ring: the PCM itself until audio_ring_on(); then what it held moved into the ring, the writer filling
//     no more than the room, frames in order across the wrap, one negative avail() per PCM overrun, the pitch and
//     the close passed on; a writer thread and a reader thread, a million frames in order;
//   - rtc_poll_socket_map: the map that has TX channel 3 served by RX flow 3's NAPI, and none that does not fit;
//     rtc_poll_prepare_step: what goes in before the sockets bind. The order itself (map and flag, the listener's
//     bind, the talker's bind, the NAPI id check) needs the am65-cpsw driver: a NAPI renumbered by napi_disable/
//     napi_enable and by an RX restart on a zero-copy bind, which no host interface (veth) has; the board checks it;
//   - rtc_poll_fallback_prio: the priority the talker's NAPI thread is read back against (avb-irq.sh places it),
//     the listener's or under the listener loop, 0 at or above it; RTC_POLL_SOCKET_HOLDOFF_NS past a send period
//     and a tick's ktimers burst, many times over;
//   - loop_work / loop_stats: p50, p99.9 and max of the work per slot, per interval;
//   - loop_follow: no loop, or a loop not on, leaves the thread as it is; on without a socket fails, with errno;
//   - gptp_spin_until: returns at its time, and at once for a time past.

#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/audio_ring.h"
#include "../src/gptp_time.h"
#include "../src/loop.h"
#include "../src/rtc_poll.h"

static int failures;

#define CHECK(cond, ...) \
	do { \
		if (!(cond)) { \
			failures++; \
			printf("%s:%d: ", __FILE__, __LINE__); \
			printf(__VA_ARGS__); \
			printf("\n"); \
		} \
	} while (0)

#define CH 4u

// A PCM that holds `made - taken` frames of a ramp: sample c of frame f is f * CH + c
struct fake {
	struct audio_src src;
	_Atomic uint64_t made;
	uint64_t taken;
	unsigned step;          // frames more at each avail() (the threaded test), 0 for none
	int xrun_once;
	long pitch;
	int closed;
};

static long fake_avail(struct audio_src *s)
{
	struct fake *f = (struct fake *)s;
	if (f->xrun_once) {
		f->xrun_once = 0;
		return -1;
	}
	if (f->step) {
		atomic_fetch_add(&f->made, f->step);
	}
	return (long)(atomic_load(&f->made) - f->taken);
}

static long fake_read(struct audio_src *s, int32_t *buf, unsigned frames)
{
	struct fake *f = (struct fake *)s;
	uint64_t have = atomic_load(&f->made) - f->taken;
	unsigned n = have < frames ? (unsigned)have : frames;
	for (unsigned i = 0; i < n; ++i) {
		for (unsigned c = 0; c < CH; ++c) {
			buf[i * CH + c] = (int32_t)((f->taken + i) * CH + c);
		}
	}
	f->taken += n;
	return (long)n;
}

static int fake_pitch(struct audio_src *s, long pitch)
{
	((struct fake *)s)->pitch = pitch;
	return 0;
}

static void fake_close(struct audio_src *s)
{
	((struct fake *)s)->closed = 1;
}

static void fake_init(struct fake *f, unsigned long buffer_frames)
{
	memset(f, 0, sizeof *f);
	f->src = (struct audio_src){.avail = fake_avail, .read = fake_read, .set_pitch = fake_pitch,
				    .close = fake_close, .channels = CH, .pitch_min = 999000, .pitch_max = 1001000,
				    .buffer_frames = buffer_frames};
}

// `n` frames from the source, which must continue the ramp from frame *next
static int take(struct audio_src *s, unsigned n, uint64_t *next)
{
	int32_t buf[64 * CH];
	long got = s->read(s, buf, n);
	if (got != (long)n) {
		return 0;
	}
	for (unsigned i = 0; i < n; ++i) {
		for (unsigned c = 0; c < CH; ++c) {
			if (buf[i * CH + c] != (int32_t)((*next + i) * CH + c)) {
				return 0;
			}
		}
	}
	*next += n;
	return 1;
}

static void ring_single(void)
{
	static struct fake f;
	fake_init(&f, 0);
	struct audio_src *r = audio_ring_open(&f.src, 200);
	CHECK(r != NULL, "audio_ring_open: %s", strerror(errno));
	if (r == NULL) {
		return;
	}
	CHECK(r->channels == CH && r->pitch_min == 999000 && r->pitch_max == 1001000, "the source's description");
	uint64_t next = 0;
	// before audio_ring_on: the PCM itself, and the writer does nothing
	atomic_store(&f.made, 30);
	CHECK(r->avail(r) == 30, "off: the PCM's avail, %ld", r->avail(r));
	CHECK(take(r, 6, &next), "off: the PCM's frames");
	audio_ring_fill(r);
	CHECK(f.taken == 6, "off: the writer took %llu frames", (unsigned long long)f.taken);
	// on: what the PCM holds is moved into the ring at once
	audio_ring_on(r);
	CHECK(f.taken == 30 && r->avail(r) == 24, "on: the PCM's 24 frames in the ring (%llu taken, avail %ld)",
	      (unsigned long long)f.taken, r->avail(r));
	// the writer fills no more than the room: 256 frames (200 rounded up)
	atomic_store(&f.made, 1000);
	audio_ring_fill(r);
	CHECK(r->avail(r) == 256, "full ring: avail %ld", r->avail(r));
	CHECK(f.taken == 30 + 232, "the writer took %llu frames, the room", (unsigned long long)f.taken);
	// across the wrap, many times, in order
	int ok = 1;
	for (unsigned k = 0; k < 2000u && ok; ++k) {
		ok = take(r, 6, &next);
		if (k % 3u == 0u) {
			atomic_fetch_add(&f.made, 20);
			audio_ring_fill(r);
		}
	}
	CHECK(ok, "frames in order across the wrap, up to frame %llu", (unsigned long long)next);
	// an overrun of the PCM: one negative avail, then the frames as before
	f.xrun_once = 1;
	audio_ring_fill(r);
	CHECK(r->avail(r) < 0, "an overrun reaches the reader");
	CHECK(r->avail(r) >= 0, "once");
	// the pitch and the close go to the PCM
	CHECK(r->set_pitch(r, 1000100) == 0 && f.pitch == 1000100, "the pitch goes to the PCM");
	audio_ring_on(r);       // a second call does nothing
	CHECK(take(r, 6, &next), "after a second audio_ring_on");
	r->close(r);
	CHECK(f.closed, "the close closes the PCM");
	CHECK(audio_ring_open(NULL, 64) == NULL && errno == EINVAL, "no source");
}

// the playout thread's side: fills until told to stop
static atomic_bool writer_stop;
static void *writer(void *arg)
{
	struct audio_src *r = arg;
	while (!atomic_load(&writer_stop)) {
		audio_ring_fill(r);
	}
	return NULL;
}

static void ring_threads(void)
{
	static struct fake f;
	fake_init(&f, 128);
	f.step = 7;
	struct audio_src *r = audio_ring_open(&f.src, 64);
	if (r == NULL) {
		CHECK(0, "audio_ring_open: %s", strerror(errno));
		return;
	}
	audio_ring_on(r);
	pthread_t t;
	pthread_create(&t, NULL, writer, r);
	uint64_t next = 0;
	int ok = 1;
	while (next < 1000000u && ok) {
		long a = r->avail(r);
		if (a >= 6) {
			ok = take(r, 6, &next);
		}
	}
	atomic_store(&writer_stop, true);
	pthread_join(t, NULL);
	CHECK(ok, "a writer and a reader thread: frames in order up to frame %llu", (unsigned long long)next);
	r->close(r);
}

static void socket_map(void)
{
	char buf[64];
	CHECK(rtc_poll_socket_map(3, 8, buf, sizeof buf) && strcmp(buf, "-1,-1,-1,3,-1,-1,-1,-1") == 0,
	      "queue 3 of 8: %s", buf);
	CHECK(rtc_poll_socket_map(0, 1, buf, sizeof buf) && strcmp(buf, "0") == 0, "queue 0 of 1: %s", buf);
	CHECK(!rtc_poll_socket_map(8, 8, buf, sizeof buf), "a queue past the channels");
	CHECK(!rtc_poll_socket_map(-1, 8, buf, sizeof buf), "no queue");
	CHECK(!rtc_poll_socket_map(3, 8, buf, 10), "a map that does not fit");

	// before the binds: the map then the flag; the flag alone; nothing; never a map under a flag already on (the
	// driver would keep the old one)
	const char *want = "-1,-1,-1,3,-1,-1,-1,-1";
	CHECK(rtc_poll_prepare_step("4,6,5,2,-1,-1,-1,-1", false, want) == RTC_POLL_PREP_MAP_FLAG, "the default map");
	CHECK(rtc_poll_prepare_step(want, false, want) == RTC_POLL_PREP_FLAG, "the map in place, the flag off");
	CHECK(rtc_poll_prepare_step(want, true, want) == RTC_POLL_PREP_NONE, "both in place");
	CHECK(rtc_poll_prepare_step("4,6,5,2,-1,-1,-1,-1", true, want) == RTC_POLL_PREP_REFUSE, "the flag on, another map");
}

static void fallback(void)
{
	// the board: talker loop 70, the listener's NAPI thread FIFO 68 (avb-irq.sh), the talker's SCHED_OTHER
	CHECK(rtc_poll_fallback_prio(SCHED_OTHER, 0, SCHED_FIFO, 68, 70) == 68, "the listener's 68");
	CHECK(rtc_poll_fallback_prio(SCHED_OTHER, 0, SCHED_RR, 40, 70) == 40, "the listener's RR 40");
	CHECK(rtc_poll_fallback_prio(SCHED_OTHER, 0, SCHED_OTHER, 0, 70) == 68, "the listener's not real-time: 70 - 2");
	CHECK(rtc_poll_fallback_prio(SCHED_BATCH, 0, SCHED_OTHER, 0, 2) == 1, "-P 2: at least 1");
	CHECK(rtc_poll_fallback_prio(SCHED_FIFO, 50, SCHED_FIFO, 68, 70) == 68, "FIFO 50: 68 wanted");
	CHECK(rtc_poll_fallback_prio(SCHED_FIFO, 68, SCHED_FIFO, 68, 70) == 0, "already at 68: left");
	CHECK(rtc_poll_fallback_prio(SCHED_FIFO, 71, SCHED_FIFO, 68, 70) == 0, "FIFO 71: above, nothing wanted");

	// the hold-off: a send every 125 us, a tick's ktimers burst up to 70 us (arm L trace), with room for many
	const unsigned send_ns = 125000u, burst_ns = 70000u;
	CHECK(RTC_POLL_SOCKET_HOLDOFF_NS >= 10u * (send_ns + burst_ns), "hold-off %u ns", RTC_POLL_SOCKET_HOLDOFF_NS);
	CHECK(RTC_POLL_SOCKET_HOLDOFF_NS <= 10000000u, "hold-off %u ns: a stopped loop hands over within 10 ms",
	      RTC_POLL_SOCKET_HOLDOFF_NS);
}

static void stats(void)
{
	static struct loop l;
	struct loop_snap snap;
	struct loop_stats st;
	memset(&snap, 0, sizeof snap);
	for (unsigned i = 0; i < 1000u; ++i) {
		loop_work(&l, 10500);
	}
	loop_work(&l, 300000);
	loop_work(&l, 200400);
	loop_work(&l, -5);
	loop_stats(&l, &snap, &st);
	CHECK(st.passes == 1003u, "passes %llu", (unsigned long long)st.passes);
	CHECK(st.p50_us == 11u, "p50 %u us", st.p50_us);
	CHECK(st.p999_us == 201u, "p99.9 %u us", st.p999_us);
	CHECK(st.max_ns == 300000u, "max %llu ns", (unsigned long long)st.max_ns);
	CHECK(atomic_load(&l.bins[LOOP_BINS - 1u]) == 1u, "300 us in the last bin");
	loop_stats(&l, &snap, &st);
	CHECK(st.passes == 0u && st.p50_us == 0u && st.p999_us == 0u && st.max_ns == 300000u,
	      "an interval with no pass: %llu passes, p50 %u, p99.9 %u, max since the start %llu",
	      (unsigned long long)st.passes, st.p50_us, st.p999_us, (unsigned long long)st.max_ns);
}

static void follow(void)
{
	static struct loop l;
	CHECK(!loop_follow(NULL, NULL), "no loop");
	CHECK(!loop_follow(&l, NULL) && atomic_load(&l.busy) == LOOP_BUSY_NO, "pending: as it is");
	atomic_store(&l.mode, LOOP_ON);
	CHECK(!loop_follow(&l, NULL), "on without a socket");
	CHECK(atomic_load(&l.busy) == LOOP_BUSY_FAILED && atomic_load(&l.err) == ENODEV, "failed, ENODEV: %d %d",
	      atomic_load(&l.busy), atomic_load(&l.err));
	CHECK(!loop_follow(&l, NULL) && atomic_load(&l.busy) == LOOP_BUSY_FAILED, "and stays failed");
	loop_publish(&l, NULL);
	CHECK(atomic_load(&l.published) && atomic_load(&l.tid) > 0 && atomic_load(&l.napi_id) == 0u,
	      "published: tid %d, NAPI %u", atomic_load(&l.tid), atomic_load(&l.napi_id));
}

static void spin(void)
{
	struct gptp_time g;
	gptp_time_init(&g);
	int64_t t = gptp_now(&g) + 300000;
	int64_t ahead = gptp_spin_until(&g, t);
	CHECK(ahead > 0 && ahead <= 300000, "ahead %lld", (long long)ahead);
	CHECK(gptp_now(&g) >= t, "ended %lld ns before its time", (long long)(t - gptp_now(&g)));
	t = gptp_now(&g) - 1000;
	CHECK(gptp_spin_until(&g, t) <= -1000, "a time past: at once");
}

int main(void)
{
	ring_single();
	ring_threads();
	socket_map();
	fallback();
	stats();
	follow();
	spin();
	if (failures != 0) {
		printf("test_loops: %d FAILED\n", failures);
		return 1;
	}
	printf("test_loops: OK\n");
	return 0;
}
