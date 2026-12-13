#!/bin/bash
# Build the R5/A53 bootloader chain for the selected board.
# Usage: build.sh [PB2|SK|MYIR]; another or absent argument selects MYIR.
# Inputs: fetched source trees and ARM cross-compilers on PATH.
# Outputs: bootloader binaries below each selected U-Boot output directory.
# VERBOSE=1 traces every command.

set -euo pipefail
if [ "${VERBOSE:-0}" = 1 ]; then
	set -x
fi
# Most of the documentation is found here:
# https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components/U-Boot/BG-Build-K3.html
# https://docs.u-boot.org/en/stable/board/ti/k3.html

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

# The dates the loaders carry (U-Boot's version string, the FIT and binman's
# certificates) are this commit's.
. "$SCRIPT_DIR/res/build-date.sh"

# override for a differently named 32-bit Arm toolchain, e.g. CC32=arm-linux-gnueabihf-
CC32=${CC32:-arm-none-linux-gnueabihf-}
CC64=${CC64:-aarch64-linux-gnu-}

LNX_FW_PATH=${SCRIPT_DIR}/ti-linux-firmware/
OPTEE_PATH=${SCRIPT_DIR}/optee_os
UBOOT_DIR=${SCRIPT_DIR}/u-boot-official
UBOOT_DIR_PB=${SCRIPT_DIR}/u-boot-pb
TFA_PATH=${SCRIPT_DIR}/trusted-firmware-a/

# This is for hte TARGET BOARD https://docs.u-boot.org/en/stable/board/ti/k3.html#building-tispl-bin
TFA_BOARD=lite
OPTEE_PLATFORM=k3-am62x


PB2_A53_CONFIG=am6232_pocketbeagle2_a53_defconfig
PB2_R5_DFU_CONFIG="am6232_pocketbeagle2_r5_defconfig am62x_r5_usbdfu.config"
PB2_R5_CONFIG=am6232_pocketbeagle2_r5_defconfig

# TI AM625 Starter Kit (SK-AM62B / SK-AM62B-P1). U-Boot calls the SK "evm";
# its control DTB is ti/k3-am625-sk, and binman symlinks tiboot3.bin to the
# HS-FS image, which is the silicon the SK-AM62B-P1 ships with. The SK boots
# the PocketBeagle 2's chain: these defconfigs from the PocketBeagle 2's tree
# (u-boot-pb, which carries them untouched), with TF-A, OP-TEE and the TI
# firmware at the commits of its pinned loaders (res/uboot/loaders.pin).
SK_AM62B_A53_CONFIG=am62x_evm_a53_defconfig
SK_AM62B_R5_DFU_CONFIG="am62x_evm_r5_defconfig am62x_r5_usbdfu.config"
SK_AM62B_R5_CONFIG=am62x_evm_r5_defconfig

MYIR_AM6254_A53_CONFIG=myc_am62x_a53_defconfig
MYIR_AM6254_R5_DFU_CONFIG="myc_am62x_r5_defconfig am62x_r5_usbdfu.config"
MYIR_AM6254_R5_CONFIG=myc_am62x_r5_defconfig

# Below the default values
DEFAULT_OUT_FOLDER="myir"

# Which U-Boot tree this board builds from. PocketBeagle 2 is the odd one out:
# its support lives in BeagleBoard's fork (u-boot-pb, cloned by fetch.sh), so
# am6232_pocketbeagle2_*_defconfig does not exist in u-boot-official at all.
# Everything below the case statement uses UBOOT_SRC, not UBOOT_DIR.
UBOOT_SRC=$UBOOT_DIR

DEFAULT_A53_CONFIG=$MYIR_AM6254_A53_CONFIG
DEFAULT_R5_DFU_CONFIG=$MYIR_AM6254_R5_DFU_CONFIG
DEFAULT_R5_CONFIG=$MYIR_AM6254_R5_CONFIG

