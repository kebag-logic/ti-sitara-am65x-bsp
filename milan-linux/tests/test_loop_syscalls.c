// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loop_syscalls.c - milan-mediad -Z's loops make no system call but their socket's sendto and recvfrom, and so
// wake no thread (loop.h), as the kernel sees it: the real talker (LOOP 1) or listener (LOOP 2) thread runs in busy
// mode under a seccomp filter that traps every other call (syscall_trap.h). The AF_XDP socket is the test's (src/xsk.c
// is not linked): its send and poll each make the one real call, on a datagram socket.
//
// LOOP 1, the talker: an AAF and the CRF output from a capture PCM (alsa-lib's null one) through the audio ring, the
// pace on:
// - the outputs stopped and started while it runs, each of which posts the pitch: no trapped call while it streams,
//   and the pitch reaches the control, written by its own thread;
// - the outputs stopped for a while: the idle wait's calls, and the count in the loop's record (prof_syscalls) is the
//   kernel's, exactly;
// - the plant: the pitch's writer woken by each post (pitch_poll_ms 0), as before fix6: the trap sees the wakes.
// LOOP 2, the listener: an AAF input and the CRF input, stepped inline, rebound every 100 ms while their PDUs come:
// - no trapped call, though each binding is handed to the filter worker, which applies it, and the socket's drops
//   are read (getsockopt) by the worker, not by the loop;
// - the plant: the worker woken by each post (poll_ms 0): the trap sees the wakes.

#define _GNU_SOURCE
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include "syscall_trap.h"

#if LOOP == 1
// the packet socket, which needs CAP_NET_RAW: a datagram one, not bound (the AF_XDP one sends)
#define socket(domain, type, protocol) (socket)(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0)
#define bind(fd, addr, len) 0
#include "../src/talker.c"
#undef socket
#undef bind
#include "../src/audio_ring.h"
#include <alsa/asoundlib.h>
#elif LOOP == 2
static int fixture_setsockopt(int fd, int level, int name, const void *value, socklen_t len);
#define setsockopt fixture_setsockopt
#include "../src/listener.c"
#undef setsockopt
#include "../src/crf.h"
#endif

static int failures;
#define CHECK(cond, ...) \
	do { \
		bool ok_ = (cond); \
		failures += !ok_; \
		printf("[%s] ", ok_ ? "PASS" : "FAIL"); \
		printf(__VA_ARGS__); \
		printf("\n"); \
	} while (0)

static void sleep_ms(unsigned ms)
{
	struct timespec ts = {ms / 1000u, (long)(ms % 1000u) * 1000000L};
	nanosleep(&ts, NULL);
}

// ---- the AF_XDP socket, in the loop thread's calls -----------------------------------------------------------------

struct xsk {
	int fd[2];
};
static struct xsk sock;
static struct loop lp;
static atomic_bool trapped;             // the filter is on the loop thread
static atomic_uint polls;               // its passes since
static atomic_uint kernel_calls;        // calls the kernel trapped, and the last one's number
static atomic_int kernel_last;
static atomic_uint code_calls;          // and the calls the loop's own record has, since the filter

static struct xsk *sock_open(void)
{
	assert(socketpair(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK, 0, sock.fd) == 0);
	return &sock;
}

// once a pass: the filter on at the first one in busy mode, then what both counted so far
static void pass(void)
{
	static __thread uint64_t code0;
	if (!atomic_load(&trapped)) {
		if (atomic_load(&lp.busy) != LOOP_BUSY_YES) {
			return;
		}
		static const int allow[] = {SYS_sendto, SYS_recvfrom};
		trap_syscalls(allow, 2);
		trap_calls = 0;
		code0 = atomic_load(&lp.prof.syscalls);
		atomic_store(&trapped, true);
	}
	atomic_store(&code_calls, (unsigned)(atomic_load(&lp.prof.syscalls) - code0));
	atomic_store(&kernel_last, trap_last);
	atomic_store(&kernel_calls, trap_calls);
	atomic_fetch_add(&polls, 1u);
}

