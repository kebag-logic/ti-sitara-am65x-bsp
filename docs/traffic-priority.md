# Traffic priority and eight queues

Traffic order is class A audio and clock reference, gPTP, MRP, ATDECC/MAAP, interactive traffic, then bulk.

AAF and CRF share one class A transmit FIFO and one CBS shaper. The reservation combines their bandwidth. Class B is disabled.

## Queue layout

FIFO numbers are switch priorities. Higher numbers transmit first. DMA channels and receive flow numbers are separate identifiers.

| Traffic | skb priority | TX DMA channel | TX FIFO | RX flow | NAPI priority / CPU |
|---|---:|---:|---:|---|---|
| class A, AAF **and** CRF | 3, PCP 3 | 7 | 7, one CBS | 2 (a), zero-copy | 68; TX CPU 1, RX CPU 2 |
| spare | none | 3, spare | 6, unused | 3 (b) | 1 / 0 |
| gPTP | 7 | 6 | 5 | 5 (c) | 66 / 0 |
| MRP: MSRP + MVRP | 4 | 5 | 4 | 6 (d) | 58 / 0 |
| ATDECC + MAAP, including relay and unicast AECP | 6 | 4 | 3 | 4 (e) | 39 / 0 |
| reserved, class B disabled | none | 2 | 2 | no class-B service | 1 / 0 |
| interactive: local SSH, ICMP, NTP | 1 | 1 | 1 | 7 (f), **IP at PCP 1 only** | 2 / 0 |
| bulk, iperf, NCM-forwarded non-ATDECC | 0 | 0 | 0 | 1 (g), also unmatched/default traffic | 1 / 0 |
| RX spare | — | — | — | 0 (h) | 1 / 0 |

Active TX DMA order is `7 > 6 > 5 > 4 > 1 > 0`. Active FIFO order is `7 > 5 > 4 > 3 > 1 > 0`.

CPU service priorities are class A 68, gPTP 66, MRP 58, ATDECC/MAAP 39, interactive 2, and bulk/spares 1.

The media application uses priorities 70/69. USB controller interrupts use priority 62 on CPU 3. MRP runs before ATDECC in the control loop.

## Configuration

Kernel parameters enable eight RX flows, zero-copy RX flow 2, and the eight-queue layout:

```text
ti_am65_cpsw_nuss.rx_flows=8 ti_am65_cpsw_nuss.zc_rx_flows=4 ti_am65_cpsw_nuss.q8_layout=1
```

The media sockets use `AVB_XSK=7,2`: transmit queue 7 and receive flow 2. One CBS instance shapes their aggregate reservation.

The shaper sets eight TX channels and disables host round robin. It takes Ethernet down briefly when changing the channel count.

The classifier uses EtherType and PCP. DSCP does not select queues. Unmatched traffic uses RX flow 1; interactive IP requires PCP 1.

PCP 3 remains the class A wire priority. The kernel maps its selected DMA channel to FIFO 7 without changing that wire priority.

RX flow 2 carries AAF and CRF through a bounded handoff. Control frames pass to the network stack.

## Verification

Run `avb-shaper.sh`, `avb-irq.sh check`, and `ethtool -l eth0` on the board. Read the hardware map to confirm the configured FIFO order.

The implementation is in `br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh` and `res/tdm8-pb2/ethcap-patches/`.

The [AM62x technical reference manual](https://www.ti.com/lit/ug/spruiv7d/spruiv7d.pdf), section 12.3.1.4.6, describes priority mapping and the eight egress queues.
