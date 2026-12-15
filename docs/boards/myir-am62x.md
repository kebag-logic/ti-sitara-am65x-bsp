# MYIR MYD-AM62x

The MYD-YM62X with the MYC-YM6254 module has a separate [TDM8 path](../audio/tdm8-uac2.md).

| Part | What exists |
|---|---|
| Loaders | [GP configuration](../../boards/myir.conf) requiring the [MYIR U-Boot port](../build/uboot.md) |
| Linux | [Kernel and DT builder](../../build-tdm8-uac2.sh) using the vendor device tree |
| User space | [MYIR Buildroot configuration](../../br2-external/configs/myir_am62x_avb_defconfig) with common and MYIR overlays |

Porting the PB2 and SK bridge image, board selection and release workflow is still pending. Do not apply their card layout or jack settings here.
