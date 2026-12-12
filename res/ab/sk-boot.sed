# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
#
# The TI SK-AM62B-P1's bootchooser is the PocketBeagle 2's: sed -f this file
# over res/ab/pb2-boot.cmd.in. Each rule below is one way the SK differs; every
# other line, the slot choice, the retry read of the environment, saveenv, the
# watchdog and booti, stays byte for byte the same. build-tdm8-uac2-sk.sh
# bootdir then fills @APPEND@ and @BOOTVER@ and wraps it with pb2-mkscr.sh, as
# build-tdm8-uac2-pb2.sh does; res/ab/test-sk-boot-cmd.sh checks that only
# these lines differ.
#
# The SK is the same SoC on the same medium: the microSD is mmc 1 in U-Boot
# and mmcblk1 in Linux (aliases mmc1 = &sdhci1), the environment sits at
# 0x80000/0xC0000 on it (res/uboot/pb2-ab-env.sh sk), and RTI0 is
# watchdog@e000000. Those lines need no rule.

# The header names the board; the PocketBeagle 2's comments, its LEDs and its
# Ethernet Cap among them, are not the SK's: dropped (pb2-boot.cmd.in explains
# every step).
1i\
# RAUC A/B bootchooser for the TI SK-AM62B-P1 (issue #27): res/ab/pb2-boot.cmd.in,\
# the PocketBeagle 2's, through res/ab/sk-boot.sed. Its comments explain each step.
/^[[:space:]]*#/d

# The SK's U-Boot has no LED driver (am62x_evm_a53_defconfig) and the board no
# user LEDs to signal on: its console, main_uart0 on the XDS110 USB port, shows
# the whole boot.
/^led led-[1-4] on$/d

# The device tree: the USB-to-Milan bridge's (DP83867 on RGMII2), as the "usb"
# label of build-tdm8-uac2-sk.sh, unless the environment's sk_dtb names another
# of the slot's /boot/*.dtb.
s/\${pb2_dtb}/${sk_dtb}/g
s/setenv pb2_dtb k3-am62-pocketbeagle2-ethcap\.dtb$/setenv sk_dtb k3-am625-sk-usb.dtb/

# The bootloader build on the kernel command line, under the SK's name.
s/ pb2\.boot=@BOOTVER@"$/ sk.boot=@BOOTVER@"/
