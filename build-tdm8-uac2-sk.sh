#!/bin/bash

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# The TI SK-AM62B-P1 (AM625 Starter Kit) runs the PocketBeagle 2's software:
# the same kernel, root file system, RAUC bundle, bootloader sources and boot
# flow. Only what is board data by nature is the SK's own: its device trees,
# its U-Boot board configuration (so its own loader build), and the files
# /usr/sbin/board-detect.sh picks for it at run time from the device tree's
# compatible (br2-external/board/ti-sk-am62b/post-build.sh). See
# docs/integrator/porting-sk-am62b.md.
#
# So build-tdm8-uac2-pb2.sh builds the kernel (Image.gz, modules, and the SK's
# device trees next to the PocketBeagle 2's), and Buildroot's
# bb_pocketbeagle2_avb_defconfig the root file system. This script runs those
# steps for the SK, and makes what is the SK's own:
#
#   k3-am625-sk-usb.dtb      the USB-to-Milan bridge: DP83867 on CPSW3G port 2
#                            (RGMII2) -> eth0; identify on SW5 and LD11. The
#                            tree the SK's A/B card boots
#   k3-am625-sk-tdm8*.dtb    the TDM8 link on McASP1 / McASP0 (five trees)
#   k3-am625-sk.dtb          the untouched mainline tree
#
# and the SK's boot partition and factory card (see "RAUC A/B" below).
#
# The TDM8 bring-up flows stay: stage/deploy put the shared kernel and the SK's
# trees on an extlinux card or a live board, one label per tree, the stock tree
# as a fallback. See README.tdm8-sk-am62b.md.
#
# Usage: build-tdm8-uac2-sk.sh [fetch|shim|dts|config|dtb|build|stage|deploy|all|image|
#                               rootfs|bootloader|loaders|bootdir|bundle|sdcard|card]
#        fetch..build = build-tdm8-uac2-pb2.sh's: the one kernel and every tree
#        all        = ... build + deploy over ssh (live board, extlinux)
#        image      = ... build + stage into res/spare-sd-sk/boot (a TDM8
#                     bring-up card with every extlinux label, no A/B)
#        rootfs     = Buildroot bb_pocketbeagle2_avb_defconfig into ../buildroot-pb2
#        bootloader = check u-boot-pb/out_sk (./build.sh SK): HS-FS, A/B environment
#        loaders DIR, bootdir LOADERS OUT, sdcard BUNDLE LOADERS OUT
#                   = the SK's boot files and factory card, as build-tdm8-uac2-pb2.sh's
#        bundle [OUT.raucb] = build-tdm8-uac2-pb2.sh bundle: the one bundle,
#                     checked as an SK slot
#        card [OUT] = kernel + rootfs + bootloader + bundle + the SK's A/B factory card
# Env:   KVER BOARD JOBS CROSS_COMPILE SK_DEFAULT_LABEL SK_USB_APPEND
#        UBOUT_SK BR_SRC BR_OUT BR_HOST ROOTTAR ROOT_OVERLAY RAUC_CERT RAUC_KEY SK_LOADERS
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KVER="${KVER:-v7.1}"
BOARD="${BOARD:-sk}"               # ssh alias of a live SK-AM62B-P1
JOBS="${JOBS:-$(nproc)}"
export KVER BOARD JOBS
KSRC="$HERE/linux"
PB2="$HERE/build-tdm8-uac2-pb2.sh" # the one kernel, its trees and the bundle
DTB_NAME="k3-am625-sk-tdm8"        # McASP1 8x8, audio-bus tap
DTB_OSPI_NAME="k3-am625-sk-tdm8-ospi"      # McASP1 8x8 via OSPI0 pads + J3-15
DTB_SPLIT_NAME="k3-am625-sk-tdm8-split"    # McASP1 TX + McASP0 RX, 2 off-header wires
DTB_J3_NAME="k3-am625-sk-tdm8-j3"  # McASP0 on J3, capture only
DTB_J3M1_NAME="k3-am625-sk-tdm8-j3-mcasp1" # McASP1 on J3, capture only, no TIFS clash
DTB_USB_NAME="k3-am625-sk-usb"     # USB-to-Milan bridge, RGMII2 -> eth0
DTB_STOCK="k3-am625-sk"            # untouched mainline SK tree, the fallback
OUTDIR="$HERE/res/tdm8-sk"         # build-tdm8-uac2-pb2.sh dtb puts them here
STAGE="$HERE/.kstage-tdm8-pb2"     # the one kernel's modules
BOOTDIR="$HERE/res/spare-sd-sk/boot"
UBOUT_SK="${UBOUT_SK:-$HERE/u-boot-pb/out_sk}"   # ./build.sh SK, from the PocketBeagle 2's tree
UB_VARIANT=hs-fs                   # the SK-AM62B-P1's silicon
BR_SRC="${BR_SRC:-$HERE/../buildroot}"         # fetch.sh, at buildroot.pin
BR_OUT="${BR_OUT:-$HERE/../buildroot-pb2}"     # the one root file system
# Which label the boot menu selects on its own. "tdm8" is the McASP1 8x8 tree;
# set SK_DEFAULT_LABEL=tdm8-j3 on a board where the FPGA cable lands on the
# 40-pin header instead, which is capture only, and SK_DEFAULT_LABEL=usb for
# the USB-to-Milan bridge. Either way the other labels stay in the menu, so
# this only changes what happens when nobody touches the console.
# TDM8_DEFAULT_LABEL is the old name and still works.
SK_DEFAULT_LABEL="${SK_DEFAULT_LABEL:-${TDM8_DEFAULT_LABEL:-tdm8}}"
case "$SK_DEFAULT_LABEL" in
tdm8|tdm8-ospi|tdm8-split|tdm8-j3|tdm8-j3-mcasp1|notdm8|usb) ;;
*) echo "SK_DEFAULT_LABEL=$SK_DEFAULT_LABEL: not one of tdm8 tdm8-ospi tdm8-split tdm8-j3 tdm8-j3-mcasp1 notdm8 usb" >&2; exit 1 ;;
esac
# The SK's own console and root: main_uart0 = ttyS2 @ 0x02800000 (the XDS110
# USB debug port), the microSD as mmcblk1 (aliases "mmc1 = &sdhci1").
DEFAULT_APPEND="console=ttyS2,115200n8 earlycon=ns16550a,mmio32,0x02800000,115200n8 no-console-suspend root=/dev/mmcblk1p2 ro rootfstype=ext4 rootwait net.ifnames=0"
# Added to the "usb" label only: the PocketBeagle 2 "ethcap" label's
# (PB2_ETHCAP_APPEND in build-tdm8-uac2-pb2.sh, where each argument is
# explained), the same four A53s. Set it empty to boot without isolation.
SK_USB_APPEND="${SK_USB_APPEND-isolcpus=domain,managed_irq,1-3 nohz_full=1-3 rcu_nocbs=1-3 irqaffinity=0 rcu_nocb_poll ti_am65_cpsw_nuss.rx_flows=8 ti_am65_cpsw_nuss.zc_rx_flows=4 ti_am65_cpsw_nuss.q8_layout=1 hugepages=16}"
CROSS="${CROSS_COMPILE:-aarch64-linux-gnu-}"
# As build-tdm8-uac2-pb2.sh: the BSP commit's date for the factory card, so a
# rebuild of this commit gives the same bytes.
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$HERE" show -s --format=%ct HEAD)}"
M() { make -C "$KSRC" ARCH=arm64 CROSS_COMPILE="$CROSS" LOCALVERSION= "$@"; }

