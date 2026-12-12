# What the product is

The Bosphorus bridge connects USB hosts to Milan networks.

![System overview: USB host, bridge, AVB network](../diagrams/system-overview.svg)

*Figure 1. Audio and control over USB, Milan on Ethernet.*

## What it does

| Function | How | Source |
|---|---|---|
| USB audio | UAC2 gadget, 32 channels each way, plus 2 loopback input channels (34 × 32) | [`AVB_USB_CHANNELS=32`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L145) |
| USB control | CDC-NCM network `usb0`; only AVDECC is relayed | [USB control bridge](../control-relay.md) |
| Milan talker | four 8-channel AAF streams and one CRF stream | [`AVB_TALKER_CHANNELS`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L146), [`AVB_CLASS_A_CRF_STREAMS=1`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L53) |
| Milan listener | four 8-channel AAF inputs and one CRF input | [`AVB_LISTENER_CHANNELS`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L147), [CRF input](../../milan-linux/README.md#the-crf-input-stream_input-4) |
| Control plane | `milan-ctrld`, milan-fpga's control firmware on Linux | [milan-linux README](../../milan-linux/README.md) |
| Media plane | `milan-mediad`, AAF and CRF on the media clock | [milan-linux README](../../milan-linux/README.md) |
| Time | `flexptpd`, an IEEE 802.1AS end station | [flexptpd README](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/README.md) |
| Updates | RAUC A/B with signed bundles | [Image build](image-build.md) |

The USB entity stays visible without an Ethernet link.

See [USB entity visibility](../usb-entity-visibility.md).

## Hardware

| Part | Value | Source |
|---|---|---|
| Board | BeagleBoard.org PocketBeagle 2 rev A1, AM6254 | [release v3.96.39](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39) |
| Processor | four Arm Cortex-A53 cores | [build script header](../../build-tdm8-uac2-pb2.sh#L11) |
| Ethernet | Ethernet Cap rev B: DP83867 on CPSW3G port 2 | [ethcap device tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L3) |
| Memory | 512 MiB | [defconfig comment](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L102) |
| USB | USB-C in peripheral role | [upstream `k3-am62-pocketbeagle2.dts`](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L379) |

## Software on the board

![Software stack: scripts, daemons, kernel, hardware](../diagrams/software-stack.svg)

*Figure 2. Four layers; arrows show who drives whom.*

| Layer | Component | Role | Source |
|---|---|---|---|
| Boot | `S05avb-link` | prepares eth0, starts PHY training | [S05avb-link](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S05avb-link) |
| Boot | `S07avb-early` | admits the port, starts the stack early | [S07avb-early](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S07avb-early) |
| Boot | `S95avb` | placement, admission, gPTP, bridge | [S95avb](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb) |
| Boot | `S99bootgood` | marks a healthy slot good | [S99bootgood](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |
| Daemon | `flexptpd` | gPTP, status block in `/dev/shm` | [flexptpd README](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/README.md) |
| Daemon | `milan-ctrld`, `milan-mediad` | control plane, media plane | [milan-linux README](../../milan-linux/README.md) |
| Daemon | control relay | AVDECC between usb0 and eth0 | [control-relay.sh](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh) |
| Kernel | CPSW patches | strict queues, CBS, admission gate | [ethcap patches](../../res/tdm8-pb2/ethcap-patches) |
| Kernel | NCM and UAC2 patches | usb0 pacing, audio channel counts | [NCM patches](../../res/tdm8-pb2/ncm-patches), [UAC2 patches](../../res/tdm8-pb2/uac2-patches) |

## References

| Source |
|---|
| [Release v3.96.39 page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39) |
| [milan-linux README](../../milan-linux/README.md) |
| [Traffic priority](../traffic-priority.md) |
| [Link policy](../link-policy.md) |
| [Runtime diagnostics](../runtime-diagnostics.md) |
| [Related project: milan-fpga](../related-projects.md) |
