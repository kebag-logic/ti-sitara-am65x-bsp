// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// Which source each cluster of the taps' port gets (talker.c cluster_source),
// on the two models: the loopback's two clusters are the port's last two and
// never the microphone's, whether or not the loopback runs (-u). And how late
// each tap is told its slot is (read_taps): as it reads, not as the slot's wake
// found it, so a talker held between the two does not leave the tap's source
// with frames it takes for an excess.
#define _GNU_SOURCE
#include "../src/talker.c"
#include <stdio.h>

static int failed;

static void expect(const char *what, int got, int want)
{
	if (got != want) {
		printf("FAIL %s: source %d, want %d\n", what, got, want);
		failed = 1;
	} else {
		printf("ok   %s\n", what);
	}
}

static void record(struct talker_tap *t, int64_t f, int32_t *buf, unsigned frames)
{
	(void)t;
	(void)f;
	memset(buf, 0, sizeof(int32_t) * frames * t->channels);
}

static void late_in(const char *what, long got, long lo, long hi)
{
	if (got < lo || got > hi) {
		printf("FAIL %s: %ld frames late, want %ld to %ld\n", what, got, lo, hi);
		failed = 1;
	} else {
		printf("ok   %s: %ld frames late\n", what, got);
	}
}

int main(void)
{
	static const unsigned offset[4] = {0, 8, 16, 24};
	struct talker_tap mic = {.channels = 1, .from_end = 0};
	struct talker_tap loop = {.channels = 2, .from_end = 2};
	struct talker_cfg c = {.n_streams = 4, .channels = {8, 8, 8, 8}, .usb_channels = 32, .tap_port = 3,
			       .tap_end_reserved = 2};
	static struct milan_dp dp;
	const int usb = 32;

	// PocketBeagle 2: the run's 8 clusters, Loopback 01 and 02 (10)
	dp.output_maps[3].clusters = 10;
	c.taps[0] = &mic;
	c.n_taps = 1;
	expect("PB2, -j without -u: cluster 8, Loopback 01, not the microphone", cluster_source(&c, &dp, 3, offset, 8),
	       UNMAPPED);
	expect("PB2, -j without -u: cluster 9, Loopback 02, silent", cluster_source(&c, &dp, 3, offset, 9), UNMAPPED);
	expect("PB2, -j without -u: cluster 7, the run's", cluster_source(&c, &dp, 3, offset, 7), 31);
	c.taps[1] = &loop;
	c.n_taps = 2;
	expect("PB2, -j and -u: cluster 8, the loopback's first", cluster_source(&c, &dp, 3, offset, 8), usb + 1);
	expect("PB2, -j and -u: cluster 9, the loopback's second", cluster_source(&c, &dp, 3, offset, 9), usb + 2);

	// SK-AM62B-P1: the run's 8, Jack In, Loopback 01 and 02 (11)
	dp.output_maps[3].clusters = 11;
	c.n_taps = 1;
	expect("SK, -j without -u: cluster 8, Jack In", cluster_source(&c, &dp, 3, offset, 8), usb);
	expect("SK, -j without -u: cluster 9, Loopback 01, silent", cluster_source(&c, &dp, 3, offset, 9), UNMAPPED);
	expect("SK, -j without -u: cluster 10, Loopback 02, silent", cluster_source(&c, &dp, 3, offset, 10), UNMAPPED);
	c.taps[0] = &loop;
	expect("SK, -u without -j: cluster 8, Jack In, silent", cluster_source(&c, &dp, 3, offset, 8), UNMAPPED);
	expect("SK, -u without -j: cluster 9, the loopback's first", cluster_source(&c, &dp, 3, offset, 9), usb);
	expect("SK, -u without -j: cluster 10, the loopback's second", cluster_source(&c, &dp, 3, offset, 10), usb + 1);

	// A slot due 21 ms ago (the talker held that long after its wake): each
	// tap is told 1008 frames late at its read, and one due later, none.
	struct gptp_time g = {.phc_fd = -1};
	struct talker_tap a = {.channels = 1, .read = record}, b = {.channels = 1, .read = record};
	struct talker_cfg r = {.n_taps = 2, .taps = {&a, &b}, .clk = &g};
	int32_t buf[6 * 2];
	read_taps(&r, 0, gptp_now(&g) - 21000000, false, buf, 6, 2);
	late_in("a slot due 21 ms ago, the first tap", a.late, 1008, 1008 + 48);
	late_in("a slot due 21 ms ago, the second tap", b.late, a.late, a.late + 48);
	read_taps(&r, 0, gptp_now(&g) + 1000000, true, buf, 6, 2);
	late_in("a slot due in 1 ms", a.late, 0, 0);
	expect("a skip told to the tap", a.skipped && b.skipped, 1);
	return failed;
}
