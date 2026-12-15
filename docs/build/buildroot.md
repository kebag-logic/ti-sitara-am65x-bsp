# Buildroot external tree

[buildroot.pin](../../buildroot.pin) identifies the source revision. Use the [release recipe](reproducible-build.md#build-from-the-tag) for checkout and host requirements.

Run `make kernel` before `make rootfs`. The latter installs the staged modules, builds the target archive and prepares the packaging tools.

| Configuration | Included files |
|---|---|
| [Shared image](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | Common, PB2 and SK overlays, Milan profiles and flexPTP |
| [MYIR](../../br2-external/configs/myir_am62x_avb_defconfig) | Common and MYIR overlays. Separate from the release image. |

[Build settings](config-map.md) describe the source, output and host directories. [Image build](../integrator/image-build.md) follows the files onto the card.
