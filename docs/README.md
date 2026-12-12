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

## Known gaps

| Area | Gap | What to do |
|---|---|---|
| Historical guides | they disagree on kernels, console ports and firmware-update readiness | verify configuration and recovery paths first |
| AVB guide | it describes unsigned GP artifacts; the silicon guide records signed ones | follow the silicon guide's artifact checks |
| Buildroot overview | it describes two boards; PocketBeagle 2 configuration also exists | use the PocketBeagle 2 board guide's build sequence |
| `fetch.sh` | malformed `LINUX_REPO` (a space after `=`); empty `K3_IMG_GEN_PATH`, `LINUX_PATH`, `SNAGBOOT_PATH` | inspect it first, or use the board guides' clone commands |
| Version claims | kept as historical records; no image rebuilt, no hardware revalidated | treat them as history |
| Connection names | `TARGET`, `JUMP_HOST`, `CONSOLE_HOST`, `ADDRESS` and similar placeholders | set them locally |
| Endpoint labels | distinct endpoints get distinct labels: `CAP_ADDRESS`, `ETH1_ADDRESS`, `USB0_ADDRESS` | keep them apart |
| Tunables tables | values come from each board's tracked `tdm8.env`; address rows name that file | read the file for addresses |

| Illustration | Shows | Status |
|---|---|---|
| [SRAM layout](assets/sram_layout_R5.png) | AM64 SDK 08.00 R5 SPL SRAM, with an SDK 08.01 TF-A relocation note | historical; not an AM62x memory map |