# Stage the boot artifacts into res/spare-sd-sk/boot/ so build-spare-sd.sh can
# make a card out of them.  Non-destructive: anything already staged there is
# kept as a fallback entry, and re-running replaces our own labels rather than
# stacking duplicates.
stage() {
	local rel append existing
	rel=$(M -s kernelrelease)
	for d in "$DTB_NAME" "$DTB_OSPI_NAME" "$DTB_SPLIT_NAME" "$DTB_J3_NAME" "$DTB_J3M1_NAME" "$DTB_USB_NAME" "$DTB_STOCK"; do
		[ -f "$OUTDIR/$d.dtb" ] || { echo "run '$0 dtb' first" >&2; exit 1; }
	done
	[ -f "$KSRC/arch/arm64/boot/Image.gz" ] || { echo "run '$0 build' first" >&2; exit 1; }

	mkdir -p "$BOOTDIR/ti" "$BOOTDIR/extlinux"
	cp "$KSRC/arch/arm64/boot/Image.gz" "$BOOTDIR/Image-$rel.gz"
	for d in "$DTB_NAME" "$DTB_OSPI_NAME" "$DTB_SPLIT_NAME" "$DTB_J3_NAME" "$DTB_J3M1_NAME" "$DTB_USB_NAME" "$DTB_STOCK"; do
		cp "$OUTDIR/$d.dtb" "$BOOTDIR/ti/$d.dtb"
	done
	sh "$HERE/res/tdm8-pb2/check-ethcap-dtb.sh" "$BOOTDIR/ti/$DTB_USB_NAME.dtb" 1

	# reuse whatever cmdline is already staged; otherwise the SK default:
	# main_uart0 = ttyS2 @ 0x02800000, rootfs on the microSD (sdhci1 = mmcblk1)
	# NB: grep -m1 stops per FILE, so two files yield two lines - head -1 after.
	append=$(grep -h 'append' "$BOOTDIR/extlinux/extlinux.conf" \
		"$BOOTDIR/extlinux/extlinux.conf.orig" 2>/dev/null |
		head -1 | sed 's/^[[:space:]]*append //')
	[ -n "$append" ] || append="$DEFAULT_APPEND"

	# everything from the first "label" onward, minus labels we own
	existing=$(awk '/^label /{ keep = ($2 != "tdm8" && $2 != "tdm8-ospi" && $2 != "tdm8-split" && $2 != "tdm8-j3" && $2 != "tdm8-j3-mcasp1" && $2 != "notdm8" && $2 != "usb") } keep' \
		"$BOOTDIR/extlinux/extlinux.conf" 2>/dev/null || true)

	{
		echo "menu title TI SK-AM62B-P1 microSD (TDM8 -> UAC2 / USB-to-Milan bridge)"
		echo "timeout 30"
		echo "prompt 1"
		echo "default $SK_DEFAULT_LABEL"
		echo "label tdm8"
		echo "    menu label Linux $rel + TDM8 8x8 on McASP1"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_NAME.dtb"
		echo "    append $append"
		echo "label tdm8-ospi"
		echo "    menu label Linux $rel + TDM8 8x8 on McASP1 (OSPI0 D5/D6/D7 + J3-15, flash off)"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_OSPI_NAME.dtb"
		echo "    append $append"
		echo "label tdm8-split"
		echo "    menu label Linux $rel + TDM8 8x8 split: McASP1 TX (OSPI0 D6/D7 + J3-31) / McASP0 RX (J3-39/12/33)"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_SPLIT_NAME.dtb"
		echo "    append $append"
		echo "label tdm8-j3"
		echo "    menu label Linux $rel + TDM8 8-in on McASP0 (J3-39/12/33, clashes with TIFS UART1)"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_J3_NAME.dtb"
		echo "    append $append"
		echo "label tdm8-j3-mcasp1"
		echo "    menu label Linux $rel + TDM8 8-in on McASP1 (J3-22/5/15, no TIFS clash)"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_J3M1_NAME.dtb"
		echo "    append $append"
		# same kernel, stock device tree: isolates a TDM8 DT problem from a
		# kernel problem without reflashing
		echo "label notdm8"
		echo "    menu label Linux $rel, stock SK device tree (TDM8 off)"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_STOCK.dtb"
		echo "    append $append"
		# the PocketBeagle 2 "ethcap" label's bridge, on the SK's RGMII2
		echo "label usb"
		echo "    menu label Linux $rel + USB-to-Milan bridge (DP83867 on RGMII2, eth0)"
		echo "    kernel /Image-$rel.gz"
		echo "    fdtdir /"
		echo "    fdt /ti/$DTB_USB_NAME.dtb"
		echo "    append $append${SK_USB_APPEND:+ $SK_USB_APPEND}"
		[ -n "$existing" ] && echo "$existing"
	} > "$BOOTDIR/extlinux/extlinux.conf.new"
	mv "$BOOTDIR/extlinux/extlinux.conf.new" "$BOOTDIR/extlinux/extlinux.conf"

	echo "staged into $BOOTDIR:"
	echo "  Image-$rel.gz"
	echo "  ti/$DTB_NAME.dtb  ti/$DTB_OSPI_NAME.dtb  ti/$DTB_SPLIT_NAME.dtb  ti/$DTB_J3_NAME.dtb  ti/$DTB_J3M1_NAME.dtb  ti/$DTB_USB_NAME.dtb  ti/$DTB_STOCK.dtb"
	echo "  extlinux/extlinux.conf  (default=$SK_DEFAULT_LABEL; kept: $(echo "$existing" | grep -c '^label ') pre-existing label(s))"
	echo "next: BOOTSRC=res/spare-sd-sk/boot UBOUT=u-boot-pb/out_sk \\"
	echo "      R5_NAME=tiboot3-am62x-hs-fs-evm.bin KIMG_NAME=Image-$rel.gz \\"
	echo "      ROOTTAR=../buildroot-pb2/images/rootfs.tar.gz \\"
	echo "      ./build-spare-sd.sh res/spare-sd-sk/sk-am62b-tdm8.img"
	echo "(a TDM8 bring-up card; the SK's A/B card is: $0 card)"
}

