// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loop_order.c - the firmware's loop serves MRP before ATDECC (the traffic
// order, docs/traffic-priority.md; milan-fpga patch 0016, ctrl_loop.h MRP
// FIRST). The loop itself (ctrl_loop.c, as milan-ctrld links it) runs on
// milan-fpga's mailbox model, with stub modules on every channel and a clock the
// stubs advance by each record's cost, so each pass is exact:
//
//   order   SRP records, then AECP's, then ADP's, ACMP's and MAAP's, all
//           waiting before the pass: the pass takes every SRP record first;
//   flood   30 SRP records and 4 AECP: the first pass takes at most
//           CTRL_LOOP_DRAIN_RECORDS of SRP's and still CTRL_LOOP_RX_PER_PASS of
//           AECP's, and every AECP record is taken by the third pass: an MRP
//           flood does not starve ATDECC;
//   build   an MRPDU build owed while AECP's records fill the pass: the pass
//           after it is the build, given whole, AECP's records still waiting;
//   polls   MRP's polls (CTRL_LOOP_ADD_MRP_POLL) are called ahead of ADP's and
//           AECP's, though bound after them.
//
// Built against a loop without CTRL_LOOP_MRP_FIRST (the plant, THE TIERS'
// order), it must fail order, build and polls. Exit 0 = pass, 1 = fail.

#include <stdio.h>
#include <string.h>

#include "ctrl_loop.h"
#include "mbx.h"
#include "mbx_hal.h"
#include "mbx_model.h"

static struct mbx_model model;

uint32_t mbx_hal_read32(uint32_t byte_offset)
{
	return mbx_model_read(&model, byte_offset);
}

void mbx_hal_write32(uint32_t byte_offset, uint32_t value)
{
	mbx_model_write(&model, byte_offset, value, 0xFu);
}

void mbx_hal_wait(void)
{
}

// ---- the clock and the stub modules ----------------------------------------------------------------------------

static uint32_t now_us;
static const uint32_t cost_us[MBX_N_CH] = {
	[MBX_CH_ADP] = 50u, [MBX_CH_ACMP] = 50u, [MBX_CH_AECP] = 150u, [MBX_CH_MAAP] = 50u, [MBX_CH_SRP] = 100u,
};
static const char tag[MBX_N_CH] = {[MBX_CH_ADP] = 'D', [MBX_CH_ACMP] = 'C', [MBX_CH_AECP] = 'A', [MBX_CH_MAAP] = 'M',
				    [MBX_CH_SRP] = 'S'};
static char trace[512];
static unsigned traced;

static void note(char c)
{
	if (traced + 1u < sizeof trace) {
		trace[traced++] = c;
		trace[traced] = '\0';
	}
}

static void taken(void *ctx, const struct mbx_frame *f)
{
	(void)f;
	unsigned ch = (unsigned)(size_t)ctx;
	now_us += cost_us[ch];
	note(tag[ch]);
}

static uint32_t clock_us(void *ctx)
{
	(void)ctx;
	return now_us;
}

static bool step(void *ctx, uint32_t deadline)
{
	(void)ctx;
	(void)deadline;
	return false;
}

static unsigned builds_owed;

static void transmit(void *ctx, unsigned most)
{
	(void)ctx;
	(void)most;
	builds_owed--;
	note('T');
}

static bool transmit_aged(void *ctx)
{
	(void)ctx;
	return builds_owed != 0u;
}

static bool poll(void *ctx)
{
	note(*(const char *)ctx);
	return false;
}

// ---- frames each channel's filter takes ---------------------------------------------------------------------------

static const uint64_t own_eid = 0x0200000000FFFE01ull;
static const uint8_t own_mac[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0x01};
static const uint64_t maap_base = 0x91E0F000FE00ull;