unsigned xsk_set_busy(struct xsk *x, bool on) { (void)x; return on ? 1u : 0u; }
unsigned xsk_napi_id(const struct xsk *x) { (void)x; return 1u; }
bool xsk_zero_copy(const struct xsk *x) { (void)x; return true; }
bool xsk_huge_pages(const struct xsk *x) { (void)x; return true; }
void xsk_close(struct xsk *x)
{
	if (x != NULL) {
		close(x->fd[0]);
		close(x->fd[1]);
	}
}

// waits up to 10 s for `n` more passes
static bool passes(unsigned n)
{
	unsigned was = atomic_load(&polls);
	for (unsigned i = 0; i < 10000u && atomic_load(&polls) - was < n; ++i) {
		sleep_ms(1);
	}
	return atomic_load(&polls) - was >= n;
}

static void reset(const char *name)
{
	memset(&lp, 0, sizeof lp);
	lp.name = name;
	atomic_store(&lp.crf_inline, true);
	atomic_store(&trapped, false);
	atomic_store(&polls, 0);
	atomic_store(&kernel_calls, 0);
	atomic_store(&code_calls, 0);
}

static void loop_start(void)
{
	while (!atomic_load(&lp.published)) {
		sleep_ms(1);
	}
	atomic_store(&lp.mode, LOOP_ON);
}

// the datapath block, written as milan-ctrld does
static struct milan_dp dp;
#define DP_WRITE(...) \
	do { \
		__atomic_fetch_add(&dp.seq, 1u, __ATOMIC_SEQ_CST); \
		__VA_ARGS__; \
		__atomic_fetch_add(&dp.seq, 1u, __ATOMIC_SEQ_CST); \
	} while (0)

static struct gptp_time clk = {.phc_fd = -1};   // CLOCK_TAI

#if LOOP == 1
// ---- the talker ----------------------------------------------------------------------------------------------------

struct xsk *xsk_tx_open(const char *ifname, unsigned qid, const char **step)
{
	(void)ifname;
	(void)qid;
	(void)step;
	return sock_open();
}

static atomic_uint frames_sent;

void xsk_tx_poll(struct xsk *x)
{
	pass();
	(void)sendto(x->fd[0], "", 0, MSG_DONTWAIT, NULL, 0);
}

unsigned xsk_tx_send(struct xsk *x, const uint8_t *const *frames, const size_t *lens, unsigned n)
{
	(void)frames;
	(void)lens;
	atomic_fetch_add(&frames_sent, n);
	xsk_tx_poll(x);
	return n;
}

void xsk_tx_lines(const struct xsk *x, const size_t *lens, unsigned n, struct pf_set *s)
{
	(void)x;
	(void)lens;
	(void)n;
	(void)s;
}

// alsa-lib's control calls, as alsa_port.c uses them: the control's last value and its writer
static atomic_long control;
static atomic_uint control_writes;
static atomic_int control_tid;
static int fake_ctl;
int snd_ctl_open(snd_ctl_t **ctl, const char *name, int mode)
{
	(void)name;
	(void)mode;
	*ctl = (snd_ctl_t *)&fake_ctl;
	return 0;
}
int snd_ctl_close(snd_ctl_t *ctl) { (void)ctl; return 0; }
int snd_ctl_elem_info(snd_ctl_t *ctl, snd_ctl_elem_info_t *info) { (void)ctl; (void)info; return 0; }
long snd_ctl_elem_info_get_min(const snd_ctl_elem_info_t *info) { (void)info; return 750000; }
long snd_ctl_elem_info_get_max(const snd_ctl_elem_info_t *info) { (void)info; return 1005000; }
int snd_ctl_elem_write(snd_ctl_t *ctl, snd_ctl_elem_value_t *value)
{
	(void)ctl;
	atomic_store(&control, snd_ctl_elem_value_get_integer(value, 0));
	atomic_store(&control_tid, (int)gettid());
	atomic_fetch_add(&control_writes, 1u);
	return 0;
}

static void outputs(bool on)
{
	DP_WRITE(dp.sources[0].dest_mac_valid = dp.sources[1].dest_mac_valid = on);
}