deploy() {
	local rel; rel=$(M -s kernelrelease)
	for d in "$DTB_NAME" "$DTB_OSPI_NAME" "$DTB_SPLIT_NAME" "$DTB_J3_NAME" "$DTB_J3M1_NAME" "$DTB_USB_NAME" "$DTB_STOCK"; do
		[ -f "$OUTDIR/$d.dtb" ] || { echo "run '$0 dtb' first" >&2; exit 1; }
	done
	tar -C "$STAGE/lib/modules" -czf /tmp/kmods-"$rel".tgz "$rel"
	scp "$KSRC/arch/arm64/boot/Image.gz" "$BOARD":/tmp/Image-"$rel".gz
	scp /tmp/kmods-"$rel".tgz "$BOARD":/tmp/
	scp "$OUTDIR/$DTB_NAME.dtb" "$OUTDIR/$DTB_J3_NAME.dtb" "$OUTDIR/$DTB_STOCK.dtb" "$OUTDIR/$DTB_USB_NAME.dtb" "$BOARD":/tmp/
	ssh "$BOARD" "rel='$rel' DTB='$DTB_NAME' DTB_J3='$DTB_J3_NAME' DTB_STOCK='$DTB_STOCK' \
		DTB_USB='$DTB_USB_NAME' USB_APPEND='$SK_USB_APPEND' DEFAULT_LABEL='$SK_DEFAULT_LABEL' \
		DEFAULT_APPEND='$DEFAULT_APPEND' sh -s" <<'REMOTE'
set -e
# the board's tar may be BusyBox (no -z); modules go to a versioned dir so kernels coexist
gzip -dc /tmp/kmods-"$rel".tgz | tar -C /lib/modules -xf -
depmod "$rel" 2>/dev/null || true
mkdir -p /mnt/bootp; mount /dev/mmcblk1p1 /mnt/bootp
mkdir -p /mnt/bootp/ti /mnt/bootp/extlinux
cp /tmp/Image-"$rel".gz /mnt/bootp/Image-"$rel".gz
for d in "$DTB" "$DTB_J3" "$DTB_STOCK" "$DTB_USB"; do cp /tmp/"$d".dtb /mnt/bootp/ti/"$d".dtb; done
[ -f /mnt/bootp/extlinux/extlinux.conf.orig ] || \
	cp /mnt/bootp/extlinux/extlinux.conf /mnt/bootp/extlinux/extlinux.conf.orig 2>/dev/null || true
A=$(grep -m1 'append' /mnt/bootp/extlinux/extlinux.conf.orig 2>/dev/null | sed 's/^[[:space:]]*append //')
[ -n "$A" ] || A="$DEFAULT_APPEND"
case "$DEFAULT_LABEL" in tdm8|tdm8-j3|notdm8|usb) ;; *) DEFAULT_LABEL=tdm8 ;; esac
cat > /mnt/bootp/extlinux/extlinux.conf <<EXL
menu title TI SK-AM62B-P1 microSD
timeout 30
prompt 1
default $DEFAULT_LABEL
label tdm8
    kernel /Image-$rel.gz
    fdtdir /
    fdt /ti/$DTB.dtb
    append $A
