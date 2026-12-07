#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compile Q8 validation and mapping from the actual patched driver."""
from pathlib import Path
import subprocess
import sys
import tempfile
src=(Path(sys.argv[1])/"drivers/net/ethernet/ti/am65-cpsw-qos.c").read_text()
a=src.index("static bool am65_cpsw_q8_valid("); z=src.index("\nenum timer_act",a)
validate=src[a:z]
a=src.index("\tfor (tc = 0; tc < num_tc; tc++)",src.index("static int am65_cpsw_setup_mqprio"))
z=src.index("\twritel(tx_prio_map",a)
mapping=src[a:z]
nuss=(Path(sys.argv[1])/"drivers/net/ethernet/ti/am65-cpsw-nuss.c").read_text()
a=nuss.index("\tval = AM65_CPSW_P0_REG_CTL_RX_CHECKSUM_EN;",nuss.index("static int am65_cpsw_nuss_common_open"))
z=nuss.index("\twritel(val, host_p->port_base + AM65_CPSW_P0_REG_CTL);",a)
control=nuss[a:z]
constants="\n".join(line for line in nuss.splitlines() if line.startswith("#define AM65_CPSW_P0_REG_CTL_RX_") and ("CHECKSUM_EN" in line or "REMAP_VLAN" in line))
a=src.index("bool am65_cpsw_q8_layout(void)")
getter=src[a:src.index("\n}",a)+2]
def function(name):
 a=src.index(name+"(")
 a=src.rindex("\n",0,a)+1
 return src[a:src.index("\n}\n",a)+3]
# strict priority (ethcap 0027): its getter, the class -> FIFO rule and its layout check, when the driver has them
strict=""
new="bool am65_cpsw_strict_prio(struct am65_cpsw_common *common)" in src
if new:
 strict="".join(function(n) for n in ("bool am65_cpsw_strict_prio","static int am65_cpsw_tc_fifo","static bool am65_cpsw_strict_valid"))
