#!/bin/bash

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# Build + deploy the TDM8 -> USB Audio Class 2.0 gadget stack for the
# TI SK-AM62B-P1 (AM625 Starter Kit).  Sibling of build-tdm8-uac2.sh, which does
# the same job for the MYIR AM6254; the two share the codec shim
# (res/tdm8/kl-tdm8-dummy.c) and the kernel fragment (res/kl-tdm8-uac2.config).
#
# The one real difference: mainline carries k3-am625-sk.dts, so the device trees
# are ordinary in-tree sources that #include it, not an injection into a vendor
# blob.  Two of them are built:
#
#   k3-am625-sk-tdm8.dtb     McASP1, 8 in + 8 out   (default)
#   k3-am625-sk-tdm8-j3.dtb  McASP0 on the 40-pin header J3, 8 in only
#
# Both are staged, and the stock k3-am625-sk.dtb is kept as a third extlinux
# entry, so a bad TDM8 tree is one serial-console keystroke away from a
# working boot.  See README.tdm8-sk-am62b.md.
#
# The USB-to-Milan bridge
# -----------------------
# The SK also runs the PocketBeagle 2's bridge (build-tdm8-uac2-pb2.sh, the
# "ethcap" label), from the same kernel and the same root file system
# (ti_sk_am62b_avb_defconfig):
#
#   k3-am625-sk-usb.dtb      DP83867 on CPSW3G port 2 (RGMII2) -> eth0, the
#                            cap's port; identify on SW5 and LD11
#
# Its "usb" label boots it with the PocketBeagle 2's CPU isolation
# (SK_USB_APPEND); SK_DEFAULT_LABEL=usb makes it the one that boots. The kernel
# is the PocketBeagle 2's: its patches (shim) and res/kl-pb2-am62.config, then
# res/kl-sk-am62b.config for the SK's hardware. See
# docs/integrator/porting-sk-am62b.md.
#
# Usage: build-tdm8-uac2-sk.sh [fetch|shim|dts|config|dtb|build|stage|deploy|all|image|
#                               rootfs|bootloader|sdimage [OUT.img]|card]
#        all        = ... build + deploy over ssh (live board)
#        image      = ... build + stage into res/spare-sd-sk/boot for build-spare-sd.sh
#        rootfs     = Buildroot ti_sk_am62b_avb_defconfig into ../buildroot-sk
#                     (after image: its post-build installs the staged modules)
#        bootloader = check u-boot-official/out_sk (./build.sh SK) is HS-FS
#        sdimage    = microSD image from the three, res/spare-sd-sk/sk-am62b-<label>.img
#        card       = image + rootfs + bootloader + sdimage
# Env:   KVER BOARD JOBS CROSS_COMPILE SK_DEFAULT_LABEL SK_USB_APPEND
#        UBOUT_SK BR_SRC BR_OUT ROOTTAR
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KVER="${KVER:-v7.1}"
BOARD="${BOARD:-sk}"               # ssh alias of a live SK-AM62B-P1
JOBS="${JOBS:-$(nproc)}"
KSRC="$HERE/linux"
DTB_NAME="k3-am625-sk-tdm8"        # McASP1 8x8, audio-bus tap
DTB_OSPI_NAME="k3-am625-sk-tdm8-ospi"      # McASP1 8x8 via OSPI0 pads + J3-15
DTB_SPLIT_NAME="k3-am625-sk-tdm8-split"    # McASP1 TX + McASP0 RX, 2 off-header wires
DTB_J3_NAME="k3-am625-sk-tdm8-j3"  # McASP0 on J3, capture only
DTB_J3M1_NAME="k3-am625-sk-tdm8-j3-mcasp1" # McASP1 on J3, capture only, no TIFS clash
DTB_USB_NAME="k3-am625-sk-usb"     # USB-to-Milan bridge, RGMII2 -> eth0
DTB_STOCK="k3-am625-sk"            # untouched mainline SK tree, the fallback
OUTDIR="$HERE/res/tdm8-sk"
STAGE="$HERE/.kstage-tdm8-sk"
BOOTDIR="$HERE/res/spare-sd-sk/boot"
UBOUT_SK="${UBOUT_SK:-$HERE/u-boot-official/out_sk}"   # ./build.sh SK
UB_VARIANT=hs-fs                   # the SK-AM62B-P1's silicon
BR_SRC="${BR_SRC:-$HERE/../buildroot}"     # fetch.sh, at buildroot.pin
BR_OUT="${BR_OUT:-$HERE/../buildroot-sk}"  # apart from the PocketBeagle 2's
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
# As build-tdm8-uac2-pb2.sh: LOCALVERSION= (set but empty) stops
# setlocalversion appending "+" for an out-of-tag tree, so the release is
# exactly 7.1.0-tdm8-sk-rt on every rebuild, and the build metadata, date and
# paths are the BSP commit's, not the build machine's.
export KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=kebag-logic
export KBUILD_BUILD_TIMESTAMP="$(git -C "$HERE" show -s --format=%cD HEAD)"
export KBUILD_BUILD_VERSION=1
KPREFIXMAP="-ffile-prefix-map=$KSRC=."
M() { make -C "$KSRC" ARCH=arm64 CROSS_COMPILE="$CROSS" LOCALVERSION= \
	KCFLAGS="$KPREFIXMAP" KAFLAGS="$KPREFIXMAP" "$@"; }