label tdm8-j3
    kernel /Image-$rel.gz
    fdtdir /
    fdt /ti/$DTB_J3.dtb
    append $A
label notdm8
    kernel /Image-$rel.gz
    fdtdir /
    fdt /ti/$DTB_STOCK.dtb
    append $A
label usb
    kernel /Image-$rel.gz
    fdtdir /
    fdt /ti/$DTB_USB.dtb
    append $A${USB_APPEND:+ $USB_APPEND}
EXL
sync; umount /mnt/bootp
echo "deployed $rel + $DTB.dtb / $DTB_J3.dtb / $DTB_STOCK.dtb / $DTB_USB.dtb (default $DEFAULT_LABEL)"
echo "enable the bridge with: sed -i 's/^TDM8_ENABLE=no/TDM8_ENABLE=yes/' /etc/tdm8/tdm8.env"
echo "for the tdm8-j3 label also set: TDM8_DIRECTION=capture"
echo "then reboot; the serial console can still pick 'notdm8'"
REMOTE
}

# The root file system: the PocketBeagle 2's, which holds the SK's board data
# (br2-external/board/ti-sk-am62b/post-build.sh). Its post-build installs the
# one kernel's modules ($STAGE), so build the kernel first.
rootfs() {
	local tar="$BR_OUT/images/rootfs.tar.gz"
	[ -f "$BR_SRC/Makefile" ] || { echo "no Buildroot at $BR_SRC: run ./fetch.sh" >&2; exit 1; }
	[ -d "$STAGE/lib/modules" ] || { echo "no modules in $STAGE: run $0 build first" >&2; exit 1; }
	make -C "$BR_SRC" O="$BR_OUT" BR2_EXTERNAL="$HERE/br2-external" bb_pocketbeagle2_avb_defconfig
	make -C "$BR_SRC" O="$BR_OUT" BR2_JLEVEL="$JOBS"
	ab_tmp
	mkdir -p "$AB_TMP/rootfs"
	tar -C "$AB_TMP/rootfs" -xzf "$tar" ./etc ./usr/share/board ./usr/sbin/board-detect.sh ./usr/sbin/sk-jack-mixer.sh
	ab_check_board "$AB_TMP/rootfs"
	echo "rootfs: $tar"
}

