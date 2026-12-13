#PocketBeagle 2 sources to build from scratch

This is the repository base used to work with the pocketbeagle 2(PB2).

The goal of this repository is to track the list of information and repository that make the PB2 work.

Additionally, it will provide the support for the caps PB ethernet cap.
The first main supported cap for this repository will be the 
[Ethernet Cap](https://github.com/kebag-logic/pocketbeagle2_ethernet_cap)

# Resources

* [TI SDK for Linux](https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components/U-Boot/UG-DFU.html)
Only supports for the Development Kit officially provided by TI
* [TI Migration Kit (security info)](https://software-dl.ti.com/processor-sdk-linux-rt/esd/AM62X/08_06_00_42/exports/docs/linux/Foundational_Components_Migration_Guide.html#device-types)
* [TI Forum mentioning the duf And more](https://forum.beagleboard.org/t/pocketbeagle-2-boot-with-snagboot/41236)
* [TI K3 U-boot Denx' Documentation](https://docs.u-boot.org/en/latest/board/ti/k3.html)


# Useless yet interesting resources

## Baremetal

[Resources from TI to do RTOS/NORTOS](
https://software-dl.ti.com/mcu-plus-sdk/esd/AM62X/11_01_00_16/exports/docs/api_guide_am62x/index.html)

## Machine learning

[Different solution only valid for GPU/specialized hw accel) based SOPC the AM625x](https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components_Machine_Learning.html)
[GStreamer doing some funnly stuffs](https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components/Machine_Learning/tflite.html#example-applications)

## Virtualization


### The Jailhouse hypervisor

The Jailhouse partitions a system and allows a system to run barelmetal
application beside a linux OS more details:
 
* [Jailhouse from TI and the AM62x perspective](https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components/Hypervisor/Jailhouse.html#enabling-hypervisor-on-part-family-device-names-platform)
* [JailHouse Hypervisor](https://github.com/siemens/jailhouse)

# Supported boards

`build.sh` builds the bootloader chain; the argument picks the board and the
output folder it lands in, the `UBOOT_BUILD` of its `boards/<board>.conf`.

```bash
./build.sh MYIR   # MYIR MYD-YM62X / MYC-YM6254  -> out_myir  (the default)
./build.sh SK     # TI SK-AM62B-P1 (AM625 SK)    -> out_sk
./build.sh PB2    # PocketBeagle 2               -> out_bp2
```

If no parameter is passed, `build.sh` selects MYIR.

The top-level `Makefile` names each step of the build: loaders, kernel, root file system, bundle and factory cards. `make help` lists them. Its release targets are the [release recipe](docs/build/reproducible-build.md#build-from-the-tag).

## Guides

Start with the [documentation index](docs/README.md), [Bosphorus bridge guide](docs/bosphorus-bridge.md), and [flashing instructions](docs/FLASH.md). The [configuration map](docs/build/config-map.md) lists the build knobs and the TDM8 shape, the file that sets each and its reader.

Read [VERSION](VERSION) for the current version and [CHANGELOG](CHANGELOG.md) for release changes.

* `README.prereq.md` ;  **build-host prerequisites**: toolchains, `dtc`/`bc`,
  `mtools` for the SD images, RAUC/DFU extras, and the loop-module gotcha
* `README.board-facts.md` ;  the MYIR MYD-YM62X / MYC-YM62X hardware fact sheet
* `README.uboot.md` / `README.sd-card.md` ;  bootloaders and SD layout
* `README.silcons` explains GP, HS-FS and HS-SE bootloader selection for `tiboot3`, `tispl.bin` and `u-boot.img`.

  It explains HS-FS secure boot without encryption or customer keys, and `res/uboot/check-bootloader.sh` verification before writing a card.
* `README.install-kernel.md` - build + deploy a mainline kernel, with a fallback;
  also how this BSP's kernel patch series (`res/tdm8/patches/`) is staged into
  `linux/` by `res/tdm8/apply-tdm8-kernel.sh`, which every kernel build runs
* `README.avb-am62x.md` ;  PipeWire AVB / Milan bring-up over `eth1`
* `README.safe-update.md` ;  A/B, RAUC and the USB-C DFU brick-net
* `README.tdm8-uac2.md` describes TDM8 8×8 on McASP1/J11 to UAC2: pinout, cable, FPGA clock/framing, codec shim, device tree and alsaloop bridge.

  It covers rootfs, spare-SD, A/B-SD and RAUC-bundle builds.
* `README.tdm8-sk-am62b.md` covers TDM8/UAC2 on TI SK-AM62B-P1, connector tables and builds.

  It distinguishes McASP1 8×8 from capture-only McASP0 on J3, requiring separate device trees.
* `README.tdm8-pb2.md` covers TDM8/UAC2 on PocketBeagle 2 (AM6254, quad A53). Complete McASP0 exposure on P1/P2 enables four-wire 8×8 duplex without soldering.

  It includes header/ball/pad tables, paired header-pin hazards and build steps.
* `README.pb2-ethcap.md` describes Ethernet Cap rev B: DP83867IR on CPSW3G port 2/RGMII2 as eth0, CPTS, and TSN qdiscs.

  It includes pin mapping, device tree and ethcap image builds.
* `README.pb2-tsn.md` covers the USB-to-Milan foundation: PREEMPT_RT, isolated CPUs, CPTS gPTP, VLAN and CPSW class A/B shaping.

  It documents S95avb, the UAC2 profile and `validation/pb2-tsn/`.
* `README.tdm8-validation.md` ;  bench log of the FPGA ↔ McASP1 link: what is
  proven, what is not, and the reproducible procedure

# License

Copyright 2025-2026 Alexandre Malki <alexandremalki89@gmail.com>

Unless a file says otherwise, this repository is licensed under the
[Apache License 2.0](LICENSE); see also [NOTICE](NOTICE). A file's own
`SPDX-License-Identifier` header takes precedence:

| Files | License |
|---|---|
| build and helper scripts already carrying an `MIT` header (`build-*.sh`, `res/uboot/*.sh`, `res/tdm8*/apply-*.sh`, `tdm8-uac2.sh`, `S05growrootfs`, ...) | MIT, as they were published before this repository had a license |
| device trees (`res/tdm8-pb2/*.dts`, `res/tdm8-sk/*.dts`) | `GPL-2.0-only OR MIT`, the kernel's device-tree convention |
| Linux kernel code: `res/tdm8/kl-tdm8-dummy.c`, `res/tdm8/patches/*.patch` | GPL-2.0-only |

Third-party material in this repository is **not** covered by the Apache
license and keeps its own terms:

* `res/ethernetgadget.pdf` ;  *USB Ethernet Gadget: A Beginner's Guide*,
  copyright 2021-2024 its author, CC BY-NC-SA 4.0
* `res/bootprocess.png`, `sram_layout_R5.png` ;  screenshots of the U-Boot K3
  and TI Processor SDK documentation, copyright their owners
* `res/k3-am625x-myd-6254.dts` ;  decompiled from MYIR's MYD-YM62X vendor
  device tree

The `linux` submodule, and the U-Boot, TF-A, OP-TEE, TI firmware and Buildroot trees that `fetch.sh` clones, keep their own licenses.

So does everything a release image is built from; each release's notes list those sources.