static bool post(unsigned ch, unsigned n)
{
	static const uint8_t adp_acmp[6] = {0x91, 0xE0, 0xF0, 0x01, 0x00, 0x00};
	static const uint8_t maap[6] = {0x91, 0xE0, 0xF0, 0x00, 0xFF, 0x00};
	static const uint8_t nearest[6] = {0x01, 0x80, 0xC2, 0x00, 0x00, 0x0E};
	for (unsigned k = 0; k < n; ++k) {
		uint8_t f[96] = {0};
		size_t len = 82;
		f[6] = 0x02;
		f[11] = 0x02;
		f[12] = 0x22;
		f[13] = 0xF0;
		switch (ch) {
		case MBX_CH_ADP:
			memcpy(f, adp_acmp, 6);
			f[14] = 0xFA;
			f[15] = 0x02;                   // ENTITY_DISCOVER, entity_id 0: the filter takes it from anyone
			f[17] = 56;
			break;
		case MBX_CH_ACMP:
			memcpy(f, adp_acmp, 6);
			f[14] = 0xFC;
			f[15] = 0x0E;                   // GET_RX_STATE_COMMAND (Table 8-1), to this listener
			f[17] = 44;
			for (unsigned b = 0; b < 8; ++b) {
				f[42 + b] = (uint8_t)(own_eid >> (56u - 8u * b));
			}
			len = 70;
			break;
		case MBX_CH_AECP:
			memcpy(f, own_mac, 6);
			f[14] = 0xFB;
			f[15] = 0x00;                   // AEM_COMMAND
			f[17] = 12 + 8;
			for (unsigned b = 0; b < 8; ++b) {
				f[18 + b] = (uint8_t)(own_eid >> (56u - 8u * b));
			}
			f[34] = 0x10;                   // sequence_id
			f[35] = (uint8_t)k;
			f[37] = 0x04;                   // READ_DESCRIPTOR
			len = 64;
			break;
		case MBX_CH_MAAP:
			memcpy(f, maap, 6);
			f[14] = 0xFE;
			f[15] = 0x01;                   // PROBE of this entity's own range
			f[17] = 16;
			for (unsigned b = 0; b < 6; ++b) {
				f[26 + b] = (uint8_t)(maap_base >> (40u - 8u * b));
			}
			f[33] = 8;
			len = 60;
			break;
		default:
			memcpy(f, nearest, 6);
			f[12] = 0x22;
			f[13] = 0xEA;                   // MSRP
			f[14] = 0x00;
			f[15] = 0x04;                   // a Domain attribute, length 4
			f[16] = 0x04;
			f[18] = 0x06;
			f[19] = 0x00;
			f[20] = 0x01;
			f[21] = 0x06;
			f[22] = 0x03;
			f[23] = (uint8_t)k;
			len = 64;
			break;
		}
		if (!mbx_model_rx(&model, f, len, 0)) {
			printf("the model refused a frame of channel %u (record %u)\n", ch, k);
			return false;
		}
	}
	return true;
}

static void setup(struct ctrl_loop *l)
{
	mbx_model_reset(&model);
	for (unsigned ch = 0; ch < MBX_N_CH; ++ch) {
		mbx_model_set_rate(&model, ch, 255u, 1u);
	}
	ctrl_loop_init(l);
	for (unsigned ch = 0; ch < MBX_N_CH; ++ch) {
		(void)ctrl_loop_bind_rx(l, ch, taken, (void *)(size_t)ch);
	}
	(void)ctrl_loop_set_step(l, step, NULL, clock_us, NULL);
	uint64_t mac = 0;
	for (unsigned b = 0; b < 6; ++b) {
		mac = mac << 8 | own_mac[b];
	}
	const uint64_t macs[MBX_N_IF] = {mac};
	(void)ctrl_loop_open(l, own_eid, macs);
	mbx_filter_set_maap_range(maap_base, 8u);
	l->first_ch = MBX_CH_AECP + 1u;     // as aecp_mbx_attach binds it
	l->drain_ch = MBX_CH_SRP + 1u;      // as srp_mbx_attach binds it
	now_us = 1000u;
	traced = 0;
	trace[0] = '\0';
	builds_owed = 0;
}

static unsigned count(const char *s, char c)
{
	unsigned n = 0;
	for (; *s; ++s) {
		n += *s == c;
	}
	return n;
}

static int fails;

static void check(const char *what, bool ok, const char *detail)
{
	printf("[%s] %s (%s)\n", ok ? "PASS" : "FAIL", what, detail);
	fails += !ok;
}