# ---- RAUC A/B, as the PocketBeagle 2 (issue #27) ---------------------------
#
# The SK boots the PocketBeagle 2's way: loaders from the same sources
# (./build.sh SK, res/uboot/loaders.pin), the same bootchooser
# (res/ab/pb2-boot.cmd.in through res/ab/sk-boot.sed), and the same slots,
# bundle, watchdog deadline, /data and factory card layout
# (res/sdcard/build-sdcard.py, res/sdcard/layout.json):
#
#   bootloader          check u-boot-pb/out_sk: HS-FS, the A/B environment,
#                       and a built-in environment that is the one the card
#                       stores (res/sdcard/sk-factory-env.txt)
#   loaders <dir>       its three loaders, under their names on the card
#   bootdir <loaders> <out>
#                       the SK's boot files: boot.scr made here, the loaders
#                       only if res/sdcard/sk-loaders.sha256 lists them
#   bundle [out.raucb]  build-tdm8-uac2-pb2.sh bundle, the one bundle
#                       (compatible pocketbeagle2-am62x on both boards),
#                       checked as an SK slot: rauc install <bundle> on the board
#   sdcard <bundle> <loaders> <out dir>
#                       the SK's factory card: both slots from the bundle's
#                       rootfs.tar.gz, bootdir's boot files, the SK's stored
#                       environment, at res/sdcard/layout.json
#   card [out dir]      kernel, rootfs, bootloader check, bundle and factory
#                       card in one go
#
# A slot is the rootfs, /boot (Image.gz and every PocketBeagle 2 and SK device
# tree) and /lib/modules. The SK's bootchooser loads /boot/k3-am625-sk-usb.dtb,
# the "usb" label's bridge, unless the environment names another of the
# slot's trees: fw_setenv sk_dtb k3-am625-sk-tdm8.dtb.

RAUC_COMPATIBLE="pocketbeagle2-am62x"
RAUC_CERT="${RAUC_CERT:-$HERE/res/rauc/rauc-dev.cert.pem}"
RAUC_KEY="${RAUC_KEY:-$HERE/res/rauc/rauc-dev.key.pem}"
# host-rauc, host-squashfs, host-genimage and host-uboot-tools, from the
# Buildroot output (card builds them)
BR_HOST="${BR_HOST:-$BR_OUT/host}"
export BR_HOST
SK_LOADERS_LIST="$HERE/res/sdcard/sk-loaders.sha256"
SK_FACTORY_ENV="$HERE/res/sdcard/sk-factory-env.txt"
SK_DTBS="$DTB_NAME $DTB_OSPI_NAME $DTB_SPLIT_NAME $DTB_J3_NAME $DTB_J3M1_NAME $DTB_USB_NAME $DTB_STOCK"

# One work directory for an A/B action, removed on exit
ab_tmp() {
	if [ -z "${AB_TMP:-}" ]; then
		AB_TMP=$(mktemp -d)
		trap 'rm -rf "$AB_TMP"' EXIT
	fi
}

# The "usb" label's kernel arguments, without root= and ro: the bootchooser
# adds the slot's own
ab_append() {
	echo "$DEFAULT_APPEND${SK_USB_APPEND:+ $SK_USB_APPEND}" | sed 's/ root=[^ ]*//; s/ ro / /'
}

# The bootloader build, for sk.boot= on the kernel command line
ab_bootver() {
	python3 "$HERE/tools/version.py" build-id
}

# The bootchooser, with the "usb" label's arguments and the bootloader build,
# as a FIT script (res/ab/pb2-mkscr.sh). <mkimage> <work dir>: leaves
# boot.cmd and boot.scr there.
ab_boot_scr() {
	sed -f "$HERE/res/ab/sk-boot.sed" "$HERE/res/ab/pb2-boot.cmd.in" | cat -s |
		sed -e "/^setenv cargs /s|@APPEND@|$(ab_append)|" \
		    -e "/^setenv cargs /s|@BOOTVER@|$(ab_bootver)|" > "$2/boot.cmd"
	"$HERE/res/ab/pb2-mkscr.sh" "$1" "$2/boot.cmd" "$2/boot.scr" "SK-AM62B-P1 A/B bootchooser"
}

