# Owner invariants and where they are enforced

Each rule below holds in every release image.

The table names the enforcing file and the check.

![Strict transmit order, class A first](../diagrams/traffic-priority.svg)

*Figure 1. The transmit order on eth0, highest first.*

## The rules

| Rule | Enforced by | Checked by |
|---|---|---|
| Strict order: class A, gPTP, MRP, ATDECC and MAAP, best effort | [`avb-shaper.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L78) queue layout, [`avb-prio.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-prio.sh) classifiers, [`ti,tx-dma-strict-priority`](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L222) with ethcap patches `0024` to `0034` | [`check-prio.sh`](../../validation/pb2-tsn/check-prio.sh), [Traffic priority](../traffic-priority.md) |
| CBS on class A only | [`AVB_SHAPER=cbs`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L40), [`AVB_CLASS_B_MBIT=0`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L60), [CBS offload patch](../../res/tdm8-pb2/ethcap-patches/0011-am65-cpsw-cbs-offload.patch) | [`avb-shaper.sh verify`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L553), [`check-shaper.sh`](../../validation/pb2-tsn/check-shaper.sh) |
| PAUSE and EEE off | [`eee-broken-*`](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L282) in the device tree, [`avb-link.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-link.sh), [`avb-pause`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/network/if-pre-up.d/avb-pause) | [`check-ethcap-dtb.sh`](../../res/tdm8-pb2/check-ethcap-dtb.sh), `avb-link.sh check`, [Link policy](../link-policy.md) |
| USB entity visible without an Ethernet link | [`usb_control.c`](../../milan-linux/src/usb_control.c) gives the entity a usb0 socket | [USB entity visibility](../usb-entity-visibility.md) tests |
| usb0 at most 50 Mbit/s each way | [NCM patch `0004`](../../res/tdm8-pb2/ncm-patches/0004-usb-gadget-ncm-pace-bulk-requests.patch) caps `bulk_mbps` at 50; [`TDM8_NCM_BULK_MBPS=50`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env#L17) | read back by [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L339) |
| Entity visible in under 20 s | early start by [`S07avb-early`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S07avb-early); [ADP link-up burst](../../milan-linux/patches/milan-fpga/0019-adp-announce-at-link-up.patch); after a service restart, [milan-ctrld `-A`](../../milan-linux/src/milan_ctrld.c#L414) | measured only, see the [release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest) |
| CPU fixed at 1.4 GHz, no power steering | [`kl-pb2-am62.config`](../../res/kl-pb2-am62.config) (performance governor only, no cpuidle), [`opp1400.dtsi`](../../res/tdm8-pb2/k3-am62-pocketbeagle2-opp1400.dtsi), [`cpu-lock.sh pin`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/cpu-lock.sh) at boot | [`check-cpu-dtb.sh`](../../res/tdm8-pb2/check-cpu-dtb.sh), `cpu-lock.sh check`, [CPU frequency](cpu-frequency.md) |
| Diagnostics off by default | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag): a missing file means off | [Runtime diagnostics](../runtime-diagnostics.md) |

The 20 s rule is measured, not gated.

The release page reports a median of 10.6 s.

## Admission: the gate behind the rules

The kernel holds the port closed after every open.

`S95avb` opens it only after the checks pass.

| Step | Script action | Source |
|---|---|---|
| Place NAPI threads on their CPUs | `avb-irq.sh napi` | [`admit_port`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L144) |
| Verify queues, shaper and PHY policy | `avb-shaper.sh verify`, `avb-link.sh check` | [`check_port`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L97) |
| Arm the port for this open | `avb-shaper.sh admit <open id>` | [`admit_port`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L144) |
| On failure | the port goes down | [`port_failed`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L75) |

A refused admission never leaves the port open.

## CPU plan

| CPU | Work | Source |
|---|---|---|
| 0 | housekeeping, `flexptpd`, `milan-ctrld`, interrupts, usb0 receive | [CPU placement comment](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L160) |
| 1 | talker thread, class A transmit NAPI | [`AVB_RT_CPU=1`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L170) |
| 2 | listener and CRF input threads, class A receive NAPI | [`AVB_RX_CPU=2`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L171) |
| 3 | playout to the gadget, USB controller interrupt | [`AVB_PLAYOUT_CPU=3`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L172) |

The kernel command line isolates CPUs 1 to 3.

See [`PB2_ETHCAP_APPEND`](../../build-tdm8-uac2-pb2.sh#L144).

## References

| Source |
|---|
| [Traffic priority](../traffic-priority.md) |
| [Link policy](../link-policy.md) |
| [USB control bridge](../control-relay.md) |
| [USB entity visibility](../usb-entity-visibility.md) |
| [Runtime diagnostics](../runtime-diagnostics.md) |
| IEEE 802.1Q-2018 8.6.8.2: CBS, cited in [patch `0011`](../../res/tdm8-pb2/ethcap-patches/0011-am65-cpsw-cbs-offload.patch) |
| IEEE 802.1Q-2018 34.3, Milan v1.2 4.3.3.2: cited in [`avb-shaper.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L19) |
| [Latest release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest), known issues |