// the playout thread's part: the capture into the ring, every 125 us
static struct audio_src *ring;
static atomic_bool fill_stop;
static void *filler(void *arg)
{
	(void)arg;
	while (!atomic_load(&fill_stop)) {
		audio_ring_fill(ring);
		struct timespec ts = {0, 125000};
		nanosleep(&ts, NULL);
	}
	return NULL;
}

static void run_talker(unsigned pitch_poll_ms)
{
	reset("talker");
	atomic_store(&frames_sent, 0);
	atomic_store(&control_writes, 0);
	struct audio_src *pcm = audio_alsa_open("null", "fake", 8, 48000, pitch_poll_ms);
	ring = pcm != NULL ? audio_ring_open(pcm, 576) : NULL;
	assert(ring != NULL);
	memset(&dp, 0, sizeof dp);
	dp.magic = MILAN_DP_MAGIC;
	dp.version = MILAN_DP_VERSION;
	dp.n_sources = 2;
	for (unsigned i = 0; i < 2; ++i) {
		dp.sources[i].stream_id = 1u + i;
		dp.sources[i].dest_mac = 0x91e0f0000001ull + i;
	}
	outputs(true);
	static struct talker tk;
	struct talker_cfg cfg = {.ifname = "lo", .priority = 3, .n_streams = 1, .channels = {8}, .usb_channels = 8, .crf = true,
				 .frames_per_pdu = 6, .pto_ns = 2000000, .fixed_delay_ns = 125000, .level_target = 96,
				 .level_max = 288, .late_ns = 1000000, .lead_ns = 125000, .pace_ns = 12176, .cpu = -1,
				 .src_mac = 0x020000000001ull, .src = ring, .clk = &clk, .dp = &dp, .loop = &lp,
				 .src_ring_on = audio_ring_on};
	pthread_t fill;
	atomic_store(&fill_stop, false);
	assert(pthread_create(&fill, NULL, filler, NULL) == 0);
	assert(talker_start(&tk, &cfg) == 0);
	loop_start();

	// streaming; the servo, the report and the datapath block's reads each 10 to 50 ms
	bool ran = passes(4000);
	unsigned kernel = atomic_load(&kernel_calls), code = atomic_load(&code_calls);
	unsigned sent = atomic_load(&frames_sent);
	if (pitch_poll_ms != 0u) {
		CHECK(ran && sent > 4000u, "the talker streams in busy mode: %u passes, %u PDUs", atomic_load(&polls), sent);
		CHECK(kernel == 0u && code == 0u, "streaming: %u system calls but sendto (the last %d), %u counted in the code",
		      kernel, atomic_load(&kernel_last), code);
	}
	if (!ran) {
		failures++;             // not streaming: nothing below to measure
		goto stop;
	}
	// stopped and started: each run of slots posts the pitch at its start and its end; the waits between are counted
	for (unsigned i = 0; i < 5u; ++i) {
		outputs(false);
		sleep_ms(60);
		outputs(true);
		ran = passes(800) && ran;
	}
	unsigned idle = atomic_load(&kernel_calls), idle_code = atomic_load(&code_calls);
	if (pitch_poll_ms != 0u) {
		CHECK(ran && idle > 0u && idle == idle_code, "stopped and started 5 times, its idle waits: %u system calls, %u "
		      "counted in the code", idle, idle_code);
		sleep_ms(2u * pitch_poll_ms + 50u);
		CHECK(atomic_load(&control_writes) >= 1u && atomic_load(&control) > 0 && atomic_load(&control_tid) != 0 &&
		      atomic_load(&control_tid) != atomic_load(&lp.tid),
		      "the pitch reaches the control by its own thread: %u writes, %ld", atomic_load(&control_writes),
		      atomic_load(&control));
	} else {
		CHECK(ran && idle >= idle_code + 10u, "the plant, a pitch post that wakes its writer: %u system calls the code "
		      "does not count, seen by the trap (5 runs, 2 posts each at least)", idle - idle_code);
	}
stop:
	talker_stop(&tk);
	atomic_store(&fill_stop, true);
	pthread_join(fill, NULL);
	ring->close(ring);
}