# What makes the one root file system boot as an SK-AM62B-P1 A/B slot, checked
# rather than copied: the PocketBeagle 2's overlay holds the slots, the
# environment and the watchdog (the same SoC on the same microSD, mmcblk1),
# and the SK's board data is there for board-detect.sh. <root dir>
ab_check_board() {
	local r="$1" c bad=0 b="$1/usr/share/board/sk-am62b"
	c="$r/etc/rauc/system.conf"
	# the slots and the boot region of res/sdcard/layout.json, and the one
	# compatible both boards install
	for want in "compatible=$RAUC_COMPATIBLE" "bootloader=uboot" \
	            "device=/dev/mmcblk1p2" "device=/dev/mmcblk1p3" "bootname=A" "bootname=B" \
	            "type=boot-mbr-switch" "region-start=1M" "region-size=600M"; do
		grep -qx "$want" "$c" || { echo "$c: no $want" >&2; bad=1; }
	done
	# fw_printenv's copies, where res/uboot/pb2-ab-env.sh sk puts U-Boot's
	for want in "0x80000" "0xc0000"; do
		grep -Eq "^/dev/mmcblk1[[:space:]]+$want[[:space:]]+0x1f000\$" "$r/etc/fw_env.config" ||
			{ echo "$r/etc/fw_env.config: no /dev/mmcblk1 $want 0x1f000" >&2; bad=1; }
	done
	# the deadline's watchdog: RTI0, the AM625's e000000
	grep -qx "RTI=e000000.watchdog" "$r/etc/init.d/S04watchdog" ||
		{ echo "$r/etc/init.d/S04watchdog: not RTI0" >&2; bad=1; }
	# the board data, and the step that mounts it before anything reads it
	[ -x "$r/usr/sbin/board-detect.sh" ] || { echo "$r: no /usr/sbin/board-detect.sh" >&2; bad=1; }
	grep -q '^if ! /usr/sbin/board-detect.sh; then$' "$r/etc/init.d/rcS" ||
		{ echo "$r/etc/init.d/rcS: does not run board-detect.sh" >&2; bad=1; }
	grep -qx 'AVB_IDENTIFY_BUTTON=tps65219-pwrbutton' "$b/etc/avb/avb.env" 2>/dev/null ||
		{ echo "$b: no SK identify button" >&2; bad=1; }
	grep -qx 'AVB_JACK_PCM=hw:CARD=AM62xSKEVM,DEV=0' "$b/etc/avb/avb.env" 2>/dev/null ||
		{ echo "$b: no SK jack PCM" >&2; bad=1; }
	grep -qx 'entity_model_id=0x024B4C534B000101' "$b/etc/milan/entity.conf" 2>/dev/null ||
		{ echo "$b: no SK entity model" >&2; bad=1; }
	grep -q '^ttyS2::respawn:.*/sbin/getty .* ttyS2 ' "$b/etc/inittab" 2>/dev/null ||
		{ echo "$b: no ttyS2 getty" >&2; bad=1; }
	[ -x "$r/usr/sbin/sk-jack-mixer.sh" ] || { echo "$r: no /usr/sbin/sk-jack-mixer.sh" >&2; bad=1; }
	[ "$bad" -eq 0 ] || { echo "not an SK-AM62B-P1 root file system" >&2; exit 1; }
	echo "rootfs: $RAUC_COMPATIBLE, A/B on mmcblk1p2/p3, environment at 0x80000/0xc0000, RTI0 deadline, SK board data"
}

# ab_check_board, and the slot's /boot: the SK's bridge tree, which the
# bootchooser loads. <root dir>
ab_check_slot() {
	local r="$1" dtb="$1/boot/$DTB_USB_NAME.dtb" d bad=0
	ab_check_board "$r"
	for d in $SK_DTBS; do
		[ -s "$r/boot/$d.dtb" ] || { echo "$r/boot: no $d.dtb" >&2; bad=1; }
	done
	sh "$HERE/res/tdm8-pb2/check-ethcap-dtb.sh" "$dtb" 1 >/dev/null || bad=1
	# board-detect.sh picks the SK's board data by this compatible
	fdtget -t s "$dtb" / compatible | tr ' ' '\n' | grep -qx 'ti,am625-sk' ||
		{ echo "$dtb: not ti,am625-sk" >&2; bad=1; }
	[ "$(fdtget -t s "$dtb" /bus@f0000/watchdog@e000000 compatible)" = ti,j7-rti-wdt ] ||
		{ echo "$dtb: no RTI0 at e000000" >&2; bad=1; }
	case "$(fdtget -t s "$dtb" /bus@f0000/watchdog@e000000 status 2>/dev/null || echo okay)" in
	okay|ok) ;;
	*) echo "$dtb: RTI0 disabled" >&2; bad=1 ;;
	esac
	# mmcblk1 is the microSD: Linux numbers it by the mmc1 alias
	[ "$(fdtget -t s "$dtb" /aliases mmc1)" = /bus@f0000/mmc@fa00000 ] ||
		{ echo "$dtb: mmc1 is not sdhci1 (the microSD)" >&2; bad=1; }
	[ "$bad" -eq 0 ] || { echo "not an SK-AM62B-P1 A/B slot" >&2; exit 1; }
	echo "slot: boots the SK-AM62B-P1 with $DTB_USB_NAME.dtb"
}

