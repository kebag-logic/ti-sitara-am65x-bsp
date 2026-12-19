// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// Which source each cluster of an output port gets (talker.c cluster_source),
// on the two models: the loopback's two clusters, "Loopback Out 01" and
// "Loopback Out 02", are the last two of EVERY port, the same two channels
// behind each, and never the microphone's, whether or not the loopback runs.
// The microphone is the last port's alone.
// And how late each tap is told its slot is (read_taps): as it reads, not as
// the slot's wake found it, so a talker held between the two does not leave the
// tap's source with frames it takes for an excess.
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
	struct talker_tap loop = {.channels = 2, .from_end = 2, .all_ports = true};
	struct talker_cfg c = {.n_streams = 4, .channels = {8, 8, 8, 8}, .usb_channels = 32, .tap_port = 3,
			       .tap_end_reserved = 2};
	static struct milan_dp dp;
	const int usb = 32;
	char what[160];

	// PocketBeagle 2: every port has its run's 8 clusters, Loopback Out 01 and 02 (10)
	for (unsigned p = 0; p < 4; ++p) {
		dp.output_maps[p].clusters = 10;
	}
	c.taps[0] = &mic;
	c.n_taps = 1;
	for (unsigned p = 0; p < 4; ++p) {
		snprintf(what, sizeof what, "PB2, the microphone alone: port %u cluster 8, Loopback Out 01, silent", p);
		expect(what, cluster_source(&c, &dp, p, offset, 8), UNMAPPED);
		snprintf(what, sizeof what, "PB2, the microphone alone: port %u cluster 9, Loopback Out 02, silent", p);
		expect(what, cluster_source(&c, &dp, p, offset, 9), UNMAPPED);
		snprintf(what, sizeof what, "PB2: port %u cluster 7, the run's", p);
		expect(what, cluster_source(&c, &dp, p, offset, 7), (int)offset[p] + 7);
	}
	c.taps[1] = &loop;
	c.n_taps = 2;
	for (unsigned p = 0; p < 4; ++p) {
		snprintf(what, sizeof what, "PB2, microphone and loopback: port %u cluster 8, the loopback's first", p);
		expect(what, cluster_source(&c, &dp, p, offset, 8), usb + 1);
		snprintf(what, sizeof what, "PB2, microphone and loopback: port %u cluster 9, the loopback's second", p);
		expect(what, cluster_source(&c, &dp, p, offset, 9), usb + 2);
		snprintf(what, sizeof what, "PB2: port %u cluster 10, past the port", p);
		expect(what, cluster_source(&c, &dp, p, offset, 10), UNMAPPED);
	}
	c.taps[0] = &loop;
	c.n_taps = 1;
	for (unsigned p = 0; p < 4; ++p) {
		snprintf(what, sizeof what, "PB2, the loopback alone: port %u clusters 8 and 9, its two", p);
		expect(what, cluster_source(&c, &dp, p, offset, 8) * 100 + cluster_source(&c, &dp, p, offset, 9),
		       usb * 100 + usb + 1);
	}

	// SK-AM62B-P1: ports 0..2 as the PocketBeagle 2's; port 3 the run's 8, Jack In, Loopback Out 01 and 02 (11)
	dp.output_maps[3].clusters = 11;
	c.taps[0] = &mic;
	c.n_taps = 1;
	expect("SK, the microphone alone: port 3 cluster 8, Jack In", cluster_source(&c, &dp, 3, offset, 8), usb);
	expect("SK, the microphone alone: port 3 cluster 9, Loopback Out 01, silent", cluster_source(&c, &dp, 3, offset, 9),
	       UNMAPPED);
	expect("SK, the microphone alone: port 3 cluster 10, Loopback Out 02, silent",
	       cluster_source(&c, &dp, 3, offset, 10), UNMAPPED);
	expect("SK, the microphone alone: port 0 cluster 8, Loopback Out 01, not the microphone",
	       cluster_source(&c, &dp, 0, offset, 8), UNMAPPED);
	c.taps[1] = &loop;
	c.n_taps = 2;
	expect("SK, microphone and loopback: port 3 cluster 8, Jack In", cluster_source(&c, &dp, 3, offset, 8), usb);
	expect("SK, microphone and loopback: port 3 cluster 9, the loopback's first", cluster_source(&c, &dp, 3, offset, 9),
	       usb + 1);
	expect("SK, microphone and loopback: port 3 cluster 10, the loopback's second",
	       cluster_source(&c, &dp, 3, offset, 10), usb + 2);
	for (unsigned p = 0; p < 3; ++p) {
		snprintf(what, sizeof what, "SK, microphone and loopback: port %u clusters 8 and 9, the loopback's, the "
			 "same two channels", p);
		expect(what, cluster_source(&c, &dp, p, offset, 8) * 100 + cluster_source(&c, &dp, p, offset, 9),
		       (usb + 1) * 100 + usb + 2);
	}
	c.taps[0] = &loop;
	c.n_taps = 1;
	expect("SK, the loopback alone: port 3 cluster 8, Jack In, silent", cluster_source(&c, &dp, 3, offset, 8), UNMAPPED);
	expect("SK, the loopback alone: port 3 cluster 9, the loopback's first", cluster_source(&c, &dp, 3, offset, 9), usb);
	expect("SK, the loopback alone: port 3 cluster 10, the loopback's second", cluster_source(&c, &dp, 3, offset, 10),
	       usb + 1);
	// a port whose count milan-ctrld has not published has its run alone
	dp.output_maps[1].clusters = 0;
	expect("no cluster count published for port 1: cluster 8 is nobody's", cluster_source(&c, &dp, 1, offset, 8),
	       UNMAPPED);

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