int main(void)
{
	media_diagnostics = true;
	run_talker(LOOP_PITCH_POLL_MS);
	run_talker(0);
	printf("test_loop_syscalls talker: %s\n", failures ? "FAIL" : "OK");
	return failures != 0;
}

#elif LOOP == 2
// ---- the listener --------------------------------------------------------------------------------------------------

static atomic_uint config_calls;        // the sockets' multicast and filter calls
static atomic_uint drops_reads, drops_on_loop;

static bool on_loop(void)
{
	return atomic_load(&trapped) && (int)gettid() == atomic_load(&lp.tid);
}

static int fixture_setsockopt(int fd, int level, int name, const void *value, socklen_t len)
{
	(void)fd;
	(void)value;
	(void)len;
	if (level == SOL_PACKET || name == SO_ATTACH_FILTER) {
		atomic_fetch_add(&config_calls, 1u);
	}
	return 0;
}

int rxsock_open(struct rxsock_state *s, const char *ifname, int (*filter)(int fd, uint64_t mac), int *ifindex)
{
	(void)ifname;
	(void)filter;
	int fd[2];
	assert(socketpair(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK, 0, fd) == 0);
	*ifindex = 1;
	atomic_store(&s->result, 1);
	return fd[0];
}

struct xsk *xsk_rx_open(const char *ifname, unsigned qid, const char **step)
{
	(void)ifname;
	(void)qid;
	(void)step;
	return sock_open();
}

void xsk_rx_poll(struct xsk *x)
{
	pass();
	(void)recvfrom(x->fd[0], NULL, 0, MSG_DONTWAIT, NULL, NULL);
}

// a slot's PDUs: the AAF input's, and every 16th the CRF input's, 2 ms apart on its grid
#define AAF_MAC 0x91e0f0000001ull
#define CRF_MAC 0x91e0f0000002ull
static uint8_t wire[2][FRAME_BYTES];
static bool served;
unsigned xsk_rx_peek(struct xsk *x, const uint8_t **frames, size_t *lens, unsigned max)
{
	(void)x;
	(void)max;
	static uint64_t slot;
	served = !served;
	if (!served) {
		return 0;
	}
	int64_t t = gptp_now(&clk) + 1000000;
	static const int32_t samples[6 * 8];
	struct aaf_params p = {.stream_id = 1, .dst = {0x91, 0xe0, 0xf0, 0, 0, 1}, .src = {2, 0, 0, 0, 0, 1}, .channels = 8,
			       .frames = 6};
	lens[0] = aaf_build(wire[0], sizeof wire[0], &p, (uint8_t)slot, true, (uint32_t)t, samples);
	frames[0] = wire[0];
	unsigned n = 1;
	if (slot % 16u == 0u) {
		struct crf_pdu c = {.sv = true, .seq = (uint8_t)(slot / 16u), .type = CRF_TYPE_AUDIO_SAMPLE, .stream_id = 2,
				    .pull = CRF_MILAN_PULL, .base_frequency = CRF_MILAN_BASE_FREQUENCY, .data_len = 8,
				    .timestamp_interval = CRF_MILAN_INTERVAL, .n_timestamps = 1, .timestamps = {(uint64_t)t}};
		static const uint8_t dst[6] = {0x91, 0xe0, 0xf0, 0, 0, 2}, src[6] = {2, 0, 0, 0, 0, 1};
		lens[1] = crf_build(wire[1], sizeof wire[1], dst, src, &c);
		frames[1] = wire[1];
		n = 2;
	}
	slot++;
	return n;
}

void xsk_rx_release(struct xsk *x, unsigned n) { (void)x; (void)n; }

uint64_t xsk_rx_drops(const struct xsk *x)
{
	(void)x;
	atomic_fetch_add(&drops_reads, 1u);
	if (on_loop()) {
		atomic_fetch_add(&drops_on_loop, 1u);
	}
	return 7;
}

void xsk_rx_lines(const struct xsk *x, unsigned n, size_t head, struct pf_set *s)
{
	(void)x;
	(void)n;
	(void)head;
	(void)s;
}

