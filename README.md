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

| You are | Start with |
|---|---|
| Integrator: you build, configure, port or update the image | [Integrator guide](docs/integrator/README.md) |
| Manager: you read release pages and the board's numbers | [Manager guide](docs/manager/README.md) |
| Developer: you trace, diagnose and test the bridge | [Developer guide](docs/developer/README.md) |

Every guide lives under `docs/`. The `README.*` files at the top level only point there; scripts and device trees still name them.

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
