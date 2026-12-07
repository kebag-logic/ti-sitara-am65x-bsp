/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 *
 * obs_m4f.c - M4F hardware shell of the observer's collector (collect.c).
 *
 * The command block (struct obs_m4blk) is at M4 DRAM 0x30000 (A53 phys
 * 0x05040000). Linux fills in the DDR region's header, writes region_phys
 * and gtc_phys and bumps cfg_seq. The M4F maps the region (RAT region 7,
 * 2 MiB at 0xA0000000) and the GTC (RAT region 6, 64 KiB at 0xA1000000),
 * both in the Cortex-M Device range (uncached, in order), then runs
 * obs_step() every 20 us until stop. It needs nothing from Linux to keep
 * running: a stalled A53 cluster does not stop it. No fault is expected: on
 * any, the M4F records CFSR, BFAR, PC and LR in the command block, sets state
 * OBS_M4_FAULT (milan-obs summary shows it) and stops stepping.
 */
#include <stdint.h>
#include "collect.h"

#define RAT_BASE 0x44200000u
#define RAT_CTRL(i)  (*(volatile uint32_t *)(RAT_BASE + 0x20u + 0x10u * (i)))
#define RAT_BASEA(i) (*(volatile uint32_t *)(RAT_BASE + 0x24u + 0x10u * (i)))
#define RAT_TRL(i)   (*(volatile uint32_t *)(RAT_BASE + 0x28u + 0x10u * (i)))
#define RAT_TRU(i)   (*(volatile uint32_t *)(RAT_BASE + 0x2Cu + 0x10u * (i)))
#define RG_GTC 6u
#define RG_OBS 7u
#define GTC_LOCAL 0xA1000000u
#define OBS_LOCAL 0xA0000000u
#define CFSR (*(volatile uint32_t *)0xE000ED28u)
#define BFAR (*(volatile uint32_t *)0xE000ED38u)
#define DEMCR (*(volatile uint32_t *)0xE000EDFCu)
#define DWT_CTRL (*(volatile uint32_t *)0xE0001000u)
#define DWT_CYC (*(volatile uint32_t *)0xE0001004u)
/* One step every 20 us (M4F at 400 MHz): the rings hold 4096 records, so a
 * step drains far more than arrives; the wait is on the core's own cycle
 * counter, which puts nothing on the bus (a free-running loop of uncached DDR
 * polls took about 4 % of the A53s' memcpy bandwidth). */
#define STEP_CYC (20u * 400u)

__attribute__((section(".cmdblk"))) volatile struct obs_m4blk B;

static struct obs_ctx ctx;
static volatile uint32_t *gtc;

/* Every fault ends here (frame: the stacked r0-r3, r12, lr, pc, xpsr). */
__attribute__((noreturn)) void fault_c(const uint32_t *frame)
{
	if (B.faults == 0) {
		B.fault_cfsr = CFSR;
		B.fault_bfar = BFAR;
		B.fault_pc = frame[6];
		B.fault_lr = frame[5];
	}
	B.faults = B.faults + 1;
	B.state = OBS_M4_FAULT;
	for (;;) { /* until remoteproc stops the core */
	}
}

__attribute__((naked)) void fault_entry(void)
{
	__asm__ volatile("tst lr, #4\n"
			 "ite eq\n"
			 "mrseq r0, msp\n"
			 "mrsne r0, psp\n"
			 "b fault_c\n");
}

static void rat_map(unsigned rg, uint32_t local, uint32_t phys, unsigned log2sz)
{
	RAT_CTRL(rg) = 0;
	__asm__ volatile("dsb" ::: "memory");
	RAT_BASEA(rg) = local;
	RAT_TRL(rg) = phys;
	RAT_TRU(rg) = 0;
	RAT_CTRL(rg) = 0x80000000u | log2sz;
	__asm__ volatile("dsb\nisb" ::: "memory");
}

static uint64_t gtc_now(void)
{
	uint32_t hi = gtc[1], lo = gtc[0], hi2 = gtc[1];

	if (hi != hi2 && !(lo & 0x80000000u))
		hi = hi2;
	return (uint64_t)hi << 32 | lo;
}

/* the compiler may call it for struct initialisers */
void *memset(void *d, int v, unsigned n)
{
	unsigned char *p = d;

	while (n--)
		*p++ = (unsigned char)v;
	return d;
}

extern uint32_t __bss_start__, __bss_end__, __stack_top__;

void reset(void)
{
	uint32_t *p, seq;

	for (p = &__bss_start__; p < &__bss_end__; ++p)
		*p = 0;
	DEMCR |= 1u << 24;
	DWT_CYC = 0;
	DWT_CTRL |= 1u;
	B.state = OBS_M4_IDLE;
	seq = B.cfg_seq;
	B.run_seq = seq;
	B.magic = OBS_M4_MAGIC;
	for (;;) {
		while (B.cfg_seq == seq) {
		}
		seq = B.cfg_seq;
		rat_map(RG_GTC, GTC_LOCAL, B.gtc_phys & ~0xFFFFu, 16);
		rat_map(RG_OBS, OBS_LOCAL, B.region_phys, 21);
		gtc = (volatile uint32_t *)(GTC_LOCAL + (B.gtc_phys & 0xFFFFu));
		if (((volatile struct obs_hdr *)OBS_LOCAL)->magic != OBS_HDR_MAGIC) {
			B.state = OBS_M4_BADCFG;
			B.run_seq = seq;
			continue;
		}
		obs_init(&ctx, (volatile void *)OBS_LOCAL, gtc_now());
		B.state = OBS_M4_RUN;
		B.run_seq = seq;
		while (!B.stop) {
			uint32_t t0 = DWT_CYC;

			obs_step(&ctx, gtc_now());
			while (DWT_CYC - t0 < STEP_CYC) {
			}
		}
		RAT_CTRL(RG_OBS) = 0;
		RAT_CTRL(RG_GTC) = 0;
		B.state = OBS_M4_IDLE;
		B.run_seq = seq;
	}
}

/* remoteproc resource table: version 1, no entries */
struct rsc_tbl {
	uint32_t ver, num, reserved[2];
};
__attribute__((section(".resource_table"), used))
const struct rsc_tbl resources = { 1, 0, { 0, 0 } };

/* reset; NMI, HardFault, MemManage, BusFault, UsageFault, SVC, DebugMon,
 * PendSV, SysTick: none is used, every one is a fault here */
#define F ((uintptr_t)fault_entry)
__attribute__((section(".vectors"), used)) const uintptr_t vectors[16] = {
	(uintptr_t)&__stack_top__, (uintptr_t)reset, F, F, F, F, F, 0, 0, 0, 0, F, F, 0, F, F
};
