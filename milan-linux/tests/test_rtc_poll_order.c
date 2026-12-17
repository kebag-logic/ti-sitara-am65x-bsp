// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_rtc_poll_order.c - rtc_poll_order() polling order (rtc_poll.h)
// on 8 RX flows, 4 TX channels. make check builds and runs.
// Exit 0 = pass, 1 = fail.

#include "rtc_poll.h"
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>

static int failures;

static void q8(struct rtc_poll_queues *q)
{
	memset(q, 0, sizeof(*q));
	q->n_rx = 8;
	for (int f = 0; f < 8; ++f)
		q->rx[f] = 100 + f;
	q->n_tx = 4;
	for (int t = 0; t < 4; ++t)
		q->tx[t] = 200 + t;
}

static int check(const char *name, const uint32_t *got, unsigned n_got,
		 const uint32_t *want, unsigned n_want)
{
	if (n_got != n_want) {
		printf("FAIL %s: got %u entries, want %u\n", name, n_got, n_want);
		return 1;
	}
	for (unsigned i = 0; i < n_got; ++i) {
		if (got[i] != want[i]) {
			printf("FAIL %s: got [", name);
			for (unsigned j = 0; j < n_got; ++j)
				printf("%s%u", j > 0 ? "," : "", got[j]);
			printf("] want [");
			for (unsigned j = 0; j < n_want; ++j)
				printf("%s%u", j > 0 ? "," : "", want[j]);
			printf("]\n");
				return 1;
		}
	}
	return 0;
}

int main(void)
{
	struct rtc_poll_queues q;
	uint32_t ids[32];
	unsigned n;
	int mapc[16] = {4, 6, 5, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1};
	int mapn[16];
	for (int i = 0; i < 16; ++i)
		mapn[i] = -1;

	// case1 whole_combined: q8, map C, xsk 3,2, false -> {102,105,106,104,107,103,101,100}
	q8(&q);
	n = rtc_poll_order(&q, mapc, 3, 2, false, ids, 32);
	static const uint32_t want1[] = {102, 105, 106, 104, 107, 103, 101, 100};
	failures += check("whole_combined", ids, n, want1, 8);

	// case2 class_a_combined: q8, map C, xsk 3,2, true -> {102}
	q8(&q);
	n = rtc_poll_order(&q, mapc, 3, 2, true, ids, 32);
	static const uint32_t want2[] = {102};
	failures += check("class_a_combined", ids, n, want2, 1);

	// case3 whole_plain: q8, map N, xsk 3,2, false -> {203,102,202,201,200,107,106,105,104,103,101,100}
	q8(&q);
	n = rtc_poll_order(&q, mapn, 3, 2, false, ids, 32);
	static const uint32_t want3[] = {203, 102, 202, 201, 200, 107, 106, 105, 104, 103, 101, 100};
	failures += check("whole_plain", ids, n, want3, 12);

	// case4 class_a_plain: q8, map N, xsk 3,2, true -> {203,102}
	q8(&q);
	n = rtc_poll_order(&q, mapn, 3, 2, true, ids, 32);
	static const uint32_t want4[] = {203, 102};
	failures += check("class_a_plain", ids, n, want4, 2);

	// case5 null_map: q8, map pointer NULL, xsk 3,2, false -> same list as case3
	q8(&q);
	n = rtc_poll_order(&q, NULL, 3, 2, false, ids, 32);
	failures += check("null_map", ids, n, want3, 12);

	// case6 zero_id_skipped: q8 then set q.rx[6] = 0, map C, xsk 3,2, false -> {102,105,104,107,103,101,100}
	q8(&q);
	q.rx[6] = 0;
	n = rtc_poll_order(&q, mapc, 3, 2, false, ids, 32);
	static const uint32_t want6[] = {102, 105, 104, 107, 103, 101, 100};
	failures += check("zero_id_skipped", ids, n, want6, 7);

	// case7 max_truncates: q8, map C, xsk 3,2, false, max 3 -> {102,105,106}
	q8(&q);
	n = rtc_poll_order(&q, mapc, 3, 2, false, ids, 3);
	static const uint32_t want7[] = {102, 105, 106};
	failures += check("max_truncates", ids, n, want7, 3);

	// case8 no_xsk: q8, map C, xsk -1,-1, false -> {102,105,106,104,107,103,101,100}
	q8(&q);
	n = rtc_poll_order(&q, mapc, -1, -1, false, ids, 32);
	failures += check("no_xsk", ids, n, want1, 8);

	// case9 no_xsk_class_a: q8, map C, xsk -1,-1, true -> {} (count 0)
	q8(&q);
	n = rtc_poll_order(&q, mapc, -1, -1, true, ids, 32);
	failures += check("no_xsk_class_a", ids, n, NULL, 0);

	// case10 map_out_of_range: q8, map[16]={9,-1,-1,2,12*-1}, xsk 3,2,false
	q8(&q);
	int mapo[16] = {9, -1, -1, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1};
	n = rtc_poll_order(&q, mapo, 3, 2, false, ids, 32);
	static const uint32_t want10[] = {102, 202, 201, 200, 107, 106, 105, 104, 103, 101, 100};
	failures += check("map_out_of_range", ids, n, want10, 11);

	printf("test_rtc_poll_order: %d failures\n", failures);
	return failures == 0 ? 0 : 1;
}
