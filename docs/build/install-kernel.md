# Kernel and device trees

Use a fresh checkout for each kernel configuration. Use the [container](container.md) for the shared kernel. Check [host prerequisites](uboot.md#host-prerequisites-for-loaders-and-myir) for loaders or MYIR.

| Board | Host command | Result |
|---|---|---|
| PB2 and SK | `make kernel` | Shared `linux/arch/arm64/boot/Image.gz`, staged modules and both sets of DTBs |
| MYIR | `make kernel-myir BASE_DTB=vendor.dtb` | Separate configuration and modules. Supply the board's original DTB as `vendor.dtb`. |

For MYIR leave `BOARD` unset for an offline build. A reachable SSH alias can replace its base configuration. See the [configuration map](config-map.md).

The MYIR `stage` phase reuses the first extlinux append line or falls back to the [script defaults](../../build-tdm8-uac2.sh). Check the [MYIR console and boot switches](../boards/myir-am62x.md#find-the-console-and-boot-medium) and the root partition before booting.

For PB2 and SK follow the [release recipe](reproducible-build.md) to package a matching kernel, modules and root file system.