BL31_PATH=$TFA_PATH/build/k3/$TFA_BOARD/release/bl31.bin
TEE_PATH=$OPTEE_PATH/out/arm-plat-k3/core/tee-raw.bin

echo "Starting building/image creator"
BUILD_BOARD=""
case ${1:-} in
	'PB2')
		BUILD_BOARD=PB2
		DEFAULT_OUT_FOLDER="bp2"
		UBOOT_SRC=$UBOOT_DIR_PB
		# HS-FS board: binman builds tiboot3-am62x-hs-fs-evm.bin (symlinked
		# to tiboot3.bin) plus the HS-SE one, and no GP image. Verify what
		# comes out with res/uboot/check-bootloader.sh - see README.silcons.
		[ -d "$UBOOT_DIR_PB" ] || {
			echo "PB2 needs BeagleBoard's U-Boot fork at $UBOOT_DIR_PB" >&2
			echo "run ./fetch.sh first (clones it at v2025.04-rc4-pocketbeagle2)" >&2
			exit 1
		}

		DEFAULT_A53_CONFIG=$PB2_A53_CONFIG
		DEFAULT_R5_DFU_CONFIG=$PB2_R5_DFU_CONFIG
		DEFAULT_R5_CONFIG=$PB2_R5_CONFIG
		# The PB2 release cards carry the loaders res/sdcard/pb2-loaders.sha256
		# pins, built before TF-A was pinned at v2.16.0 without EARLY_CONSOLE.
		# What this builds differs from them, and build-tdm8-uac2-pb2.sh bootdir
		# refuses it: a PB2 loader rebuild needs a new pin list, and a PB2 boot
		# test of the new loaders, before it reaches a card.
		echo "build.sh: PB2 loaders built here are not the ones res/sdcard/pb2-loaders.sha256 pins (TF-A $(git -C "$TFA_PATH" describe --tags 2>/dev/null || echo '?'))" >&2
		;;
	'SK'|'SK-AM62B'|'SK-AM62B-P1')
		BUILD_BOARD=SK
		DEFAULT_OUT_FOLDER="sk"
		# the PocketBeagle 2's U-Boot tree, the same bootloader source
		UBOOT_SRC=$UBOOT_DIR_PB
		[ -d "$UBOOT_DIR_PB" ] || {
			echo "SK builds from BeagleBoard's U-Boot fork at $UBOOT_DIR_PB, as PB2" >&2
			echo "run ./fetch.sh first (clones it at v2025.04-rc4-pocketbeagle2)" >&2
			exit 1
		}
		# TF-A, OP-TEE and the TI firmware at the commits of the PocketBeagle
		# 2's pinned loaders: fetch.sh's worktrees in loaders-src/, so the
		# trees above stay at their own pins for the other boards
		TFA_PATH=${SCRIPT_DIR}/loaders-src/trusted-firmware-a/
		OPTEE_PATH=${SCRIPT_DIR}/loaders-src/optee_os
		LNX_FW_PATH=${SCRIPT_DIR}/loaders-src/ti-linux-firmware/
		BL31_PATH=$TFA_PATH/build/k3/$TFA_BOARD/release/bl31.bin
		TEE_PATH=$OPTEE_PATH/out/arm-plat-k3/core/tee-raw.bin

		DEFAULT_A53_CONFIG=$SK_AM62B_A53_CONFIG
		DEFAULT_R5_DFU_CONFIG=$SK_AM62B_R5_DFU_CONFIG
		DEFAULT_R5_CONFIG=$SK_AM62B_R5_CONFIG
		;;
	'MYIR')
		;;
	*)
	echo "No board given (PB2, SK or MYIR), choosing default MYIR"
	;;
esac

# Each board's bootloaders are built inside the tree it builds from.
UB_R5_PATH=${UBOOT_SRC}/out_${DEFAULT_OUT_FOLDER}/r5
UB_A53_PATH=${UBOOT_SRC}/out_${DEFAULT_OUT_FOLDER}/a53

