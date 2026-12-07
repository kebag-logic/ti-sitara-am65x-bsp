/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 * Prints the C side of every offset obs_pru.S hard-codes (tests/test_abi.py). */
#include <stddef.h>
#include <stdio.h>
#include "milan_obs.h"

#define B(n, f) printf("B_%s %zu\n", n, offsetof(struct obs_prublk, f))
#define C(n, f) printf("C_%s %zu\n", n, offsetof(struct obs_pruch, f))
#define R(n, f) printf("RC_%s %zu\n", n, offsetof(struct obs_ringctl, f))

int main(void)
{
	B("MAGIC", magic); B("CFG_SEQ", cfg_seq); B("RUN_SEQ", run_seq); B("STOP", stop);
	B("NCH", nch); B("GTC_ADDR", gtc_addr); B("ANCHOR_CYC", anchor_cyc);
	B("SWEEPS", sweeps); B("ANCHORS", anchors);
	B("STATE", state); B("HEAD", head); B("DROPS", drops); B("SYSCFG", syscfg);
	B("GTC_LO", gtc_lo); B("CLEAR", clear); B("CH0", ch); B("HIST", hist);
	C("ADDR", addr); C("MIN", min_cyc); C("LONG", long_cyc); C("OPEN", open);
	C("START", start); C("LONGSENT", longsent); C("RUNS", runs);
	printf("C_SIZE %zu\n", sizeof(struct obs_pruch));
	R("HEAD", head); R("DROPS", drops); R("TAIL", tail);
	printf("NCH_MAX %u\nPT_END %u\nPT_LONG %u\nPT_ANCHOR %u\n", OBS_PRU_NCH, OBS_PT_END,
	       OBS_PT_LONG, OBS_PT_ANCHOR);
	printf("PF_WASLONG %u\nPF_MISSED %u\nMISS_MARGIN %u\n", OBS_PF_WASLONG, OBS_PF_MISSED,
	       OBS_PRU_MISS_MARGIN);
	printf("MAGIC0 %u\nMAGIC1 %u\n", OBS_PRU_MAGIC0, OBS_PRU_MAGIC1);
	/* the loads obs_pru.S does in one go must stay contiguous */
	printf("SEQ_NCH_RING_MASK_CTL %d\n", offsetof(struct obs_prublk, ring_base) == 0x14 &&
	       offsetof(struct obs_prublk, ring_mask) == 0x18 && offsetof(struct obs_prublk, ctl) == 0x1C);
	printf("SEQ_ADDR_MASK_INV %d\n", offsetof(struct obs_pruch, inv) == 8);
	printf("SEQ_OPEN_START_VALUE_LONGSENT %d\n", offsetof(struct obs_pruch, value) == 40);
	return 0;
}
