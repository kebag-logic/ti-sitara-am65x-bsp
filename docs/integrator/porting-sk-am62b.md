# Porting the bridge to TI SK-AM62B-P1

> **NOT validated on SK-AM62B-P1 hardware.** The device tree, kernel, root file system and `usb` boot label below are in this tree and checked offline.
>
> No bridge image has run on that board yet.
>
> The A/B card (bootchooser, RAUC bundles) is not ported.

Both boards carry the same AM6254 processor.

Most of the port is device tree and configuration.

![Porting map, PocketBeagle 2 to SK-AM62B-P1](../diagrams/porting-map.svg)

*Figure 1. Red must change, orange is a choice, green stays.*

## The two boards

| Item | PocketBeagle 2 + Ethernet Cap | SK-AM62B-P1 | Sources |
|---|---|---|---|
| Processor | AM6254, four Cortex-A53 | AM6254, four Cortex-A53, one R5F, one M4F | [build script](../../build-tdm8-uac2-pb2.sh#L11); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.1.2, [TI tool page](https://www.ti.com/tool/SK-AM62B-P1) |
| Memory | 512 MiB | 2 GB DDR4 | [upstream PB2 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L37); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.1.4 |
| Ethernet ports | one, on the cap | two RJ45, both 1000/100 Mb/s | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.12 |
| PHY | DP83867 at MDIO address 0 | two DP83867, addresses 0 and 1 | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L250); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.12.1-2 |
| CPSW port used | port 2 (RGMII2); port 1 disabled | port 2 (RGMII2) with PHY 1, as on the cap; port 1 and PHY 0 disabled | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L230); [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) |
| PHY reference clock | not documented here | 25 MHz from an LMK1C1103 buffer | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.1 |
| PTP clock | CPTS of CPSW3G | the same CPTS, same SoC | [defconfig comment](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L75); [upstream AM62 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-main.dtsi#L716) |
| Bridge audio path | UAC2 USB gadget | UAC2 USB gadget, unchanged | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L256) |
| On-board audio | none | TLV320AIC3106 codec on McASP1, its 3.5 mm jack the bridge's jack output (playback only) | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.5; [The jack output](#the-jack-output) |
| USB-C for the gadget | `usb0`, `dr_mode = "peripheral"` | J13 on USB0, dual role through a TPS65988 | [upstream PB2 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L379); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.10.2, [upstream SK tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62x-sk-common.dtsi#L360) |
| Power | not documented here | USB Type-C input, 5 V to 15 V | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.1.3 |
| Reset | not documented here | RESETSTATz resets main-domain peripherals | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.2 |
| Boot media | microSD | microSD, 32 GB eMMC, OSPI; DIP switches select | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.11.3, 2.1.6.16.2 |
| Console | `ttyS3` on header pins | `ttyS2` on the XDS110 USB port | [PB2 defconfig](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L29); [SK defconfig](../../br2-external/configs/ti_sk_am62b_avb_defconfig) |
| Ethernet pin mux | RGMII2 on header pins | on-board RGMII pins in the upstream tree | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts); [upstream SK tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62x-sk-common.dtsi#L219) |

The upstream SK tree also serves SK-AM62B-P1 in this BSP.

See the [SK build script](../../build-tdm8-uac2-sk.sh#L11).

## What must change

| BSP piece | Today | On SK-AM62B-P1 | Source |
|---|---|---|---|
| Defconfig | [`bb_pocketbeagle2_avb_defconfig`](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | done: [`ti_sk_am62b_avb_defconfig`](../../br2-external/configs/ti_sk_am62b_avb_defconfig) is the PB2 one but for the getty (`ttyS2`), the overlays and the post-build | both defconfigs |
| Overlay | [`bb-pocketbeagle2` overlay](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay) | done: layered, not copied: common, then `bb-pocketbeagle2`, then [`ti-sk-am62b`](../../br2-external/board/ti-sk-am62b/rootfs-overlay) (its `tdm8.env` only); the SK [post-build](../../br2-external/board/ti-sk-am62b/post-build.sh) runs the PB2 one, then sets `AVB_IDENTIFY_BUTTON` and the RAUC compatible | both overlays |
| Device tree | [`k3-am62-pocketbeagle2-ethcap.dts`](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts) | a new tree on `k3-am625-sk.dts`, see below | this page |
| CPSW admission patch | [`0037`](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch) | apply unchanged; it needs exactly one enabled CPSW port | [port check in `0037`](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L426) |
| PHY boot training | [`0038`](../../res/tdm8-pb2/ethcap-patches/0038-dp83867-start-boot-training-at-probe.patch) | apply unchanged; same DP83867 | [patch](../../res/tdm8-pb2/ethcap-patches/0038-dp83867-start-boot-training-at-probe.patch) |
| Device tree check | [`check-ethcap-dtb.sh`](../../res/tdm8-pb2/check-ethcap-dtb.sh) | done: `check-ethcap-dtb.sh <dtb> 1`, the PHY at MDIO address 1; [`build-tdm8-uac2-sk.sh`](../../build-tdm8-uac2-sk.sh) runs it | [script](../../res/tdm8-pb2/check-ethcap-dtb.sh) |
| Register checker | `check-q8-regs.awk` expects port 2 | unchanged: the SK bridge is on port 2 too | [Traffic priority](../traffic-priority.md#verification) |
| `/etc/network/interfaces` | eth0 is the AVB port | done: the SK overlay no longer has its own; the PB2 file applies, eth0 | [PB2 interfaces](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/network/interfaces) |
| RAUC | `compatible=pocketbeagle2-am62x`, slots `mmcblk1p2`, `mmcblk1p3` | compatible `sk-am62b-p1-am62x` (post-build); same slots, the SK microSD is `mmcblk1` too. Bundles for it: not yet | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Bootchooser | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in) | not yet: its LEDs `led-1` to `led-4` are PB2 names, its device tree is the cap's, and [`pb2-ab-env.sh`](../../res/uboot/pb2-ab-env.sh) patches the BeagleBoard U-Boot fork, while the SK builds `u-boot-official` `am62x_evm` | [script](../../res/ab/pb2-boot.cmd.in) |
| Bootloader files | PB2 `tiboot3.bin` | the SK's own, matched to its silicon type | [Silicon variants](../boards/silicon.md) |
| Console | `ttyS3` | `ttyS2`, already set | [SK defconfig](../../br2-external/configs/ti_sk_am62b_avb_defconfig) |
| Entity model | [`config/`](../../milan-linux/config), model ID `0x024B4C4250420202` | done: [`config/sk-am62b/`](../../milan-linux/config/sk-am62b), model ID `0x024B4C534B000101`, the PB2 model plus the jack's two clusters; `BR2_PACKAGE_MILAN_BRIDGE_PROFILE` in the SK defconfig | [The jack output](#the-jack-output) |

### The new device tree

| Change | Why | Source |
|---|---|---|
| Copy the strict CPSW properties | strict DMA order and fixed host priority | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L215) |
| Disable `cpsw_port1` and PHY 0, keep `cpsw_port2` with PHY 1, give it the eFuse MAC | the gate needs one port; the same port as the cap, so the port 2 tooling applies unchanged | [`0037`](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L426), [ethcap comment](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L230) |
| Add `eee-broken-100tx`, `eee-broken-1000t`, `kebag-logic,boot-training` and the DP83867 ID to PHY 1 | EEE off, copper training at probe (patch `0038`) | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L282), [Link policy](../link-policy.md) |
| Set `dr_mode = "peripheral"` on `usb0` | the gadget needs the device role | [upstream PB2 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L379) |
| Add the TPS6521904 PMIC (0x30, `main_i2c0`, nINT on EXTINTn) with `ti,power-button` | SW5 is its push button: identify, as `tps65219-pwrbutton`, `KEY_POWER` (`milan-ctrld -b`); mainline's SK tree has no PMIC | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), [Identify](../../milan-linux/IDENTIFY.md) |
| `/leds/led-3` `kl:identify` on LD11, TCA6424 line 23 | the identify LED; LD1 keeps the heartbeat | SPRUJ40F Table 2-26 |

| Make the codec's card playback only, headphone routes only | the jack output; the mic and line inputs stay unpowered | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), "The headphone jack" |

The `usb0` override is unverified on this board's PD controller.

Check the role with `cat /sys/class/udc/*/state` after attach.

## The jack output

The SK adds one thing the PocketBeagle 2 cannot have: its 3.5 mm headphone jack as a Milan output. Only the SK image has it.

The PocketBeagle 2's model, AEM, USB descriptors and daemons' behaviour are unchanged.

| Piece | What it does | Source |
|---|---|---|
| Device tree | Reuses mainline's codec, MCLK, McASP1 and `simple-audio-card` "AM62x-SKEVM" (Linux 7.1 `k3-am62x-sk-common.dtsi` lines 93-126, 243-250, 385-395, 503-517); makes the card playback only, headphone routes only | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) |
| Entity model | STREAM_PORT_INPUT 3 has 10 AUDIO_CLUSTERs: "AVB In 25" to "AVB In 32", then "Jack Out L" and "Jack Out R" (descriptors 32 and 33); the outputs' clusters follow at 34 to 65 | [`endstation_sk_am62b_bridge.yaml`](../../milan-linux/config/sk-am62b/endstation_sk_am62b_bridge.yaml) |
| Media plane | `milan-mediad -j PCM`: a second playout on the board's media clock, into the codec through a software rate converter the playout's servo steers | [`asrc.h`](../../milan-linux/src/asrc.h), [`milan_mediad.c`](../../milan-linux/src/milan_mediad.c) |
| Start | `AVB_JACK_PCM`, `AVB_JACK_SETUP` in `avb.env` (SK post-build); `milan-bridge.sh` sets the mixer once, then passes `-j` | [SK post-build](../../br2-external/board/ti-sk-am62b/post-build.sh), [`sk-jack-mixer.sh`](../../br2-external/board/ti-sk-am62b/rootfs-overlay/usr/sbin/sk-jack-mixer.sh) |
| USB names | `TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2`: the gadget skips the jack's two names in the cluster-names file | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) |

How to connect it from a controller, its latency and its clocking: [bring-up checklist, the jack output](bring-up-sk-am62b.md#the-jack-output).

## What stays

| BSP piece | Why it stays | Source |
|---|---|---|
| CPSW patches `0001` to `0038` | same SoC, same driver | [ethcap patches](../../res/tdm8-pb2/ethcap-patches) |
| NCM and UAC2 patches | same USB controller | [NCM](../../res/tdm8-pb2/ncm-patches), [UAC2](../../res/tdm8-pb2/uac2-patches) |
| CPU plan and `isolcpus=1-3` | four A53 cores on both | [`PB2_ETHCAP_APPEND`](../../build-tdm8-uac2-pb2.sh#L142), [`avb.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L160) |
| `S95avb` device tree path | the CPSW node is `bus@f0000/ethernet@8000000` on both | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L31), [upstream AM62 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-main.dtsi#L716) |
| IRQ names in `avb.env` | `8000000.ethernet`, `dwc3`, `mmc` | [`avb.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L177) |
| USB ids and `bcdDevice` | `0x1d6b`, `0x0104`, from `VERSION` | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L256), [Image build](image-build.md#version-to-usb-device-revision) |
| usb0 cap | `TDM8_NCM_BULK_MBPS=50` | [`uac2-milan.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env#L17) |
| Milan daemons and flexptpd | no board-specific code | [milan-linux README](../../milan-linux/README.md) |

`milan-obs` samples PocketBeagle 2 McASP0 and USB.

Its channels need review before use on the SK.

See [milan-obs README](../../milan-obs/README.md).

## Next step

Follow the [bring-up checklist](bring-up-sk-am62b.md).

## References

| Source |
|---|
| TI SPRUJ40F, *AM62x SK EVM User's Guide*: [PDF](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) |
| TI, [SK-AM62B-P1 tool page](https://www.ti.com/tool/SK-AM62B-P1); schematic in design files SPRM860A, [download](https://www.ti.com/lit/zip/sprm860) |
| Linux v7.1 device trees: [`k3-am62x-sk-common.dtsi`](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62x-sk-common.dtsi), [`k3-am625-sk-common.dtsi`](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am625-sk-common.dtsi), [`k3-am62-main.dtsi`](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-main.dtsi#L716), [`k3-am62-pocketbeagle2.dts`](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L379) |
| [TI SK-AM62B TDM8 and UAC2](../audio/tdm8-sk-am62b.md) |
| [Invariants](invariants.md) |