fetch() {
	[ -f "$KSRC/Makefile" ] || git clone --depth 1 --branch "$KVER" \
		https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git "$KSRC"
}

# The codec shim is board-independent - same file, same Kconfig/Makefile hooks
# as the MYIR build - and the bridge's kernel patches are the PocketBeagle 2's,
# applied as build-tdm8-uac2-pb2.sh shim applies them.  Idempotent, so running
# every board's script on the shared ./linux is fine.
shim() {
	"$HERE/res/tdm8/apply-tdm8-kernel.sh" "$KSRC"
	"$HERE/res/tdm8-pb2/apply-ethcap-kernel.sh" "$KSRC"
	python3 -I "$HERE/validation/pb2-tsn/test-avb-policy.py" "$KSRC" "$OUTDIR/avb-policy-test" "$KSRC"
	"$HERE/res/tdm8-pb2/apply-ncm-kernel.sh" "$KSRC"
	"$HERE/res/tdm8-pb2/apply-uac2-kernel.sh" "$KSRC"
}

# Copy the two SK device trees in and register them in ti/Makefile.
dts() { "$HERE/res/tdm8-sk/apply-tdm8-sk-dts.sh" "$KSRC"; }

config() {
	# A live SK's own config if there is one, otherwise plain arm64 defconfig -
	# which already carries the whole K3 base (see res/kl-sk-am62b.config).
	if ssh -o BatchMode=yes "$BOARD" 'zcat /proc/config.gz' > "$KSRC/.config" 2>/dev/null \
	   && [ -s "$KSRC/.config" ]; then
		echo "config: pulled /proc/config.gz from $BOARD"
	else
		echo "config: $BOARD unreachable, starting from arm64 defconfig" >&2
		rm -f "$KSRC/.config"
		M defconfig
	fi
	( cd "$KSRC" && ARCH=arm64 ./scripts/kconfig/merge_config.sh -m -O . \
		.config "$HERE/res/kl-tdm8-uac2.config" "$HERE/res/kl-pb2-am62.config" \
		"$HERE/res/kl-sk-am62b.config" )
	# the CPSW's RX flows at probe on every label, as build-tdm8-uac2-pb2.sh
	# cmdline_slot does with no slot forced
	"$KSRC/scripts/config" --file "$KSRC/.config" --disable CMDLINE_FORCE --enable CMDLINE_EXTEND \
		--set-str CMDLINE "ti_am65_cpsw_nuss.rx_flows=8 ti_am65_cpsw_nuss.zc_rx_flows=4 ti_am65_cpsw_nuss.q8_layout=1"
	M olddefconfig
	# olddefconfig only rewrites .config; setlocalversion (and so
	# `make kernelrelease`) reads include/config/auto.conf, which stays at the
	# previous board's value until a build syncs it. Both TDM8 scripts share
	# ./linux, so refresh it here or `stage`/`deploy` name things wrongly.
	M syncconfig
	echo "kernelrelease=$(M -s kernelrelease)"
	for s in CONFIG_SND_SOC_KL_TDM8_DUMMY CONFIG_SND_SIMPLE_CARD \
	         CONFIG_SND_SOC_DAVINCI_MCASP CONFIG_USB_F_UAC2 CONFIG_USB_CONFIGFS \
	         CONFIG_USB_DWC3_AM62; do
		grep -q "^$s=[ym]" "$KSRC/.config" || { echo "$s did not survive olddefconfig" >&2; exit 1; }
	done
	# these three decide whether the board can reach its own rootfs at all
	for s in CONFIG_MMC_SDHCI_AM654 CONFIG_GPIO_PCA953X CONFIG_REGULATOR_GPIO; do
		grep -q "^$s=y" "$KSRC/.config" || { echo "$s must be =y (microSD power path)" >&2; exit 1; }
	done
	# the USB-to-Milan bridge needs a real-time kernel and an isolatable core
	for s in CONFIG_PREEMPT_RT CONFIG_NO_HZ_FULL CONFIG_RCU_NOCB_CPU CONFIG_HZ_1000 \
	         CONFIG_XDP_SOCKETS CONFIG_HUGETLBFS; do
		grep -q "^$s=y" "$KSRC/.config" || { echo "$s must be =y (real-time bridge)" >&2; exit 1; }
	done
	# eth0, its PHY, and the PTP clock / TSN offloads
	for s in CONFIG_TI_K3_AM65_CPSW_NUSS CONFIG_TI_DAVINCI_MDIO CONFIG_PHY_TI_GMII_SEL \
	         CONFIG_DP83867_PHY CONFIG_TI_K3_AM65_CPTS CONFIG_TI_AM65_CPSW_QOS; do
		grep -q "^$s=y" "$KSRC/.config" || { echo "$s must be =y (AVB port)" >&2; exit 1; }
	done
	# identify: SW5 through the PMIC, LD11 through the TCA6424
	for s in CONFIG_MFD_TPS65219 CONFIG_INPUT_TPS65219_PWRBUTTON CONFIG_INPUT_EVDEV \
	         CONFIG_LEDS_GPIO CONFIG_LEDS_TRIGGER_TIMER; do
		grep -q "^$s=y" "$KSRC/.config" || { echo "$s must be =y (identify)" >&2; exit 1; }
	done
}