stub=r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#define BIT(n) (1U << (n))
static bool q8_layout;
typedef uint32_t u32; typedef uint16_t u16; typedef uint8_t u8;
struct tc_mqprio_qopt {u8 num_tc,prio_tc_map[16];u16 offset[8],count[8];};
#define netdev_set_tc_queue(ndev,tc,count,offset) ((void)(count),(void)(offset))
/* the strict flag lives in the common structure (tx-dma-strict-bins) */
struct am65_cpsw_common {bool pf_tx_dma_strict_bins;};
static struct am65_cpsw_common the_common;
struct am65_cpsw_port {struct am65_cpsw_common *common;};
static struct am65_cpsw_port the_port={&the_common};
"""
main=r"""
#ifdef STRICT
static unsigned strict_map(struct tc_mqprio_qopt *qopt){
 struct am65_cpsw_port *port=&the_port; (void)port;
 int num_tc=qopt->num_tc,tc,i,prio,count,offset; unsigned tx_prio_map=0;
 MAPPING
 return tx_prio_map;
}
#endif
int main(void){
 struct am65_cpsw_port *port=&the_port; (void)port;
 struct tc_mqprio_qopt q={.num_tc=8,.prio_tc_map={0,1,0,7,4,0,3,5},
    .offset={0,1,2,4,5,6,3,7},.count={1,1,1,1,1,1,1,1}};
 assert(Q8_VALID(&q));
 for(int i=0;i<8;i++){q.offset[i]^=1;assert(!Q8_VALID(&q));q.offset[i]^=1;}
 for(int i=0;i<16;i++){q.prio_tc_map[i]^=1;assert(!Q8_VALID(&q));q.prio_tc_map[i]^=1;}
 q.num_tc=4;assert(!Q8_VALID(&q));q.num_tc=8;
 struct tc_mqprio_qopt *qopt=&q;
 int num_tc=8,tc,i,prio,count,offset; bool q8=true;
 unsigned tx_prio_map=0;
 (void)q8;
 MAPPING
 assert(tx_prio_map==0x75436210U);
 assert(((tx_prio_map>>12)&7)==6 && ((tx_prio_map>>28)&7)==7);
 for(int enabled=0;enabled<2;enabled++) {
  q8_layout=enabled; u32 val;
  CONTROL
  assert(!!(val & AM65_CPSW_P0_REG_CTL_RX_REMAP_VLAN)==!enabled);
  assert(val & AM65_CPSW_P0_REG_CTL_RX_CHECKSUM_EN);
  for(int pcp=0;pcp<8;pcp++) {
   int dma=0; /* relayed bulk */
   int thread=(val & AM65_CPSW_P0_REG_CTL_RX_REMAP_VLAN)?pcp:dma;
   if(enabled) assert(((tx_prio_map>>(4*thread))&7)==0);
   dma=7; /* AAF and CRF, preserving wire PCP3 */
   thread=(val & AM65_CPSW_P0_REG_CTL_RX_REMAP_VLAN)?pcp:dma;
   if(enabled) assert(((tx_prio_map>>(4*thread))&7)==7);
  }
 }
 puts("PASS actual Q8 driver: 25 malformed layouts rejected; RX_REMAP_VLAN=0 in Q8, =1 in legacy; all PCPs bulk DMA0 -> FIFO0, media DMA7 -> FIFO7; map 0x75436210");
#ifdef STRICT
 /* strict priority: tc n on queue n; skb priority 3 class A, 7 gPTP, 4 MRP, the rest tc 0 */
 q8_layout=true; the_common.pf_tx_dma_strict_bins=true;
 struct tc_mqprio_qopt s={.num_tc=4,.prio_tc_map={0,0,0,3,1,0,0,2},.offset={0,1,2,3},.count={1,1,1,1}};
 assert(Q8_VALID(&s));
 int rejected=0;
 for(int i=0;i<4;i++){s.offset[i]^=1;assert(!Q8_VALID(&s));s.offset[i]^=1;rejected++;}
 for(int i=0;i<4;i++){s.count[i]=2;assert(!Q8_VALID(&s));s.count[i]=1;rejected++;}
 for(int i=0;i<16;i++){s.prio_tc_map[i]^=1;assert(!Q8_VALID(&s));s.prio_tc_map[i]^=1;rejected++;}
 assert(!Q8_VALID(&q)); rejected++; /* the eight-queue layout */
 s.num_tc=8; assert(!Q8_VALID(&s)); s.num_tc=4; rejected++;
 unsigned m=strict_map(&s);
 assert(m==0x00007654U);
 /* thread t -> FIFO: class A 3 -> 7, gPTP 2 -> 6, MRP 1 -> 5, shared 0 -> 4: strictly decreasing */
 for(int t=0;t<3;t++) assert(((m>>(4*(t+1)))&7) > ((m>>(4*t))&7));
 { u32 val; CONTROL assert(!(val & AM65_CPSW_P0_REG_CTL_RX_REMAP_VLAN)); }
 the_common.pf_tx_dma_strict_bins=false; q8_layout=false; assert(am65_cpsw_tc_fifo(&the_common,3)==3); q8_layout=true;
 assert(am65_cpsw_tc_fifo(&the_common,3)==3); the_common.pf_tx_dma_strict_bins=true; assert(am65_cpsw_tc_fifo(&the_common,3)==7);
 /* the flag alone, without Q8, keeps the eight-class layout's FIFOs */
 q8_layout=false; assert(am65_cpsw_tc_fifo(&the_common,3)==3); q8_layout=true;
 printf("PASS strict priority: layout accepted, %d malformed layouts rejected; map 0x%08x (class A FIFO 7, gPTP 6, MRP 5, shared 4); RX_REMAP_VLAN=0\n", rejected, m);
#endif
}
""".replace("MAPPING",mapping).replace("CONTROL",control)
if "am65_cpsw_strict_valid" in strict:
 main="#define STRICT 1\n"+main
# the strict driver validates a layout against the common structure's flag
main=("#define Q8_VALID(q) am65_cpsw_q8_valid(&the_common,(q))\n" if new else "#define Q8_VALID(q) am65_cpsw_q8_valid(q)\n")+main
with tempfile.TemporaryDirectory(prefix="q8-driver-") as d:
 p=Path(d)/"test.c"; p.write_text(stub+constants+"\n"+getter+strict+validate+main)
 subprocess.run(["cc","-Wall","-Wextra","-Werror",str(p),"-o",str(Path(d)/"test")],check=True)
 subprocess.run([str(Path(d)/"test")],check=True)