static void bind_both(void)
{
	DP_WRITE(for (unsigned i = 0; i < 2u; ++i) {
		dp.sinks[i] = (struct milan_dp_sink){.stream_id = 1u + i, .dest_mac = i == 0u ? AAF_MAC : CRF_MAC,
						     .listening = 1, .started = 1, .bound = 1, .binds = dp.sinks[i].binds + 1u};
	});
}

static void run_listener(bool woken)
{
	reset("listener");
	atomic_store(&config_calls, 0);
	atomic_store(&drops_reads, 0);
	memset(&dp, 0, sizeof dp);
	dp.magic = MILAN_DP_MAGIC;
	dp.version = MILAN_DP_VERSION;
	dp.n_sinks = 2;
	bind_both();
	static struct playout out;
	memset(&out, 0, sizeof out);
	out.cfg.channels = 8;
	out.ring_frames = 1024;
	out.ring = calloc(1024u * 8u, sizeof(int32_t));
	assert(out.ring != NULL);
	static struct crf_rx_others others;
	memset(&others, 0, sizeof others);
	static struct crf_rx crf;
	struct crf_rx_cfg ccfg = {.ifname = "lo", .sink = 1, .early_ns = 10000000, .interrupt_ns = 100000000, .cpu = -1,
				  .clk = &clk, .dp = &dp, .others = &others, .loop = true};
	assert(crf_rx_start(&crf, &ccfg) == 0);
	static struct listener ls;
	struct listener_cfg cfg = {.ifname = "lo", .n_streams = 1, .channels = {8}, .pto_ns = 2000000, .early_ns = 10000000,
				   .interrupt_ns = 100000000, .cpu = -1, .xsk_queue = 0, .out = &out, .clk = &clk, .dp = &dp,
				   .crf_others = &others, .loop = &lp, .crf = &crf};
	assert(listener_start(&ls, &cfg) == 0);
	if (woken) {
		ls.filter->poll_ms = 0;         // before the loop's first pass in busy mode
	}
	loop_start();
	bool ran = passes(2000);
	for (unsigned i = 0; i < 5u; ++i) {
		bind_both();
		sleep_ms(100);
	}
	ran = passes(800) && ran;
	unsigned kernel = atomic_load(&kernel_calls), code = atomic_load(&code_calls);
	struct milan_media_listener l[MILAN_MEDIA_MAX_AAF];
	memset(l, 0, sizeof l);
	listener_report(&ls, l);
	struct milan_media_crf c;
	crf_rx_report(&crf, &c);
	if (!woken) {
		CHECK(ran && l[0].frames_rx > 0u && c.pdus > 0u, "the listener receives in busy mode: %u passes, AAF and CRF PDUs "
		      "since the last binding %llu and %llu", atomic_load(&polls), (unsigned long long)l[0].frames_rx,
		      (unsigned long long)c.pdus);
		CHECK(kernel == 0u && code == 0u, "receiving, rebound 5 times: %u system calls but recvfrom (the last %d), %u "
		      "counted in the code", kernel, atomic_load(&kernel_last), code);
		CHECK(atomic_load(&config_calls) >= 6u, "each binding applied by the worker: %u filter and membership calls",
		      atomic_load(&config_calls));
		CHECK(atomic_load(&drops_reads) >= 5u && atomic_load(&drops_on_loop) == 0u && l[0].xsk_drops == 7u,
		      "the socket's drops read by the worker, %u times, none by the loop, and reported",
		      atomic_load(&drops_reads));
	} else {
		CHECK(ran && kernel >= 5u && code == 0u, "the plant, a binding post that wakes the worker: %u system calls seen by "
		      "the trap", kernel);
	}
	listener_stop(&ls);
	crf_rx_stop(&crf);
	free(out.ring);
}

int main(void)
{
	media_diagnostics = true;
	run_listener(false);
	run_listener(true);
	printf("test_loop_syscalls listener: %s\n", failures ? "FAIL" : "OK");
	return failures != 0;
}
#endif