# Build both TDM8 trees plus the stock SK tree used by the fallback entry.
dtb() {
	[ -f "$KSRC/.config" ] || { echo "run '$0 config' first" >&2; exit 1; }
	[ -f "$KSRC/arch/arm64/boot/dts/ti/$DTB_NAME.dts" ] || { echo "run '$0 dts' first" >&2; exit 1; }
	M "ti/$DTB_NAME.dtb" "ti/$DTB_OSPI_NAME.dtb" "ti/$DTB_SPLIT_NAME.dtb" "ti/$DTB_J3_NAME.dtb" "ti/$DTB_J3M1_NAME.dtb" "ti/$DTB_USB_NAME.dtb" "ti/$DTB_STOCK.dtb"
	mkdir -p "$OUTDIR"
	for d in "$DTB_NAME" "$DTB_OSPI_NAME" "$DTB_SPLIT_NAME" "$DTB_J3_NAME" "$DTB_J3M1_NAME" "$DTB_USB_NAME" "$DTB_STOCK"; do
		cp "$KSRC/arch/arm64/boot/dts/ti/$d.dtb" "$OUTDIR/$d.dtb"
	done
	# the Ethernet Cap's policy check; the SK's RGMII2 PHY is at MDIO address 1
	sh "$HERE/res/tdm8-pb2/check-ethcap-dtb.sh" "$OUTDIR/$DTB_USB_NAME.dtb" 1
	ls -l "$OUTDIR"/*.dtb
}

build() {
	M -j"$JOBS" Image.gz modules
	rm -rf "$STAGE"
	M INSTALL_MOD_PATH="$STAGE" INSTALL_MOD_STRIP=1 modules_install
	ls -l "$STAGE"/lib/modules/*/kernel/sound/soc/codecs/snd-soc-kl-tdm8-dummy.ko*
}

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
	echo "next: BOOTSRC=res/spare-sd-sk/boot UBOUT=u-boot-official/out_sk \\"
	echo "      R5_NAME=tiboot3-am62x-hs-fs-evm.bin KIMG_NAME=Image-$rel.gz \\"
	echo "      ROOTTAR=../buildroot/output/images/rootfs.tar.gz \\"
	echo "      ./build-spare-sd.sh res/spare-sd-sk/sk-am62b-tdm8.img"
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