int main(void)
{
	static struct ctrl_loop l;
	char got[600];
#ifdef CTRL_LOOP_MRP_FIRST
	printf("test_loop_order: the loop as milan-ctrld builds it (CTRL_LOOP_MRP_FIRST)\n");
#else
	printf("test_loop_order: THE TIERS' loop, without CTRL_LOOP_MRP_FIRST (the plant)\n");
#endif
	printf("slice %u us, SRP unit %u us, tier 1 %u us, %u records a channel, %u past it\n", CTRL_LOOP_SLICE_US,
	       CTRL_LOOP_SRP_UNIT_US, CTRL_LOOP_DRAIN_US, CTRL_LOOP_RX_PER_PASS, CTRL_LOOP_DRAIN_RECORDS);

	// order: everything waits before the pass
	setup(&l);
	if (!post(MBX_CH_AECP, 6) || !post(MBX_CH_ADP, 1) || !post(MBX_CH_ACMP, 1) || !post(MBX_CH_MAAP, 1) ||
	    !post(MBX_CH_SRP, 3)) {
		return 1;
	}
	(void)ctrl_loop_service(&l);
	snprintf(got, sizeof got, "pass 1 took %s", trace);
	const char *first_atdecc = strpbrk(trace, "ADCM");
	const char *last_srp = strrchr(trace, 'S');
	check("order: every SRP record waiting is taken before any ATDECC record", count(trace, 'S') == 3u &&
	      first_atdecc != NULL && last_srp != NULL && last_srp < first_atdecc, got);

	// flood: 30 SRP records ahead of 4 AECP
	setup(&l);
	if (!post(MBX_CH_SRP, 30) || !post(MBX_CH_AECP, 4)) {
		return 1;
	}
	(void)ctrl_loop_service(&l);
	unsigned s1 = count(trace, 'S'), a1 = count(trace, 'A');
	snprintf(got, sizeof got, "pass 1 took %s: %u SRP, %u AECP", trace, s1, a1);
	check("flood: one pass takes at most CTRL_LOOP_DRAIN_RECORDS SRP records, and its cap of AECP's",
	      s1 <= CTRL_LOOP_DRAIN_RECORDS && a1 >= CTRL_LOOP_RX_PER_PASS, got);
	for (unsigned p = 0; p < 2; ++p) {
		now_us += 5000u;
		(void)ctrl_loop_service(&l);
	}
	snprintf(got, sizeof got, "three passes took %s", trace);
	check("flood: every AECP record is taken by the third pass", count(trace, 'A') == 4u, got);

	// build: an MRPDU build owed while AECP's records outlast the pass
	setup(&l);
	(void)ctrl_loop_set_transmit(&l, transmit, transmit_aged, NULL);
	builds_owed = 1u;
	if (!post(MBX_CH_AECP, 20)) {
		return 1;
	}
	(void)ctrl_loop_service(&l);
	unsigned a_before = count(trace, 'A');
	now_us += 5000u;
	(void)ctrl_loop_service(&l);
	snprintf(got, sizeof got, "passes 1 and 2 took %s", trace);
	check("build: the pass after an ordinary one is the owed build, given whole, AECP's records still waiting",
	      a_before < 20u && traced == a_before + 1u && trace[traced - 1u] == 'T', got);

	// polls: bound ADP, AECP, then SRP's two
	setup(&l);
	static const char p_adp = 'd', p_aecp = 'a', p_srp = 's', p_deliver = 'v';
	(void)ctrl_loop_add_poll(&l, poll, (void *)&p_adp);
	(void)ctrl_loop_add_poll(&l, poll, (void *)&p_aecp);
	(void)CTRL_LOOP_ADD_MRP_POLL(&l, poll, (void *)&p_srp);
	(void)CTRL_LOOP_ADD_MRP_POLL(&l, poll, (void *)&p_deliver);
	(void)ctrl_loop_service(&l);
	snprintf(got, sizeof got, "polls called %s", trace);
	check("polls: MRP's first, in their binding order, then the others in theirs", strcmp(trace, "svda") == 0, got);

	printf("test_loop_order: %s\n", fails ? "FAIL" : "PASS");
	return fails ? 1 : 0;
}
