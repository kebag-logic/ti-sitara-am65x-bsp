#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compile the actual ethtool register dumper with two different slave ports."""
from pathlib import Path
import subprocess
import sys
import tempfile
src=(Path(sys.argv[1])/'drivers/net/ethernet/ti/am65-cpsw-ethtool.c').read_text()
a=src.index('#define AM65_CPSW_REGDUMP_VER');z=src.index('\n};',src.index('static const struct am65_cpsw_regdump_item'))+3
table=src[a:z]
a=src.index('static void am65_cpsw_get_regs(');z=src.index('\nstatic int am65_cpsw_get_sset_count',a)
fn=src[a:z]
code=r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
typedef uint32_t u32;
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define ALE_ENTRY_WORDS 3
static unsigned char mmio[0x40000];
struct am65_cpsw_common {unsigned char *ss_base; void *ale;};
struct am65_cpsw_port {unsigned char *port_base;};
struct net_device {struct am65_cpsw_common common; struct am65_cpsw_port port;};
struct ethtool_regs {u32 version;};
#define am65_ndev_to_common(n) (&(n)->common)
#define am65_ndev_to_port(n) (&(n)->port)
#define cpsw_ale_get_num_entries(a) ((void)(a),0)
#define cpsw_ale_dump(a,p) ((void)(a),(void)(p))
static u32 readl_relaxed(unsigned char *p) {return *(u32 *)p;}
TABLE
FUNCTION
int main(void) {
 struct net_device n={.common={mmio,0}}; struct ethtool_regs r;
 u32 buf[8192]; unsigned fail=0;
 for (unsigned port=1;port<=2;port++) {
  unsigned base=0x21000+port*0x1000;
  n.port.port_base=mmio+base;
  *(u32 *)(mmio+0x22018)=0x76543210;
  *(u32 *)(mmio+base+0x18)=0x75436210;
  am65_cpsw_get_regs(&n,&r,buf);
  unsigned pos=0, found=0;
  for(unsigned k=0;k<ARRAY_SIZE(am65_cpsw_regdump);k++) {
   unsigned id=buf[pos], words=buf[pos+1]/4;
   if(id==AM65_CPSW_REGDUMP_MOD_CPSW_P1) {
    for(unsigned j=pos+2;j<pos+words;j+=2)
     if(buf[j]==base+0x18 && buf[j+1]==0x75436210) found++;
   }
   pos+=words;
  }
  printf("active P%u: expected map present %u\n",port,found);
  fail += found!=1;
 }
 return fail!=0;
}
""".replace('TABLE',table).replace('FUNCTION',fn)
d=Path(tempfile.mkdtemp(prefix='q8-regdump-'))
(d/'test.c').write_text(code)
subprocess.run(['cc','-Wall','-Wextra','-Werror',str(d/'test.c'),'-o',str(d/'test')],check=True)
subprocess.run([str(d/'test')],check=True)
