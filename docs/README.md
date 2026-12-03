# Documentation

Commands assume the repository root unless a guide explicitly changes directory. Source paths in code spans remain relative to that root.

Historical guides retain prior measurements, limitations, and procedures. They do not establish the current state of any connected device.

## Current release

- [Bosphorus bridge](bosphorus-bridge.md)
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

- The historical guides disagree about deployed kernels, console ports, and firmware-update readiness. Verify configuration and recovery paths before applying their commands.
- The AVB guide describes unsigned GP artifacts; the silicon guide records signed artifacts in practice. Follow the artifact checks in the silicon guide.
- The Buildroot overview describes two boards; the repository also contains PocketBeagle 2 configuration. Its board guide supplies that build sequence.
- `fetch.sh` contains a malformed `LINUX_REPO` assignment (a space after `=`) and empty `K3_IMG_GEN_PATH`, `LINUX_PATH`, and `SNAGBOOT_PATH` clone destinations. Inspect its source setup before running it; board guides also provide individual clone commands.
- Version and release claims are retained as historical records. This documentation change does not rebuild images or revalidate hardware results.
- Connection identifiers use `TARGET`, `JUMP_HOST`, `CONSOLE_HOST`, `ADDRESS`, and similar placeholders. Configure them locally before using any example.
- Distinct endpoints in one example get distinct labels, such as `CAP_ADDRESS`, `ETH1_ADDRESS`, and `USB0_ADDRESS`.
- Tunables tables give each board's shipped value from its tracked `tdm8.env`; address rows name that file instead of repeating the address.

The SRAM illustration shows the AM64 SDK 08.00 R5 SPL SRAM layout, with an SDK 08.01 note on the TF-A relocation.

It is historical reference material, not an AM62x memory-layout specification.
