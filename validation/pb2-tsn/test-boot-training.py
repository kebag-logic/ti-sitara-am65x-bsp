#!/usr/bin/env python3
"""Exercise the DP83867 boot and first-attach path with a register model."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]).read_text()
def function(name):
    start = source.index("static int " + name + "(struct phy_device *phydev)\n{")
    return source[start:source.index("\n}", start) + 2]

model = """
#include <assert.h>
#include <stdbool.h>
#define MII_BMCR 0
#define MII_ADVERTISE 4
#define MII_CTRL1000 9
#define ADVERTISE_CSMA 1
#define ADVERTISE_100FULL 0x100
#define ADVERTISE_1000HALF 0x100
#define ADVERTISE_1000FULL 0x200
#define BMCR_ANENABLE 0x1000
#define BMCR_PDOWN 0x800
#define BMCR_RESET 0x8000
#define BMCR_ISOLATE 0x400
#define MDIO_MMD_AN 7
#define MDIO_AN_EEE_ADV 60
#define DP83867_DEVADDR 31
#define DP83867_CFG4 0x31
#define DP83867_CFG4_PORT_MIRROR_EN 1
#define DP83867_PORT_MIRROING_KEEP 0
#define DP83867_PORT_MIRROING_EN 1
#define DP83867_CTRL 31
#define DP83867_SW_RESET 0x8000
#define DP83867_SW_RESTART 0x4000
#define MII_DP83867_PHYCTRL 16
#define DP83867_PHYCR_FORCE_LINK_GOOD 1
#define DP83867_DSP_FFE_CFG 12
#define usleep_range(a,b) ((void)0)
#define phydev_info(...) ((void)0)
struct dp83867_private { bool boot_training; int port_mirroring; };
struct phy_device { struct dp83867_private *priv; };
static int reg[32], eee=6, resets, trains, fail_eee;
static int phy_read(struct phy_device *p,int r){return reg[r];}
static int phy_write(struct phy_device *p,int r,int v){
    if(r==DP83867_CTRL && v==DP83867_SW_RESET) resets++;
    reg[r]=v; return 0;
}
static int phy_modify(struct phy_device*p,int r,int m,int v){reg[r]=(reg[r]&~m)|v;return 0;}
static int phy_modify_mmd(struct phy_device*p,int d,int r,int m,int v){return 0;}
static int phy_read_mmd(struct phy_device*p,int d,int r){return eee;}
static int phy_write_mmd(struct phy_device*p,int d,int r,int v){
    if(d==MDIO_MMD_AN){if(fail_eee)return -1;eee=v;}return 0;
}
static int genphy_restart_aneg(struct phy_device*p){
    assert(reg[4]==0x101 && (reg[9]&0x300)==0x200 && !eee);
    reg[0]=BMCR_ANENABLE;trains++;return 0;
}
"""
test = """
int main(void){
    struct dp83867_private priv={0};
    struct phy_device p={&priv};
    assert(!dp83867_boot_train(&p) && trains==1 && resets==1);
    assert(!dp83867_phy_reset(&p) && resets==1);
    assert(!dp83867_phy_reset(&p) && resets==2);
    assert(!dp83867_boot_train(&p)); eee=4;
    assert(!dp83867_phy_reset(&p) && resets==4);
    fail_eee=1;
    assert(dp83867_boot_train(&p)<0 && !priv.boot_training && trains==2);
}
"""
with tempfile.TemporaryDirectory() as d:
    exe = Path(d)/"training"
    subprocess.run([os.environ.get("HOSTCC","cc"), "-std=c11", "-x", "c",
                    "-", "-o", str(exe)], input=model+function("dp83867_phy_reset")+
                   function("dp83867_boot_train")+test, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS probe, full-duplex and PAUSE/EEE policy, first attach, reset fallback and MDIO failure")