# Root file system. The post-build (board/ti-sk-am62b) runs the PocketBeagle 2
# one, which installs the modules stage() left in $STAGE, so run image first.
rootfs() {
	local tar="$BR_OUT/images/rootfs.tar.gz" v
	[ -f "$BR_SRC/Makefile" ] || { echo "no Buildroot at $BR_SRC: run ./fetch.sh" >&2; exit 1; }
	[ -d "$STAGE/lib/modules" ] || { echo "no modules in $STAGE: run $0 image first" >&2; exit 1; }
	make -C "$BR_SRC" O="$BR_OUT" BR2_EXTERNAL="$HERE/br2-external" ti_sk_am62b_avb_defconfig
	make -C "$BR_SRC" O="$BR_OUT" BR2_JLEVEL="$JOBS"
	# the two settings the SK post-build writes over the PocketBeagle 2 overlay
	v=$(tar -xOzf "$tar" ./etc/avb/avb.env | sed -n 's/^AVB_IDENTIFY_BUTTON=//p')
	[ "$v" = tps65219-pwrbutton ] || { echo "rootfs: AVB_IDENTIFY_BUTTON=$v, not tps65219-pwrbutton" >&2; exit 1; }
	v=$(tar -xOzf "$tar" ./etc/rauc/system.conf | sed -n 's/^compatible=//p')
	[ "$v" = sk-am62b-p1-am62x ] || { echo "rootfs: RAUC compatible=$v, not sk-am62b-p1-am62x" >&2; exit 1; }
	echo "rootfs: $tar (identify tps65219-pwrbutton, RAUC sk-am62b-p1-am62x)"
}

bootloader() {
	[ -d "$UBOUT_SK" ] || { echo "no $UBOUT_SK: run ./build.sh SK" >&2; exit 1; }
	SOC=am62x VARIANT="$UB_VARIANT" "$HERE/res/uboot/check-bootloader.sh" "$UBOUT_SK"
}

# The microSD image, with every SK path filled in: build-spare-sd.sh defaults
# to the MYIR GP chain, and one dropped assignment builds a card out of
# another board's bootloader.
sdimage() {
	local rel label out roottar r5 f miss=0
	sh "$HERE/res/tdm8-pb2/check-ethcap-dtb.sh" "$BOOTDIR/ti/$DTB_USB_NAME.dtb" 1
	rel=$(M -s kernelrelease)
	label=$(awk '$1 == "default" { print $2; exit }' "$BOOTDIR/extlinux/extlinux.conf" 2>/dev/null || true)
	out="${1:-$HERE/res/spare-sd-sk/sk-am62b-${label:-tdm8}.img}"
	roottar="${ROOTTAR:-$BR_OUT/images/rootfs.tar.gz}"
	r5="$UBOUT_SK/r5/tiboot3-am62x-$UB_VARIANT-evm.bin"
	for f in "$BOOTDIR/Image-$rel.gz" "$BOOTDIR/extlinux/extlinux.conf" \
	         "$r5" "$UBOUT_SK/a53/tispl.bin" "$UBOUT_SK/a53/u-boot.img" "$roottar"; do
		[ -s "$f" ] || { echo "missing: $f" >&2; miss=1; }
	done
	if [ "$miss" -ne 0 ]; then
		echo "  kernel + DTBs + extlinux : $0 image" >&2
		echo "  bootloaders              : ./build.sh SK" >&2
		echo "  rootfs                   : $0 rootfs, or ROOTTAR=" >&2
		exit 1
	fi
	echo "building $out"
	echo "  boot     $BOOTDIR (Image-$rel.gz, default label ${label:-?})"
	echo "  chain    $UB_VARIANT: $(basename "$r5"), tispl.bin, u-boot.img"
	echo "  rootfs   $roottar"
	BOOTSRC="$BOOTDIR" UBOUT="$UBOUT_SK" R5="$r5" \
	TISPL="$UBOUT_SK/a53/tispl.bin" UB="$UBOUT_SK/a53/u-boot.img" \
	KIMG_NAME="Image-$rel.gz" ROOTTAR="$roottar" \
		"$HERE/build-spare-sd.sh" "$out"
}

case "${1:-all}" in
fetch)  fetch ;;
shim)   fetch; shim ;;
dts)    fetch; dts ;;
config) fetch; shim; dts; config ;;
dtb)    dtb ;;
build)  shim; build ;;
stage)  stage ;;
deploy) deploy ;;
all)    fetch; shim; dts; config; dtb; build; deploy ;;
image)  fetch; shim; dts; config; dtb; build; stage ;;
rootfs) rootfs ;;
bootloader) bootloader ;;
sdimage) sdimage "${2:-}" ;;
card)   fetch; shim; dts; config; dtb; build; stage; rootfs; bootloader; sdimage "${2:-}" ;;
*) echo "Usage: $0 {fetch|shim|dts|config|dtb|build|stage|deploy|all|image|rootfs|bootloader|sdimage [OUT]|card}"; exit 1 ;;
esac