# The card stores U-Boot's environment, which then replaces the built-in one:
# it must be this U-Boot's own, plus the A/B variables. <u-boot-initial-env>
ab_check_env() {
	if ! diff -u <(LC_ALL=C sort "$1") \
	             <(grep -vE '^(BOOT_ORDER|BOOT_A_LEFT|BOOT_B_LEFT|sk_dtb)=' "$SK_FACTORY_ENV" | LC_ALL=C sort) >&2; then
		echo "$1: the built-in environment is not the one $SK_FACTORY_ENV stores on the card" >&2
		echo "  a new U-Boot needs a new $SK_FACTORY_ENV, made from its u-boot-initial-env" >&2
		exit 1
	fi
}

bootloader() {
	[ -d "$UBOUT_SK" ] || { echo "no $UBOUT_SK: run ./build.sh SK" >&2; exit 1; }
	# the TI firmware the loaders were built from (res/uboot/loaders.pin)
	FW="${FW:-$HERE/loaders-src/ti-linux-firmware}" SOC=am62x VARIANT="$UB_VARIANT" \
		"$HERE/res/uboot/check-bootloader.sh" "$UBOUT_SK"
	# a bootloader without the A/B environment would forget every attempt
	grep -q '^CONFIG_ENV_IS_IN_MMC=y' "$UBOUT_SK/a53/.config" || {
		echo "$UBOUT_SK keeps no environment: rebuild with SK_AB_ENV=on ./build.sh SK" >&2
		exit 1
	}
	ab_check_env "$UBOUT_SK/a53/u-boot-initial-env"
	echo "bootloader: $UBOUT_SK, A/B environment, built-in environment = $(basename "$SK_FACTORY_ENV")"
}

# ./build.sh SK's loaders under their names on the card. <out dir>
loaders() {
	local out="${1:?usage: $0 loaders <out dir>}"
	bootloader
	[ ! -e "$out" ] || { echo "$out exists" >&2; exit 1; }
	mkdir -p "$out"
	cp "$UBOUT_SK/r5/tiboot3-am62x-$UB_VARIANT-evm.bin" "$out/tiboot3.bin"
	cp "$UBOUT_SK/a53/tispl.bin" "$out/tispl.bin"
	cp "$UBOUT_SK/a53/u-boot.img" "$out/u-boot.img"
	(cd "$out" && sha256sum tiboot3.bin tispl.bin u-boot.img)
}

# The factory card's boot files, for res/sdcard/build-sdcard.py --boot-dir:
# boot.scr made here with Buildroot's mkimage and dtc and SOURCE_DATE_EPOCH;
# the three loaders only if res/sdcard/sk-loaders.sha256 lists them, as
# build-tdm8-uac2-pb2.sh bootdir does with the PocketBeagle 2's list.
# <loaders dir> <out dir>
bootdir() {
	local src="${1:?usage: $0 bootdir <loaders dir> <out dir>}"
	local out="${2:?usage: $0 bootdir <loaders dir> <out dir>}" w f
	ab_tmp
	for f in mkimage dtc; do
		[ -x "$BR_HOST/bin/$f" ] || { echo "missing: $BR_HOST/bin/$f (host-uboot-tools, see the defconfig)" >&2; exit 1; }
	done
	[ ! -e "$out" ] || { echo "$out exists" >&2; exit 1; }
	(cd "$src" && sha256sum --check --strict "$SK_LOADERS_LIST") || {
		echo "$src: the loaders are not the ones $SK_LOADERS_LIST lists" >&2
		echo "  new loaders need a new list, and an SK boot test, before they reach a card" >&2
		exit 1
	}
	w="$AB_TMP/bootdir"
	mkdir -p "$w"
	# pb2-mkscr.sh and mkimage take dtc from PATH: Buildroot's comes first
	( PATH="$BR_HOST/bin:$PATH"; ab_boot_scr "$BR_HOST/bin/mkimage" "$w" )
	mkdir -p "$out"
	for f in tiboot3.bin tispl.bin u-boot.img; do
		cp "$src/$f" "$out/$f"
	done
	cp "$w/boot.scr" "$out/boot.scr"
	(cd "$out" && sha256sum --check --strict "$SK_LOADERS_LIST")
	"$BR_HOST/bin/mkimage" -l "$out/boot.scr"
	grep -ao 'sk\.boot=[0-9][^ "]*' "$out/boot.scr"
}

# The one bundle, made by build-tdm8-uac2-pb2.sh (compatible
# pocketbeagle2-am62x, both boards' trees in the slot), checked as an SK slot.
# [out.raucb]
bundle() {
	local out
	out="${1:-$HERE/res/rauc/bosphorus-$(python3 "$HERE/tools/version.py" version).raucb}"
	ROOTTAR="${ROOTTAR:-$BR_OUT/images/rootfs.tar.gz}" "$PB2" bundle "$out"
	ab_tmp
	ab_bundle_slot "$out" "$AB_TMP/bundle"
	ab_check_slot "$AB_TMP/bundle/slot"
}

