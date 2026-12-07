#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compile the driver's register writes in a model of CPSW context loss.

The hardware reset value is identity. Runtime suspend can discard the map;
ndo_open must restore it after common_open and before phylink_start. Carrier
return, mqprio teardown/replacement and CBS changes must retain the layout.
Only the MMIO and lifecycle boundaries are modelled; mapping and restore
statements are extracted from the supplied patched driver.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]) / 'drivers/net/ethernet/ti'
qos = (root / 'am65-cpsw-qos.c').read_text()
nuss = (root / 'am65-cpsw-nuss.c').read_text()

def function(source, name):
    start = source.index(name + '(')
    start = source.index('{', start)
    depth = 1
    end = start + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start+1:end-1]

setup = function(qos, 'am65_cpsw_setup_mqprio')
start = setup.index('\tfor (tc = 0; tc < num_tc; tc++)')
end = setup.index('\n\tam65_cpsw_tx_pn_shaper_apply', start)
mapping = setup[start:end]
reset = function(qos, 'am65_cpsw_reset_tc_mqprio')
reset_write = re.search(r'writel\(.*?AM65_CPSW_PN_REG_TX_PRI_MAP\);', reset, re.S).group()
restore_name = 'am65_cpsw_q8_restore'
restore = function(qos, restore_name) if restore_name + '(' in qos else ''
opening = function(nuss, 'am65_cpsw_nuss_ndo_slave_open')
linking = function(qos, 'am65_cpsw_qos_link_up')
hook = restore_name + '(port);'
if hook in opening:
    assert opening.index('am65_cpsw_nuss_common_open(common)') < opening.index(hook) < opening.index('phylink_start(')
open_hook = hook if hook in opening else ''
link_hook = hook if hook in linking else ''
constants = '\n'.join(l for l in qos.splitlines() if l.startswith(('#define AM65_CPSW_Q8_', '#define AM65_CPSW_STRICT_')))
# strict priority (ethcap 0027): its getter, class -> FIFO rule and map choice, when the driver has them
helpers = ''
for name in ('bool am65_cpsw_strict_prio', 'static int am65_cpsw_tc_fifo', 'static u32 am65_cpsw_q8_tx_pri_map'):
    if name + '(' in qos:
        start = qos.rindex('\n', 0, qos.index(name + '(')) + 1
        helpers += qos[start:qos.index('\n}\n', start) + 3]
strict = 'am65_cpsw_strict_prio' in helpers
code = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
typedef uint32_t u32;
static bool q8_layout;
static u32 reg;
static unsigned failures;
/* the strict flag lives in the common structure (tx-dma-strict-bins) */
struct am65_cpsw_common {bool pf_tx_dma_strict_bins;};
static struct am65_cpsw_common the_common;
#define strict_prio the_common.pf_tx_dma_strict_bins
struct am65_cpsw_port {u32 *port_base; struct am65_cpsw_common *common;};
#define AM65_CPSW_PN_REG_TX_PRI_MAP 0
#define writel(value, addr) (*(addr) = (value))
#define netdev_set_tc_queue(ndev,tc,count,offset) ((void)(count),(void)(offset))
CONSTANTS
HELPERS
void am65_cpsw_q8_restore(struct am65_cpsw_port *port) { (void)port; RESTORE }
static void open_port(struct am65_cpsw_port *port) {
    (void)port;
    reg = 0x76543210; /* power-domain context lost while last port closed */
    OPEN
}
static void link_up(struct am65_cpsw_port *port) { (void)port; LINK }
static void reset_tc(struct am65_cpsw_port *port) { RESET }
static void mqprio(struct am65_cpsw_port *port) {
    struct {int offset[8], count[8];} q={ {0,1,2,4,5,6,3,7}, {1,1,1,1,1,1,1,1} },
        s={ {0,1,2,3}, {1,1,1,1} }, *qopt=strict_prio ? &s : &q;
    int tc, num_tc=strict_prio ? 4 : 8, i, prio, count, offset; u32 tx_prio_map=0;
    MAPPING
}
static u32 want=0x75436210;
static void check(const char *event) {
    printf("%s: 0x%08x expected 0x%08x\n", event, reg, want); fflush(stdout);
    failures += reg != want;
}
static void lifecycle(struct am65_cpsw_port *p_) {
    struct am65_cpsw_port p=*p_;
    open_port(&p); check("boot before mqprio");
    mqprio(&p); check("mqprio installation");
    open_port(&p); check("ifdown/ifup context loss");
    reg = 0x76543210; /* test carrier restore independently of ndo_open */
    link_up(&p); check("carrier flap with context loss");
    reset_tc(&p); check("mqprio removal");
    mqprio(&p); check("mqprio replacement");
    link_up(&p); check("CBS reconfiguration/link speed change");
    open_port(&p); check("first-boot bounce after shaping");
}
int main(void) {
    struct am65_cpsw_port p={&reg, &the_common};
#ifdef STRICT
    q8_layout=true; strict_prio=true; want=0x00007654;
    puts("strict priority:");
    lifecycle(&p);
    strict_prio=false; want=0x75436210;
    puts("Q8:");
#endif
    (void)lifecycle;
    q8_layout=true;
    open_port(&p); check("boot before mqprio");
    mqprio(&p); check("mqprio installation");
    open_port(&p); check("ifdown/ifup context loss");
    reg = 0x76543210; /* test carrier restore independently of ndo_open */
    link_up(&p); check("carrier flap with context loss");
    reset_tc(&p); check("mqprio removal");
    mqprio(&p); check("mqprio replacement");
    /* CBS changes CIR, never the DMA priority map. FIFO7 remains A. */
    link_up(&p); check("CBS reconfiguration/link speed change");
    open_port(&p); check("first-boot bounce after shaping");
    q8_layout=false; reg=0x12345678;
    am65_cpsw_q8_restore(&p); assert(reg==0x12345678);
    reset_tc(&p); assert(reg==0);
    puts(failures ? "FAIL Q8 lifecycle" :
#ifdef STRICT
         "PASS strict-priority and Q8 lifecycle, legacy opt-out");
#else
         "PASS Q8 lifecycle and legacy opt-out");
#endif
    return failures != 0;
}
"""
if strict:
    code = '#define STRICT 1\n' + code
for key,value in dict(HELPERS=helpers, CONSTANTS=constants, RESTORE=restore, OPEN=open_hook, LINK=link_hook,
                      RESET=reset_write, MAPPING=mapping).items():
    code=code.replace(key,value)
d=Path(tempfile.mkdtemp(prefix='q8-lifecycle-')) # retain compiler fixture
(d/'test.c').write_text(code)
subprocess.run(['cc','-Wall','-Wextra','-Werror',str(d/'test.c'),'-o',str(d/'test')],check=True)
subprocess.run([str(d/'test')],check=True)
