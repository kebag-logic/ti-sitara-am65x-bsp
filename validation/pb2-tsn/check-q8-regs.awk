# SPDX-License-Identifier: Apache-2.0
# Input: od -An -v -tu4 of ethtool -d eth0 raw on little-endian AM62x, strict priority.
# -v idle=KBITS: class A's cbs idle slope, FIFO7's CIR then checked exactly;
# -v hz=HZ: CPPI_ICLK (default 250 MHz).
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
    # PB2 ethcap ethernet0 is cpsw_port2 (0x23000), not disabled P1.
    if (port == "") port=2
    if (port !~ /^[12]$/) { print "invalid CPSW port"; exit 1 }
    base=135168+4096*port
    label="P" port
    need(131096,0,"CPSW PTYPE: no priority elevation")
    need(135172,1,"P0 CONTROL: checksum on, VLAN/DSCP remap off")
    need(135200,1985229328,"P0 RX_PRI_MAP: preserve PCP")
    # strict priority (ethcap 0025): DMA channel c -> FIFO c + 4, class A on 7
    need(base+24,30292,label " TX_PRI_MAP: DMA -> FIFO 0x00007654")
    # header priority 3 (class A) -> host queue 7, 2 (the external port's,
    # untagged non-IP) -> 6, all else 0 (ethcap 0031): class A first toward
    # the host, untagged control second, IP last
    need(135192,30208,"P0 TX_PRI_MAP: class A, then untagged control 0x00007600")
    if(!(135196 in reg) || int(reg[135196]/256)%2) {print "register: P0 round robin/missing WRONG";bad=1}
    # the external port: DSCP on for IPv4 and IPv6 with an all-zero map (IP at
    # priority 0), and port priority 2 for the rest of the untagged frames
    if(!((base+4) in reg) || int(reg[(base+4)]/2)%4 != 3) {print "register: " label " DSCP_IPV4_EN/DSCP_IPV6_EN not both on/missing WRONG";bad=1}
    for(q=0;q<8;q++) need(base+288+q*4,0,label " DSCP map " q ": every DSCP to priority 0")
    if(!((base+20) in reg) || int(reg[(base+20)]/8192)%8 != 2) {print "register: " label " PORT_VLAN priority not 2/missing WRONG";bad=1}
    for(q=0;q<7;q++) need(base+320+q*4,0,label " CIR FIFO" q ": unshaped")
    for(q=0;q<7;q++) need(base+352+q*4,0,label " EIR FIFO" q ": unshaped")
    # no rate limit on any host TX channel (P0_PRI_CIR, tx_maxrate): only class A's FIFO is shaped
    for(q=0;q<8;q++) need(135488+q*4,0,"P0 CIR channel " q ": no host rate cap")
    # FIFO7, class A: its cbs alone (am65_cpsw_qos_cbs_apply). No excess rate
    # (SPRUIV7D 12.3.1.4.6.6.2: a nonzero EIR lets the FIFO send above its
    # CIR); and, given the cbs idle slope (-v idle=, kbit/s), the CIR the
    # driver writes for it: idle * 32768 * 1000 / CPPI_ICLK rounded up
    # (am65_cpsw_qos_tx_rate_calc_kbps; -v hz=, default 250 MHz: SPRUIV7D
    # Table 5-40, MAIN_SYSCLK0 500 MHz, CPPI_ICLK = MAIN_SYSCLK0/2)
    need(base+380,0,label " EIR FIFO7: class A, no excess rate")
    if (idle != "") {
        if (hz == "" || hz + 0 <= 0) hz = 250000000
        want = idle * 32768 * 1000 / hz
        if (want != int(want)) want = int(want) + 1
        need(base+348,want,label " CIR FIFO7: class A's cbs, idle slope " idle " kbit/s at CPPI_ICLK " hz " Hz")
    } else if(!((base+348) in reg) || reg[(base+348)]<=0) {print "register: FIFO7 CIR must be nonzero WRONG";bad=1}
    print bad ? "registers: FAIL" : "registers: PASS (fixed priority, DMA -> FIFO 4..7, class A then untagged control to host, port priority 2 with a zero DSCP map, PCP preserved, FIFO7 alone shaped" (idle != "" ? ", its CIR the cbs idle slope's, no EIR)" : ", no EIR)")
    exit bad
}