echo "Going to build the ${DEFAULT_OUT_FOLDER}"

# Every tree must be a real checkout before anything runs, so a missing one is
# named here rather than by the first make that fails in it.
nosrc=""
for d in "$TFA_PATH" "$UBOOT_SRC" "$OPTEE_PATH"; do
	[ -f "$d/Makefile" ] || nosrc="$nosrc $d"
done
[ -d "$LNX_FW_PATH/ti-sysfw" ] || nosrc="$nosrc $LNX_FW_PATH"
if [ -n "$nosrc" ]; then
	set +x
	echo "build.sh: no source tree at:$nosrc" >&2
	echo "  run ./fetch.sh (u-boot-official: mainline v2026.04; MYIR needs its local branch)" >&2
	exit 1
fi

# SK: the same sources as the PocketBeagle 2's pinned loaders, or nothing.
# Only each tree's commit is checked: the fix scripts below edit u-boot-pb.
if [ "$BUILD_BOARD" = SK ]; then
	. "$SCRIPT_DIR/res/uboot/loaders.pin"
	off=""
	for p in "$UBOOT_SRC=$UBOOT_PB_REV" "$TFA_PATH=$TFA_REV" \
	         "$OPTEE_PATH=$OPTEE_REV" "$LNX_FW_PATH=$TI_FW_REV"; do
		d=${p%=*}
		have=$(git -C "$d" rev-parse HEAD 2>/dev/null || true)
		[ "$have" = "${p##*=}" ] || off="$off
  $d is at ${have:-no commit}, the pin is ${p##*=}"
	done
	if [ -n "$off" ]; then
		set +x
		echo "build.sh: SK builds from the PocketBeagle 2 loaders' sources (res/uboot/loaders.pin):$off" >&2
		echo "  ./fetch.sh makes loaders-src/ at those commits; check u-boot-pb out at its pin" >&2
		exit 1
	fi
fi

# OpenSSL 4 removed the ENGINE API, which U-Boot's host tools still call
# (lib/rsa/rsa-sign.c, up to at least v2026.04): mkimage and dumpimage fail
# to link with "undefined reference to ENGINE_*". U-Boot takes its OpenSSL
# flags from pkg-config, so point it at an OpenSSL 3 (Arch: openssl-3).
if pkg-config --atleast-version=4 libcrypto 2>/dev/null; then
	ossl3=""
	for d in /usr/lib/openssl-3/pkgconfig /usr/lib64/openssl-3/pkgconfig; do
		[ -f "$d/libcrypto.pc" ] && { ossl3=$d; break; }
	done
	if [ -z "$ossl3" ]; then
		set +x
		echo "build.sh: OpenSSL $(pkg-config --modversion libcrypto) has no ENGINE API;" >&2
		echo "  U-Boot's tools need OpenSSL 3: install it (Arch: pacman -S openssl-3)" >&2
		echo "  or set PKG_CONFIG_PATH to its pkgconfig directory" >&2
		exit 1
	fi
	export PKG_CONFIG_PATH="$ossl3${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
fi

# TF-A and OP-TEE rebuild their version objects only when a source changes:
# a tree built before keeps that build's date.
if [ -e "$BL31_PATH" ] || [ -e "$TEE_PATH" ]; then
	reused_trees=yes
else
	reused_trees=no
fi

cd "$TFA_PATH"
#Prepare the A53 to be woken-up
# No EARLY_CONSOLE=1: since v2.14 it makes bl31_main call
# plat_setup_early_console(), which the TI K3 port does not define, and the
# link fails. K3 registers its UART in early platform setup anyway.
# This is the TF-A release's, so it holds for every board, the PocketBeagle 2
# too: see the PB2 case above for its pinned loaders.
make CROSS_COMPILE=$CC64 ARCH=aarch64 PLAT=k3 SPD=opteed TARGET_BOARD=$TFA_BOARD LOG_LEVEL=50

# U-Boot's vendored pylibfdt does not build with SWIG >= 4.3 (Arch ships 4.5.x),
# and binman needs it to assemble tiboot3.bin / tispl.bin. Idempotent no-op once
# applied, or on an older swig. See res/uboot/fix-pylibfdt-swig.sh.
${SCRIPT_DIR}/res/uboot/fix-pylibfdt-swig.sh "$UBOOT_SRC"

# binman <= v2025.04 imports pkg_resources, which setuptools 81 removed. Only
# u-boot-pb (PocketBeagle 2) is that old; a no-op on u-boot-official.
# See res/uboot/fix-binman-pkg-resources.sh.
${SCRIPT_DIR}/res/uboot/fix-binman-pkg-resources.sh "$UBOOT_SRC"

# binman dates its TI certificates from now() and draws a random serial; on
# u-boot-pb (PB2, SK) both follow SOURCE_DATE_EPOCH instead.
# See res/uboot/fix-binman-cert-date.sh.
pins_cert_dates() { [ "$UBOOT_SRC" = "$UBOOT_DIR_PB" ]; }
if pins_cert_dates; then
	${SCRIPT_DIR}/res/uboot/fix-binman-cert-date.sh "$UBOOT_SRC"
fi

# SK-AM62B: mainline am62x_evm sets no kernel_comp_addr_r/kernel_comp_size,
# so booti refuses the gzipped Image of every extlinux label (err=-14).
if [ "$DEFAULT_OUT_FOLDER" = sk ]; then
	${SCRIPT_DIR}/res/uboot/fix-pb2-kernel-comp.sh "$UBOOT_SRC" "$UBOOT_SRC/board/ti/am62x/am62x.env"
fi

# PocketBeagle 2 only. All three are no-ops on any other tree, but run them
# just for PB2 so a MYIR/SK build cannot be surprised by them.
if [ "$BUILD_BOARD" = PB2 ]; then
	# The A53 SPL's console pinmux group has no bootph-*, so fdtgrep drops it
	# and the SPL prints into an unmuxed UART: boot goes silent right after
	# "Entry point address = 0x80080000".
	${SCRIPT_DIR}/res/uboot/fix-pb2-uart6-bootph.sh "$UBOOT_SRC"

	# Without kernel_comp_addr_r / kernel_comp_size, booti refuses a gzipped
	# Image and every extlinux label fails with err=-14.
	${SCRIPT_DIR}/res/uboot/fix-pb2-kernel-comp.sh "$UBOOT_SRC"

	# The board splits its boot log across two UARTs - R5/TF-A/OP-TEE on
	# main_uart0 (P1.30/P1.32), A53 U-Boot and Linux on main_uart6 (JST-SH).
	# Default to putting the A53 stages on main_uart0 too, so the whole log
	# lands on one wire; PB2_CONSOLE_ON_P1=off keeps the stock split.
	${SCRIPT_DIR}/res/uboot/pb2-console-on-p1.sh "${PB2_CONSOLE_ON_P1:-on}" "$UBOOT_SRC"

	# A persistent, redundant environment on the microSD, which RAUC's A/B
	# bootchooser keeps its state in (issue #27); PB2_AB_ENV=off keeps the
	# stock CONFIG_ENV_IS_NOWHERE.
	${SCRIPT_DIR}/res/uboot/pb2-ab-env.sh "${PB2_AB_ENV:-on}" "$UBOOT_SRC"
fi

# SK only: the PocketBeagle 2's A/B environment and RTI0 watchdog on the SK's
# own defconfig and U-Boot device tree, and its bootmeths order and
# kernel_comp_* in the SK's environment. The console needs nothing: R5, TF-A,
# OP-TEE, U-Boot and Linux all use main_uart0 (the XDS110 USB port) already.
# SK_AB_ENV=off removes it.
if [ "$BUILD_BOARD" = SK ]; then
	${SCRIPT_DIR}/res/uboot/pb2-ab-env.sh "${SK_AB_ENV:-on}" "$UBOOT_SRC" sk
fi

cd "$UBOOT_SRC"
#Prepare the R5 Wakeup Domain processor
make ARCH=arm CROSS_COMPILE=$CC32 ${DEFAULT_R5_CONFIG} O=${UB_R5_PATH} -j$(nproc) V=1
make ARCH=arm CROSS_COMPILE=$CC32 O=${UB_R5_PATH} BINMAN_INDIRS=${LNX_FW_PATH} -j$(nproc) -j$(nproc)


cd "$OPTEE_PATH"
make CROSS_COMPILE=$CC32 CROSS_COMPILE64=$CC64 CFG_ARM64_core=y ${OPTEE_EXTRA_ARGS:-} \
	      PLATFORM=$OPTEE_PLATFORM -j$(nproc)
#
##build A53 uboot
cd "$UBOOT_SRC"
make ARCH=arm CROSS_COMPILE=$CC64 $DEFAULT_A53_CONFIG O=$UB_A53_PATH
make ARCH=arm CROSS_COMPILE=$CC64 BINMAN_INDIRS=$LNX_FW_PATH  O=$UB_A53_PATH \
	       BL31=$BL31_PATH TEE=$TEE_PATH -j$(nproc)

# SK: U-Boot's built-in environment as text, which the factory card's stored
# copy is made from (res/sdcard/sk-factory-env.txt, build-tdm8-uac2-sk.sh)
if [ "$BUILD_BOARD" = SK ]; then
	make ARCH=arm CROSS_COMPILE=$CC64 O=$UB_A53_PATH u-boot-initial-env
fi

##mkimage -A arm64 -O linux -T kernel -C none -a 0x80008000 -e 0x80008000 -n "Linux kernel" -d linux/arch/arm/boot/Image uImage
#mkimage -r -f fitImage.its fitimage #-k $UBOOT_PATH/arch/arm/mach-k3/keys -K $UBOOT_PATH/build/$ARMV8/dts/dt.dtb fitImage

# binman runs with missing blobs allowed, so a make that succeeds can still
# leave out an image: check the artifacts before claiming success.
missing=""
ls ${UB_R5_PATH}/tiboot3*.bin >/dev/null 2>&1 || missing="$missing tiboot3*.bin"
[ -s "${UB_A53_PATH}/tispl.bin" ]   || missing="$missing tispl.bin"
[ -s "${UB_A53_PATH}/u-boot.img" ]  || missing="$missing u-boot.img"
if [ -n "$missing" ]; then
	set +x
	echo "" >&2
	echo "build.sh: BUILD INCOMPLETE for ${DEFAULT_OUT_FOLDER} - missing:$missing" >&2
	echo "  Search the output above for binman's 'missing' warnings." >&2
	exit 1
fi
set +x
echo ""
echo "build.sh: ${DEFAULT_OUT_FOLDER} bootloaders built"
echo "  R5  : ${UB_R5_PATH}"
echo "  A53 : ${UB_A53_PATH}"
echo "  verify: ./res/uboot/check-bootloader.sh $(dirname ${UB_R5_PATH})"
openssl_can_date_certs() {
	case "$(openssl req -help 2>&1 || true)" in
	*-not_before*) ;;
	*) false ;;
	esac
}
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
	echo "  note: no git commit date, so the loaders carry the build time"
elif pins_cert_dates && ! openssl_can_date_certs; then
	echo "  note: openssl has no 'req -not_before' (OpenSSL 3.4 and later have it),"
	echo "  so the certificates carry the build time and the loaders differ on every build"
fi
if [ "$reused_trees" = yes ]; then
	echo "  note: TF-A and OP-TEE were built in these trees before and keep that build's"
	echo "  date: compare loaders built from fresh trees (docs/build/reproducible-build.md)"
fi
