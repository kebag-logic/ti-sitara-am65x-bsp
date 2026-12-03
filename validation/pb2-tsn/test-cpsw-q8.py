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
getter=src[src.index("bool am65_cpsw_q8_layout(void)"):src.index("static bool am65_cpsw_q8_valid(")]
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
"""
main=r"""
int main(void){
 struct tc_mqprio_qopt q={.num_tc=8,.prio_tc_map={0,1,0,7,4,0,3,5},
    .offset={0,1,2,4,5,6,3,7},.count={1,1,1,1,1,1,1,1}};
 assert(am65_cpsw_q8_valid(&q));
 for(int i=0;i<8;i++){q.offset[i]^=1;assert(!am65_cpsw_q8_valid(&q));q.offset[i]^=1;}
 for(int i=0;i<16;i++){q.prio_tc_map[i]^=1;assert(!am65_cpsw_q8_valid(&q));q.prio_tc_map[i]^=1;}
 q.num_tc=4;assert(!am65_cpsw_q8_valid(&q));q.num_tc=8;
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
}
""".replace("MAPPING",mapping).replace("CONTROL",control)
with tempfile.TemporaryDirectory(prefix="q8-driver-") as d:
 p=Path(d)/"test.c"; p.write_text(stub+constants+"\n"+getter+validate+main)
 subprocess.run(["cc","-Wall","-Wextra","-Werror",str(p),"-o",str(Path(d)/"test")],check=True)
 subprocess.run([str(Path(d)/"test")],check=True)
