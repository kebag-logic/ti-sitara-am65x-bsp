# Documentation

Commands run from the repository root by default. Code span paths are relative to it.

Historical guides keep prior measurements, limits and procedures. They do not show any connected device's current state.

## Start here

| You are | You want | Read |
|---|---|---|
| Integrator | build, invariants, porting to SK-AM62B-P1 | [Integrator guide](integrator/README.md) |
| Manager | the release page and the live numbers | [Manager guide](manager/README.md) |
| Developer | tracing, classic issues, offline tests | [Developer guide](developer/README.md) |
| Anyone | what went wrong and how it was fixed | [Findings](findings/README.md) |
| Anyone | the projects this BSP builds on | [Related projects](related-projects.md) |

Each guide links back to the pages below. Diagram sources sit in [diagrams](diagrams/render.sh).

## Current release

- [Bosphorus bridge](bosphorus-bridge.md)
- [USB audio names](usb-names.md)
- [Flashing the SD image](FLASH.md)
- [Owner provisioning](owner-provisioning.md)
- [Windows hosts](windows-hosts.md)
- [Versioning](versioning.md)
- [Release notes template](release-notes-template.md)

## Boards

- [MYIR AM62x hardware facts](boards/myir-am62x.md)
- [Silicon security variants and bootloader selection](boards/silicon.md)

## Build and recovery

- [Host prerequisites and source trees](build/prerequisites.md)
- [Buildroot external tree](build/buildroot.md)
- [Kernel installation](build/install-kernel.md)
- [U-Boot build and recovery](build/uboot.md)
- [Boot flow diagram](build/boot-flow.md)
- [SD card layout](build/sd-card.md)
- [Manual kernel loading](build/load-kernel.md)
- [Configfs mounting](build/configfs.md)
- [A/B updates and recovery design](build/safe-update.md)
- [Rebuilding a release from its tag](build/reproducible-build.md)
- [Configuration map: the build knobs and the TDM8 shape, their files and readers](build/config-map.md)

## Audio and networking

- [PocketBeagle 2 TDM8 and UAC2](audio/tdm8-pb2.md)
- [TI SK-AM62B TDM8 and UAC2](audio/tdm8-sk-am62b.md)
- [MYIR TDM8 and UAC2](audio/tdm8-uac2.md)
- [PocketBeagle 2 Ethernet Cap](network/pb2-ethcap.md)
- [AM62x AVB bring-up](network/avb-am62x.md)

## Testing

- [Historical TDM8 validation log](testing/tdm8-validation.md)
- [Historical manual deployment and recovery steps](testing/manual-steps.md)
- [Documentation checks](testing/documentation.md)

## Reference

- [Original overview, resources, and licensing](reference/overview.md)
- [USB Ethernet gadget guide and adaptation notes](reference/ethernetgadget.md)
- [Boot process illustration](assets/bootprocess.png)
- [AM64 R5 SRAM layout illustration](assets/sram_layout_R5.png)

## Placeholders

Uppercase names in commands stand for values of your own setup; replace them before running a command.

| Placeholder | Stands for |
|---|---|
| `TARGET` | an ssh host alias that reaches the board |
| `JUMP_HOST` | an ssh jump host on the board's network |
| `ADDRESS` | the board's IPv4 address on the network you reach it through |
| `CONSOLE_HOST` | the machine the board's serial console USB cable is plugged into |
| `CAP_ADDRESS` | the PocketBeagle 2 Ethernet Cap's eth0 address |
| `ETH1_ADDRESS` | the MYIR board's eth1 address |
| `USB0_ADDRESS` | the board's address on the USB gadget network link usb0 |
| `BOARD` | the ssh alias the build-tdm8-uac2*.sh scripts read for live-board phases (default `pb2`, `sk` or, for the MYIR board, `board`) |
| `USER1@HOST1` and `USER2@HOST2` | the public keys allowed to log in as root |
| `NEWDIR` | a directory that does not exist yet, for test receipts |
| `X.Y.Z` | the release version from the VERSION file |
| `YOUR_KEY` | your RAUC signing key, a PEM file |
| `LOADERS` | a directory holding the release's three pinned loaders, `tiboot3.bin`, `tispl.bin` and `u-boot.img` |
| `PERSISTENT_DIR` | a directory on the board that survives a reboot, such as one under `/data` |

## Known gaps

| Area | Gap | What to do |
|---|---|---|
| Historical guides | they disagree on kernels, console ports and firmware-update readiness | verify configuration and recovery paths first |
| AVB guide | it describes unsigned GP artifacts; the silicon guide records signed ones | follow the silicon guide's artifact checks |
| Version claims | kept as historical records; no image rebuilt, no hardware revalidated | treat them as history |
| Tunables tables | values come from each board's tracked `tdm8.env`; address rows name that file | read the file for addresses |

| Illustration | Shows | Status |
|---|---|---|
| [SRAM layout](assets/sram_layout_R5.png) | AM64 SDK 08.00 R5 SPL SRAM, with an SDK 08.01 TF-A relocation note | historical; not an AM62x memory map |
