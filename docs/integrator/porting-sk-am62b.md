# Porting the bridge to TI SK-AM62B-P1

> **Partly validated on SK-AM62B-P1 hardware.** On 12-12 the owner booted the bridge tree on the board: the RGMII2 PHY, SW5, the `kl:identify` LED and the USB gadget work.
>
> SW5 was then read as an identify key. It is now the power button only.
>
> The one-stack A/B card below (the PocketBeagle 2's software, [boot flow](#boot-flow)) is built and checked offline only. It has not run on the board yet.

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
| PTP clock | CPTS of CPSW3G | the same CPTS, same SoC | [defconfig comment](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L79); [upstream AM62 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-main.dtsi#L716) |
| Bridge audio path | UAC2 USB gadget | UAC2 USB gadget, unchanged | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L257) |
| On-board audio | none | TLV320AIC3106 codec on McASP1, its 3.5 mm jack the bridge's jack output and its microphone the jack input | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.5; [The jack output](#the-jack-output) |
| USB-C for the gadget | `usb0`, `dr_mode = "peripheral"` | J13 on USB0, dual role through a TPS65988 | [upstream PB2 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L379); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.10.2, [upstream SK tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62x-sk-common.dtsi#L360) |
| Power | not documented here | USB Type-C input, 5 V to 15 V | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.1.3 |
| Reset | not documented here | RESETSTATz resets main-domain peripherals | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.2 |
| Boot media | microSD | microSD, 32 GB eMMC, OSPI; DIP switches select | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf); [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.11.3, 2.1.6.16.2 |
| Console | `ttyS3` on header pins | `ttyS2` on the XDS110 USB port | [PB2 defconfig](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L29); [SK post-build](../../br2-external/board/ti-sk-am62b/post-build.sh) (the SK's `inittab`) |
| Ethernet pin mux | RGMII2 on header pins | on-board RGMII pins in the upstream tree | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts); [upstream SK tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62x-sk-common.dtsi#L219) |

The upstream SK tree also serves SK-AM62B-P1 in this BSP.

See the [SK build script](../../build-tdm8-uac2-sk.sh#L6).

## What must change

| BSP piece | Today | On SK-AM62B-P1 | Source |
|---|---|---|---|
| Defconfig | [`bb_pocketbeagle2_avb_defconfig`](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | done: the same defconfig, the same image; the SK's own defconfig is gone | [One software stack](#one-software-stack) |
| Overlay | [`bb-pocketbeagle2` overlay](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay) | done: the PB2 image carries the SK's files under `/usr/share/board/sk-am62b/`, made by the SK [post-build](../../br2-external/board/ti-sk-am62b/post-build.sh); [`board-detect.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/board-detect.sh) binds them over `/etc` on an SK | [Board detection](#board-detection) |
| Device tree | [`k3-am62-pocketbeagle2-ethcap.dts`](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts) | a new tree on `k3-am625-sk.dts`, see below | this page |
| CPSW admission patch | [`0037`](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch) | apply unchanged; it needs exactly one enabled CPSW port | [port check in `0037`](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L426) |
| PHY boot training | [`0038`](../../res/tdm8-pb2/ethcap-patches/0038-dp83867-start-boot-training-at-probe.patch) | apply unchanged; same DP83867 | [patch](../../res/tdm8-pb2/ethcap-patches/0038-dp83867-start-boot-training-at-probe.patch) |
| Device tree check | [`check-ethcap-dtb.sh`](../../res/tdm8-pb2/check-ethcap-dtb.sh) | done: `check-ethcap-dtb.sh <dtb> 1`, the PHY at MDIO address 1; [`build-tdm8-uac2-sk.sh`](../../build-tdm8-uac2-sk.sh) runs it | [script](../../res/tdm8-pb2/check-ethcap-dtb.sh) |
| Register checker | `check-q8-regs.awk` expects port 2 | unchanged: the SK bridge is on port 2 too | [Traffic priority](../traffic-priority.md#verification) |
| `/etc/network/interfaces` | eth0 is the AVB port | done: the SK overlay no longer has its own; the PB2 file applies, eth0 | [PB2 interfaces](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/network/interfaces) |
| RAUC | `compatible=pocketbeagle2-am62x`, slots `mmcblk1p2`, `mmcblk1p3` | done: the same compatible, slots and bundle; the SK microSD is `mmcblk1` too | [RAUC compatible](#rauc-compatible) |
| Bootchooser | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in) | done: the same script through [`sk-boot.sed`](../../res/ab/sk-boot.sed): no LED lines, `sk_dtb`, `sk.boot=` | [Boot flow](#boot-flow) |
| Bootloader files | PB2 `tiboot3.bin` | done: the same U-Boot, TF-A, OP-TEE and TI firmware commits ([`loaders.pin`](../../res/uboot/loaders.pin)), built for the SK's board configuration, HS-FS | [Silicon variants](../boards/silicon.md) |
| Console | `ttyS3` | `ttyS2`: the SK's `inittab`, picked at boot | [Board detection](#board-detection) |
| Entity model | [`config/`](../../milan-linux/config), model ID `0x024B4C4250420204` | done: [`config/sk-am62b/`](../../milan-linux/config/sk-am62b), model ID `0x024B4C534B000104`, the PB2 model plus the jack's three clusters (two out, one in); `BR2_PACKAGE_MILAN_BRIDGE_PROFILE` in the SK defconfig | [The jack output](#the-jack-output) |

### The new device tree

| Change | Why | Source |
|---|---|---|
| Copy the strict CPSW properties | strict DMA order and fixed host priority | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L215) |
| Disable `cpsw_port1` and PHY 0, keep `cpsw_port2` with PHY 1, give it the eFuse MAC | the gate needs one port; the same port as the cap, so the port 2 tooling applies unchanged | [`0037`](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L426), [ethcap comment](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L230) |
| Add `eee-broken-100tx`, `eee-broken-1000t`, `kebag-logic,boot-training` and the DP83867 ID to PHY 1 | EEE off, copper training at probe (patch `0038`) | [ethcap tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L282), [Link policy](../link-policy.md) |
| Add `ti,int-pwdn-output` to PHY 1 | its INT/PWDN_N pin shares EXTINTn with the PMIC's nINT; as a power-down input, a held line kept the PHY down (BMCR `0x1940`); patches `0041` and `0042` make it an interrupt output | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), [`0042`](../../res/tdm8-pb2/ethcap-patches/0042-dp83867-int-pwdn-output.patch) |
| Set `dr_mode = "peripheral"` on `usb0` | the gadget needs the device role | [upstream PB2 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts#L379) |
| Add the TPS6521904 PMIC (0x30, `main_i2c0`, nINT on EXTINTn) with `ti,power-button` | SW5 is its push button, the power button only: `tps65219-pwrbutton` consumes its interrupts. The SK has no identify key; mainline's SK tree has no PMIC | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), [Identify](../../milan-linux/IDENTIFY.md) |
| `/leds/led-3` `kl:identify` on LD11, TCA6424 line 23 | the identify LED; LD1 keeps the heartbeat | SPRUJ40F Table 2-26 |
| Disable the TPS6598x USB-PD controller (`typec_pd0`, `main_i2c0` 0x3f) | its driver only drives `usb0`'s role switch, which a peripheral-only `usb0` never registers: it deferred forever on the board | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) |

| Route only the headphones and the headset's microphone (MIC3R, behind Mic Bias) | the jack output and input; the line input stays unpowered | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), "The headphone jack" |

The `usb0` override works on the board: the host configured the gadget (12-12). The PD controller negotiates power on its own, before the SoC runs.

Check the role with `cat /sys/class/udc/*/state` after attach.

## One software stack

The SK runs the PocketBeagle 2's software. Only device-tree-like data is the SK's own.

| Component | PocketBeagle 2 | SK-AM62B-P1 | Why it differs |
|---|---|---|---|
| Kernel | `Image.gz`, modules, `7.1.0-tdm8-pb2-rt` | the same files | same |
| Device tree | `k3-am62-pocketbeagle2-ethcap.dtb` | `k3-am625-sk-usb.dtb`, in the same slot | different peripherals |
| Root file system | `bb_pocketbeagle2_avb_defconfig` | the same image | same |
| Board files | none | `/usr/share/board/sk-am62b/`, bound at boot | identify key, jack, getty, entity model |
| RAUC bundle | `bosphorus-<version>.raucb` | the same bundle | same |
| U-Boot, TF-A, OP-TEE, TI firmware | [`loaders.pin`](../../res/uboot/loaders.pin) commits | the same commits | same |
| Loader build | `am6232_pocketbeagle2_*_defconfig` | `am62x_evm_*_defconfig`, HS-FS | board configuration, DDR |
| Boot script | `pb2-boot.cmd.in` | the same, through `sk-boot.sed` | LEDs, device tree name |

The SK needs no kernel option the PocketBeagle 2's configuration lacks. Its codec, I/O expander, PMIC button and USB drivers are already there, so the kernel is unchanged.

[`build-tdm8-uac2-sk.sh`](../../build-tdm8-uac2-sk.sh) `card` makes the SK's factory card and the shared bundle in one go.

### Board detection

[`board-detect.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/board-detect.sh) runs first in `rcS`. It reads `/proc/device-tree/compatible`.

On `ti,am625-sk` it bind-mounts each file under `/usr/share/board/sk-am62b/` over the same path. The root file system stays read-only.

Anything else is a PocketBeagle 2: nothing is mounted, so its `/etc` is exactly the image's. The board name goes to `/run/board`.

| SK file | What it changes |
|---|---|
| `etc/avb/avb.env` | no `AVB_IDENTIFY_BUTTON` (`milan-bridge.sh` gives the SK `-B none`: Identify on LD11 alone), the jack's PCM and mixer step |
| `etc/avb/uac2-milan.env` | `TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2` |
| `etc/tdm8/tdm8.env` | the SK's TDM8 settings |
| `etc/inittab` | the getty on `ttyS2`; `init` reloads it |
| `etc/milan/entity.conf`, `usr/sbin/milan-*` | the `config/sk-am62b` entity model |

The SK [post-build](../../br2-external/board/ti-sk-am62b/post-build.sh) makes these files at image build time. A file identical to the PocketBeagle 2's is dropped.

### RAUC compatible

Both boards keep `compatible=pocketbeagle2-am62x`, so one bundle installs on both. A PocketBeagle 2 running 4.0.1 accepts it, because RAUC compares only that string.

A separate SK compatible would need a second bundle for the same files. The bundle cannot reach the wrong board's loaders: it never rewrites the boot partition.

## Boot flow

The SK boots exactly as the PocketBeagle 2 does: [boot path and A/B slots](image-build.md#boot-path-and-ab-slots).

| Step | PocketBeagle 2 | SK-AM62B-P1 |
|---|---|---|
| Loaders | pinned [`pb2-loaders.sha256`](../../res/sdcard/pb2-loaders.sha256) | pinned [`sk-loaders.sha256`](../../res/sdcard/sk-loaders.sha256), `./build.sh SK` |
| U-Boot environment | redundant, mmc 1 at 0x80000 and 0xC0000 | the same ([`pb2-ab-env.sh`](../../res/uboot/pb2-ab-env.sh) `sk`) |
| Factory environment | [`factory-env.txt`](../../res/sdcard/factory-env.txt) | [`sk-factory-env.txt`](../../res/sdcard/sk-factory-env.txt) |
| Autoboot | `bootdelay=0`: no wait | the same. Cards made before 4.0.4 have `bootdelay=2`; `S99bootgood` sets it to 0 once a slot is marked good (`UBOOT_ENV_MIGRATE`, SK board data). Only an exact 2 is changed: any other value stays, but a 2 set by hand cannot be told from the factory's and becomes 0 too (set 3 to keep a wait). A failed read, or an empty one (not stored), is logged and nothing is written; a write counts as done only when it reads back 0, else it is logged as unconfirmed; both are tried again at the next good boot |
| Into the U-Boot prompt | a SPACE waiting on the console at reset (`AUTOBOOT_KEYED`) | any key waiting on the XDS110 console at reset: hold one, or send it repeatedly, while the board resets |
| `bootmeths` | `script extlinux efi pxe` | the same |
| `boot.scr` | FIT, [`pb2-mkscr.sh`](../../res/ab/pb2-mkscr.sh) | the same wrapper |
| Bootchooser | `BOOT_ORDER="A B"`, three attempts each | the same |
| Device tree | `/boot/${pb2_dtb}` | `/boot/${sk_dtb}`, default `k3-am625-sk-usb.dtb` |
| Watchdog | RTI0, 60 s, from the script | the same |
| Deadline | `S04watchdog`, evidence in `log/failed-boot` on the persistent partition | the same |
| Card layout | [`layout.json`](../../res/sdcard/layout.json) | the same |
| Console | `ttyS3` | `ttyS2` |

The SK's U-Boot gets `kernel_comp_addr_r` and `kernel_comp_size` from [`fix-pb2-kernel-comp.sh`](../../res/uboot/fix-pb2-kernel-comp.sh), as the PocketBeagle 2's does.

Every path through the script ends in `booti` or `reset`. A power-up runs one `bootflow scan`.

The crash of a second `bootflow scan` that the owner saw came from mainline v2026.04. The one-stack card runs the PocketBeagle 2's U-Boot instead.

To boot another of the slot's trees: `fw_setenv sk_dtb k3-am625-sk-tdm8.dtb`.

With `bootdelay=0` U-Boot boots at once, but first reads its console once. A key waiting there stops it at the prompt: the recovery path.

The console's receive FIFO is reset when U-Boot probes it, so a single key typed before reset is lost: hold one, or send it repeatedly, from reset.

Without the prompt, `fw_setenv bootdelay 3` from Linux gives a 3 s countdown that stays. A 2 lasts one boot: the next good boot sets it back to 0.

Or keep a recovery card whose environment has a nonzero `bootdelay`: a new rc3 card boots at 0 too.

The bootchooser and the watchdog start after that, in `boot.scr`, so they are the same either way.

Tests:

- [`test-autoboot-sandbox.sh`](../../res/uboot/test-autoboot-sandbox.sh) runs both boards' autoboot on U-Boot's sandbox, built from the pinned tree with each factory environment: no wait without a key, the prompt with one.
- [`test-factory-env.py`](../../res/sdcard/test-factory-env.py) checks the environments the card builder writes.

## The jack output

The SK adds one thing the PocketBeagle 2 cannot have: its 3.5 mm jack, the headphones a Milan output and the microphone a Milan input.

Only the SK image has it.

The PocketBeagle 2's model and AEM are unchanged by the jack. Both models carry the stream-port loopback's two clusters on every stream port ([the AVB stream-port loopback](../avb-loopback.md)).

| Piece | What it does | Source |
|---|---|---|
| Device tree | Reuses mainline's codec, MCLK, McASP1 and `simple-audio-card` "AM62x-SKEVM" (Linux 7.1 `k3-am62x-sk-common.dtsi` lines 93-126, 243-250, 385-395, 503-517); routes the headphones and the headset's microphone, no line in | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) |
| Entity model | STREAM_PORT_INPUT 3 has 12 AUDIO_CLUSTERs: "AVB In 25" to "AVB In 32", then "Jack Out L" and "Jack Out R" (descriptors 38 and 39), then "Loopback In 01" and "Loopback In 02" (descriptors 40 and 41); the outputs' clusters follow at 42 to 82 | [`endstation_sk_am62b_bridge.yaml`](../../milan-linux/config/sk-am62b/endstation_sk_am62b_bridge.yaml) |
| Entity model, input | STREAM_PORT_OUTPUT 3 has 11 AUDIO_CLUSTERs: "AVB Out 25" to "AVB Out 32", then "Jack In" (descriptor 80), then "Loopback Out 01" and "Loopback Out 02" (descriptors 81 and 82) | [`endstation_sk_am62b_bridge.yaml`](../../milan-linux/config/sk-am62b/endstation_sk_am62b_bridge.yaml) |
| Media plane | `milan-mediad -j PCM`: a second playout on the board's media clock, into the codec through a software rate converter the playout's servo steers; the codec's capture through another converter, a talker tap for "Jack In" ([`jack_in.h`](../../milan-linux/src/jack_in.h)); every PCM through the ALSA glue ([`alsa_port.h`](../../milan-linux/src/alsa_port.h)) | [`asrc.h`](../../milan-linux/src/asrc.h), [`milan_mediad.c`](../../milan-linux/src/milan_mediad.c) |
| Start | `AVB_JACK_PCM`, `AVB_JACK_SETUP` in `avb.env` (SK post-build); `milan-bridge.sh` sets the mixer if the card is there, then passes `-j`; at boot the card registers later and `82-sk-jack-mixer.rules` sets it. The streams do not wait for it: `milan-mediad` attaches the jack when its PCMs open | [SK post-build](../../br2-external/board/ti-sk-am62b/post-build.sh), [`sk-jack-mixer.sh`](../../br2-external/board/ti-sk-am62b/rootfs-overlay/usr/sbin/sk-jack-mixer.sh) |
| USB names | `TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2`, `TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS=1`: the gadget skips the jack's three names in the cluster-names file | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) |

How to connect it from a controller, its latency and its clocking: [bring-up checklist, the jack output](bring-up-sk-am62b.md#the-jack-output) and [the jack input](bring-up-sk-am62b.md#the-jack-input).

## What stays

| BSP piece | Why it stays | Source |
|---|---|---|
| CPSW patches `0001` to `0039` | same SoC, same driver | [ethcap patches](../../res/tdm8-pb2/ethcap-patches) |
| NCM and UAC2 patches | same USB controller | [NCM](../../res/tdm8-pb2/ncm-patches), [UAC2](../../res/tdm8-pb2/uac2-patches) |
| CPU plan and `isolcpus=1-3` | four A53 cores on both | [`PB2_ETHCAP_APPEND`](../../build-tdm8-uac2-pb2.sh#L144), [`avb.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L160) |
| `S95avb` device tree path | the CPSW node is `bus@f0000/ethernet@8000000` on both | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L33), [upstream AM62 tree](https://github.com/torvalds/linux/blob/v7.1/arch/arm64/boot/dts/ti/k3-am62-main.dtsi#L716) |
| IRQ names in `avb.env` | `8000000.ethernet`, `dwc3`, `mmc` | [`avb.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L177) |
| USB ids and `bcdDevice` | `0x1d6b`, `0x0104`, from `VERSION` | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L257), [Image build](image-build.md#version-to-usb-device-revision) |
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
