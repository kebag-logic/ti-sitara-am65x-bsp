# Slot updates

PB2 and SK keep the kernel, device trees and modules in each root slot. The [factory layout](../FLASH.md) reserves separate space for the boot environment.

The [boot script](../../res/ab/pb2-boot.cmd.in) chooses a slot with attempts remaining. [Boot health](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) commits a successful trial.

Keep a working fallback and check the [slot verdict](../developer/tools.md) before updating. See the [boot sequence](../integrator/image-build.md) and [release bundle recipe](reproducible-build.md).

The [redundant environment](../../res/uboot/pb2-ab-env.sh) is a loader prerequisite. The earlier MYIR prototype does not establish support for this release workflow on [MYIR](../boards/myir-am62x.md).
