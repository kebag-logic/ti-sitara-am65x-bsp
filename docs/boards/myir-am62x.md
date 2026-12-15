# MYIR MYD-AM62x

The MYD-YM62X with the MYC-YM6254 module has a separate [TDM8 path](../audio/tdm8-uac2.md).

| Part | What exists |
|---|---|
| Loaders | [GP configuration](../../boards/myir.conf) requiring the [MYIR U-Boot port](../build/uboot.md) |
| Linux | [Kernel and DT builder](../../build-tdm8-uac2.sh) using the vendor device tree |
| User space | [MYIR Buildroot configuration](../../br2-external/configs/myir_am62x_avb_defconfig) with common and MYIR overlays |

Porting the PB2 and SK bridge image, board selection and release workflow is still pending. Do not apply their card layout or jack settings here.

## Find the console and boot medium

These settings come from the MYD-YM62X with the MYC-YM6254-8E2D module. Check the carrier revision, switch legend and schematic before changing anything.

Use J12 USB-C debug (CH342) or J26 RX, TX and ground at 3.3 V. Select 115200 baud, 8N1, no flow control.

The [vendor tree](../../res/k3-am625x-myd-6254.dts) aliases the UART at `0x02800000` as `serial2`. The [stage script](../../build-tdm8-uac2.sh) falls back to `console=ttyS2,115200n8`.

The separate [uEnv example](../../res/uEnv.txt) uses `console=ttyS7,115200n8`. Run `cat /proc/cmdline` on a working boot. Confirm the console and root device against the selected DT before editing extlinux.

Record the original switches. With power off, read B3 through B9 in order, ON = 1.

| Boot medium | B3 through B6 | B7 through B9 |
|---|---|---|
| SD | `0 0 0 1` | `0 0 1` |
| eMMC | `1 0 0 1` | `0 0 0` |
| OSPI | `0 1 1 1` | `0 0 1` |

## Find the AVB port

The vendor tree assigns Ethernet port 1 to MDIO address 5 and port 2 to address 1. Read the PHY `reg` values, since the first node is named `ethernet-phy@0`.

Both resets use the PCA9555 at I²C address `0x20`, lines 5 and 6 respectively. If both PHYs are missing, check expander probing and `CONFIG_GPIO_PCA953X`.

Confirm the interface names by checking `ethtool eth0` and `ethtool eth1` with one cable at a time on an isolated bench. Keep management on `eth0`. Never apply AVB shaping or VLAN setup there.

The [MYIR startup script](../../br2-external/board/myir-am62x/rootfs-overlay/etc/init.d/S95avb) defaults to `eth1`. It skips AVB when `/opt/pipewire-helper` is missing.

With the helpers installed, `/etc/init.d/S95avb start` can change VLAN and shaping before starting `bringup-avb-am62x.sh` for gPTP, all-multicast reception and PipeWire.

Check `ip -s link show eth1` for `ALLMULTI` and advancing RX packets during playback. On the recorded CPSW setup the multicast count stayed zero even with traffic.
