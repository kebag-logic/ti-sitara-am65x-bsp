#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compile the actual CPSW CBS register programming against context loss.
Usage: test-cbs-restore.py PATCHED_KERNEL. Keep compiler fixtures.
"""
from pathlib import Path
import subprocess as sp
import sys
import tempfile

qos = (Path(sys.argv[1]) / 'drivers/net/ethernet/ti/am65-cpsw-qos.c').read_text()
def body(name):
    start = qos.index('{', qos.index(name + '(')); end = start + 1; depth = 1
    while depth:
        depth += (qos[end] == '{') - (qos[end] == '}'); end += 1
    return qos[start + 1:end - 1]

up = body('am65_cpsw_qos_link_up')
assert up.index('port->qos.link_speed = link_speed') < up.index('am65_cpsw_tx_pn_shaper_apply(port)')
apply = body('am65_cpsw_tx_pn_shaper_apply')
assert 'am65_cpsw_tx_pn_cbs_apply(port)' in apply
# strict priority (ethcap 0027): the class -> FIFO rule, when the driver has it
helpers = 'static bool q8_layout;\n'
for name in ('bool am65_cpsw_strict_prio', 'static int am65_cpsw_tc_fifo'):
    if name + '(' in qos:
        start = qos.rindex('\n', 0, qos.index(name + '(')) + 1
        helpers += qos[start:qos.index('\n}\n', start) + 3]
code = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
typedef uint32_t u32; typedef uint64_t u64;
#define ARRAY_SIZE(a) ((int)(sizeof(a)/sizeof((a)[0])))
#define BIT(n) (1u << (n))
#define DIV_ROUND_UP_ULL(a,b) (((a)+(b)-1)/(b))
#define AM65_CPSW_PN_FIFO_PRIO_NUM 8
#define AM65_CPSW_PN_REG_PRI_CIR(n) (n)
#define AM65_CPSW_PN_REG_PRI_EIR(n) ((n)+8)
#define writel(v,p) (*(p)=(v))
#include <stdbool.h>
struct am65_cpsw_mqprio {u32 cbs_tcs, cbs_idleslope[8];};
/* the strict flag lives in the common structure (tx-dma-strict-bins) */
struct am65_cpsw_common {unsigned long bus_freq; bool pf_tx_dma_strict_bins;};
HELPERS
struct am65_cpsw_port {u32 *port_base; struct am65_cpsw_common *common;
    struct {int link_speed; struct am65_cpsw_mqprio mqprio;} qos;};
static u32 am65_cpsw_qos_tx_rate_calc_kbps(u32 rate_kbps, unsigned long bus_freq) { CALC }
static void reset(struct am65_cpsw_port *port) { RESET }
static void cbs(struct am65_cpsw_port *port) { CBS }
int main(void) {
    u32 regs[16]={0}; struct am65_cpsw_common common={200000000, false};
    struct am65_cpsw_port port={.port_base=regs,.common=&common};
    port.qos.mqprio.cbs_tcs=BIT(7); port.qos.mqprio.cbs_idleslope[7]=59648;
    port.qos.link_speed=1000; reset(&port); cbs(&port);
    u32 want=regs[7]; assert(want>0);
    port.qos.link_speed=-1; reset(&port); cbs(&port); assert(!regs[7]);
    port.qos.link_speed=1000; reset(&port); cbs(&port); assert(regs[7]==want);
    port.qos.link_speed=100; reset(&port); cbs(&port); assert(regs[7]==want);
    for(int q=0;q<7;q++) assert(!regs[q]);
    port.qos.mqprio.cbs_idleslope[7]=0; reset(&port); cbs(&port); assert(!regs[7]);
    port.qos.mqprio.cbs_idleslope[7]=59648; reset(&port); cbs(&port); assert(regs[7]==want);
    puts("PASS driver CBS: immediate carrier restore, 100/1000Mb, SRP withdraw/reacquire, only FIFO7 shaped");
    (void)q8_layout;
#ifdef STRICT
    /* strict priority: class A is tc 3 on FIFO 7, the only FIFO shaped */
    q8_layout=1; common.pf_tx_dma_strict_bins=1;
    port.qos.mqprio.cbs_tcs=BIT(3); port.qos.mqprio.cbs_idleslope[7]=0; port.qos.mqprio.cbs_idleslope[3]=59648;
    port.qos.link_speed=1000; reset(&port); cbs(&port); assert(regs[7]==want);
    for(int q=0;q<7;q++) assert(!regs[q]);
    for(int q=8;q<16;q++) assert(!regs[q]);
    port.qos.link_speed=-1; reset(&port); cbs(&port); assert(!regs[7]);
    port.qos.link_speed=1000; reset(&port); cbs(&port); assert(regs[7]==want);
    puts("PASS strict priority CBS: class A (tc 3) on FIFO 7 at its idle slope, no EIR, no other FIFO shaped");
#endif
}
'''
code = code.replace('HELPERS', helpers)
if 'am65_cpsw_tc_fifo' in helpers:
    code = '#define STRICT 1\n' + code
for key, name in [('CALC', 'am65_cpsw_qos_tx_rate_calc_kbps'), ('RESET', 'am65_cpsw_tx_pn_shaper_reset'), ('CBS', 'am65_cpsw_tx_pn_cbs_apply')]:
    code = code.replace(' ' + key + ' ', body(name))
out = Path(tempfile.mkdtemp(prefix='cbs-restore-')); (out / 'test.c').write_text(code)
sp.run(['cc', '-Wall', '-Wextra', '-Werror', '-o', str(out / 'test'), str(out / 'test.c')], check=True)
sp.run([str(out / 'test')], check=True)