# A signed bundle of the compatible both boards install, and its slot's
# files the checks read, under <dir>/slot. <bundle> <dir>
ab_bundle_slot() {
	local f
	for f in rauc unsquashfs; do
		[ -x "$BR_HOST/bin/$f" ] || { echo "missing: $BR_HOST/bin/$f (make -C $BR_SRC O=$BR_OUT host-$f)" >&2; exit 1; }
	done
	# rauc runs unsquashfs from PATH: Buildroot's
	PATH="$BR_HOST/bin:$PATH" "$BR_HOST/bin/rauc" info --keyring="$RAUC_CERT" "$1" |
		grep -qx "Compatible: *'$RAUC_COMPATIBLE'" || {
		echo "$1: not a signed $RAUC_COMPATIBLE bundle" >&2
		exit 1
	}
	"$BR_HOST/bin/unsquashfs" -q -n -d "$2/raucb" "$1" rootfs.tar.gz
	mkdir -p "$2/slot"
	tar -C "$2/slot" -xzf "$2/raucb/rootfs.tar.gz" ./etc ./boot ./usr/share/board \
		./usr/sbin/board-detect.sh ./usr/sbin/sk-jack-mixer.sh
}

# The factory card, as the PocketBeagle 2's release card is made
# (docs/build/reproducible-build.md): its slots are the bundle's payload, so
# a card and an update of one build hold the same root.
# <bundle> <loaders dir> <out dir>
sdcard() {
	local bundle="${1:?usage: $0 sdcard <bundle> <loaders dir> <out dir>}"
	local src="${2:?usage: $0 sdcard <bundle> <loaders dir> <out dir>}"
	local out="${3:?usage: $0 sdcard <bundle> <loaders dir> <out dir>}" name w
	ab_tmp
	name="sdcard-sk-am62b-p1-$(python3 "$HERE/tools/version.py" version).img"
	python3 "$HERE/tools/version.py" check --artifact "$out/$name" >/dev/null
	[ -x "$BR_HOST/bin/genimage" ] || { echo "missing: $BR_HOST/bin/genimage (make -C $BR_SRC O=$BR_OUT host-genimage)" >&2; exit 1; }
	w="$AB_TMP/sdcard"
	mkdir -p "$w"
	ab_bundle_slot "$bundle" "$w"
	ab_check_slot "$w/slot"
	bootdir "$src" "$w/boot"
	# the system's mke2fs and mtools, as for the PocketBeagle 2's card
	fakeroot python3 "$HERE/res/sdcard/build-sdcard.py" --genimage "$BR_HOST/bin/genimage" \
		--rootfs-tar "$w/raucb/rootfs.tar.gz" --boot-dir "$w/boot" --work-dir "$w/card" \
		--output-dir "$out" --name "$name" --env "$SK_FACTORY_ENV" --dtb "$DTB_USB_NAME.dtb"
	rm -rf "$w"
}

# Kernel, rootfs, the bootloader check, the bundle and the factory card, under
# <out dir> (default res/sdcard-sk). SK_LOADERS names a directory of loaders
# that res/sdcard/sk-loaders.sha256 lists; by default ./build.sh SK's.
card() {
	local out="${1:-$HERE/res/sdcard-sk}" v
	ab_tmp
	v=$(python3 "$HERE/tools/version.py" version)
	rootfs
	make -C "$BR_SRC" O="$BR_OUT" host-rauc host-squashfs host-genimage host-dosfstools host-mtools
	bootloader
	[ -n "${SK_LOADERS:-}" ] || { loaders "$AB_TMP/loaders"; SK_LOADERS="$AB_TMP/loaders"; }
	bundle "$out/bosphorus-$v.raucb"
	sdcard "$out/bosphorus-$v.raucb" "$SK_LOADERS" "$out"
	(cd "$out" && sha256sum "bosphorus-$v.raucb" "sdcard-sk-am62b-p1-$v.img")
}

# the one kernel and every tree: build-tdm8-uac2-pb2.sh's steps
kernel() { "$PB2" config && "$PB2" dtb && "$PB2" build; }

case "${1:-all}" in
fetch|shim|dts|config|dtb|build) "$PB2" "$1" ;;
stage)  stage ;;
deploy) deploy ;;
all)    kernel; deploy ;;
image)  kernel; stage ;;
rootfs) rootfs ;;
bootloader) bootloader ;;
loaders) shift; loaders "$@" ;;
bootdir) shift; bootdir "$@" ;;
bundle) shift; bundle "$@" ;;
sdcard) shift; sdcard "$@" ;;
card)   kernel; card "${2:-}" ;;
*) echo "Usage: $0 {fetch|shim|dts|config|dtb|build|stage|deploy|all|image|rootfs|bootloader|loaders DIR|bootdir LOADERS OUT|bundle [OUT]|sdcard BUNDLE LOADERS OUT|card [OUT]}"; exit 1 ;;
esac
