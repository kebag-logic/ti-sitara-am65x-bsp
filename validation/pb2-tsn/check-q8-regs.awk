# SPDX-License-Identifier: Apache-2.0
# Input: od -An -v -tu4 of ethtool -d eth0 raw on little-endian AM62x.
# am65-cpsw-ethtool.c: module ID, byte length INCLUDING header, address/value
# pairs. Parse records, never scan arbitrary payload as register addresses.
function need(addr, expected, label) {
    if (!(addr in reg) || reg[addr] != expected) {
        printf "register: %s = %s, want %.0f WRONG\n", label, (addr in reg) ? reg[addr] : "missing", expected
        bad=1
    }
}
{ for(i=1;i<=NF;i++) { if($i !~ /^[0-9]+$/) bad=1; words[++n]=$i+0 } }
END {
    p=1
    while(p<=n) {
        id=words[p]; bytes=words[p+1]; len=bytes/4
        if(p+1>n || len<2 || len!=int(len) || p+len-1>n) {bad=1;break}
        if(id==4 || id==5 || id==6) {
            if((len-2)%2 || modules[id]++) bad=1
            for(j=p+2;j<p+len;j+=2) {
                a=words[j]; if(a in reg) bad=1
                reg[a]=words[j+1]
            }
        }
        p+=len
    }
    # 0x20018, 0x21004/20/1c, 0x22018/04, 0x22140...15c.
    need(131096,0,"CPSW PTYPE: no priority elevation")
    need(135172,1,"P0 CONTROL: checksum on, VLAN/DSCP remap off")
    need(135200,1985229328,"P0 RX_PRI_MAP: preserve PCP")
    need(139288,1967350288,"P1 TX_PRI_MAP: DMA -> FIFO")
    if(!(135196 in reg) || int(reg[135196]/256)%2) {print "register: P0 round robin/missing WRONG";bad=1}
    if(!(139268 in reg) || int(reg[139268]/2)%4) {print "register: P1 DSCP enabled/missing WRONG";bad=1}
    for(q=0;q<7;q++) need(139584+q*4,0,"P1 CIR FIFO" q ": unshaped")
    if(!(139612 in reg) || reg[139612]<=0) {print "register: FIFO7 CIR must be nonzero WRONG";bad=1}
    print bad ? "registers: FAIL" : "registers: PASS (DMA priority, PCP preserved, FIFO7 alone shaped)"
    exit bad
}
