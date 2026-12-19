// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// Run the actual talker loop with a deterministic clock and captured sends.
// Milan v1.2 Table 5.4: timing recovery must retain the stream lifecycle,
// and an mr transition must be counted on a successfully transmitted PDU.
// No step is counted here: the talker tells one by its wake alone
// (test_talker_step.c has the steps flexptpd counts).
#define _GNU_SOURCE
#include "../src/talker.h"
static int64_t test_now(const struct gptp_time *clk);
static int64_t test_now_jumps(const struct gptp_time *clk, uint32_t *jumps);
static int64_t test_sleep(const struct gptp_time *clk, int64_t target, uint32_t jumps);
#define gptp_now test_now
#define gptp_now_jumps test_now_jumps
#define gptp_sleep_until test_sleep
#define sendmmsg test_send
#include "../src/talker.c"
#include <assert.h>

static struct talker *subject;
static struct report *observed;
static int mode;
static unsigned sleeps, packets, transitions;
static int64_t now_ns;
static bool last_mr;
static unsigned last_seq;
static bool dropped;
static unsigned attempts;
static uint64_t idle_under;
static struct media_clock clock_source;

static struct milan_counters *counters(void)
{
	return subject->cfg.crf ? &observed->x.milan : &observed->t[0].milan;
}

int64_t test_now(const struct gptp_time *clk)
{
	(void)clk;
	return now_ns;
}

int64_t test_now_jumps(const struct gptp_time *clk, uint32_t *jumps)
{
	*jumps = 0;
	return test_now(clk);
}

int64_t test_sleep(const struct gptp_time *clk, int64_t target, uint32_t jumps)
{
	(void)clk;
	(void)jumps;
	assert(++sleeps < 1000);
	if (mode >= 6 && mode < 9 && sleeps == 39) {
		media_clock_follow(&clock_source, MEDIA_CLOCK_INTERNAL, NULL, target);
	}
	if (mode < 9 && sleeps == 40) {
		// Forward step, backwards during sleep, or backwards before sleep.
		now_ns = target + (mode % 3 == 0 ? 100000000 : -100000000);
		return mode % 3 == 2 ? 100000000 : 0;
	}
	now_ns = target;
	return 0;
}

int test_send(int fd, struct mmsghdr *msgs, unsigned n, int flags)
{
	(void)fd;
	(void)flags;
	assert(n == 1);
	const uint8_t *frame = msgs[0].msg_hdr.msg_iov[0].iov_base;
	unsigned header = frame[12] == 0x81 ? 18 : 14;
	bool mr_bit = (frame[header + 1] & 8) != 0;
	unsigned seq = frame[header + 2];
	assert(frame[header] == (subject->cfg.crf ? 4 : 2));
	assert(counters()->value[MILAN_SO_STREAM_START] == 1);
	assert(counters()->value[MILAN_SO_STREAM_STOP] == 0);
	assert(counters()->value[MILAN_SO_FRAMES_TX] == packets);
	assert(seq == (uint8_t)attempts++);
	if (mode < 9 && sleeps > 40 && !dropped) {
		dropped = true;
		assert(counters()->value[MILAN_SO_MEDIA_RESET] == 0);
		return -1; // the reset is still owed after a failed transmission
	}
	if (packets) {
		transitions += mr_bit != last_mr;
	}
	last_seq = seq;
	last_mr = mr_bit;
	if (mode == 9 && packets == 100)
		idle_under = media_diag_read(0, MEDIA_TX_RING_UNDER).count;
	if (mode == 9 && packets == 120)
		assert(media_diag_read(0, MEDIA_TX_RING_UNDER).count == idle_under);
	if (++packets == (mode == 9 ? 128u : subject->cfg.crf ? 12u : 64u)) {
		atomic_store(&subject->stop, true);
	}
	return 1;
}

static long available(struct audio_src *s) { (void)s; return mode == 9 && sleeps == 0 ? 6 : 0; }
static long read_audio(struct audio_src *s, int32_t *p, unsigned n)
{
	(void)s;
	memset(p, 0, n * sizeof *p);
	return n;
}
static int set_pitch(struct audio_src *s, long p) { (void)s; (void)p; return 0; }

int main(void)
{
	media_diagnostics = true;
	for (mode = 0; mode < 10; ++mode) {
		struct audio_src src = {.avail = available, .read = read_audio, .set_pitch = set_pitch,
			.channels = 1, .pitch_min = 999000, .pitch_max = 1001000};
		struct milan_dp dp = {.n_sources = 1};
		dp.sources[0].dest_mac_valid = 1;
		dp.sources[0].dest_mac = 0x91e0f0000001ULL;
		dp.sources[0].stream_id = 1;
		struct gptp_time clk = {0};
		struct talker tk = {.cfg = {.src = &src, .dp = &dp, .clk = &clk,
			.n_streams = 1, .channels = {1}, .usb_channels = 1, .frames_per_pdu = 6,
			.lead_ns = 125000, .level_max = 288, .level_target = mode == 9 ? 6u : 0u}};
		struct report rep = {0};
		media_clock_init(&tk.clock);
		media_clock_init(&clock_source);
		if (mode >= 3 && mode < 6) {
			tk.cfg.n_streams = 0;
			tk.cfg.crf = true;
		}
		if (mode >= 6) {
			clock_source.source = MEDIA_CLOCK_CRF;
			clock_source.following = 1;
			clock_source.period_ns = 1e9 / 48000;
			tk.cfg.mc = &clock_source;
		}
		subject = &tk;
		observed = &rep;
		sleeps = packets = transitions = last_seq = 0;
		last_mr = false;
		dropped = false;
		attempts = 0;
		now_ns = 1000000000;
		run(&tk, -1, NULL, &rep);
		printf("mode %d: packets=%u mr transitions=%u resets=%u starts=%u stops=%u\n",
			mode, packets, transitions, counters()->value[MILAN_SO_MEDIA_RESET],
			counters()->value[MILAN_SO_STREAM_START], counters()->value[MILAN_SO_STREAM_STOP]);
		fflush(stdout);
		if (mode == 9) {
			assert(packets == 128 && !dropped && transitions == 0);
			assert(idle_under > 0);
			continue;
		}
		assert(packets == (tk.cfg.crf ? 12u : 64u));
		assert(dropped);
		assert(transitions == 1);
		assert(counters()->value[MILAN_SO_MEDIA_RESET] == transitions);
		assert(counters()->value[MILAN_SO_FRAMES_TX] == packets);
		assert(counters()->value[MILAN_SO_STREAM_START] == 1);
		assert(counters()->value[MILAN_SO_STREAM_STOP] == 1); // explicit final stop only
	}
	puts("PASS talker timing recovery retains lifecycle and counts mr");
	return 0;
}
