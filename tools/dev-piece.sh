#!/bin/bash
# SPDX-License-Identifier: MIT
# Usage: make dev-PIECE BOARD=pb2|sk|myir. See docs/developer/build-one-piece.md.
set -euo pipefail
die() { echo "dev: $*" >&2; exit 2; }
case ${BOARD:-} in pb2|sk|myir) ;; *) die "set BOARD=pb2, sk or myir" ;; esac
board=$BOARD
unset BOARD KSRC
root=$PWD
. "$root/boards/${board}.conf"
piece=${1#*-}
# The existing config phase can read a live machine. Disable that probe even
# when the developer has wildcard SSH aliases or a proxy configured.
configure() (
	if [[ -e linux/.dev-profile ]]; then
		grep -Fxq "$DEV_ROOT" linux/.dev-profile || die "use separate kernel checkouts for MYIR and the shared image"
	fi
	ssh() { return 1; }
	export -f ssh
	BOARD=offline.invalid "$script" config
	echo "$DEV_ROOT" > linux/.dev-profile
)
script=./$DEV_SCRIPT
dt=$DEV_DTB.dtb
out=${BR_OUT:-$root/../buildroot-dev-${DEV_ROOT%_defconfig}}
target=$out/target
base=br2-external/board
jobs=${JOBS:-$(nproc)}
check_profile() {
	grep -Fxq "BR2_DEFCONFIG=\"$root/br2-external/configs/$DEV_ROOT\"" "$out/.config" ||
		die "BR_OUT belongs to another configuration or checkout"
}
safe_path() {
	[[ $1 =~ ^[a-zA-Z0-9_][a-zA-Z0-9._+/-]*$ && $1 != *..* && $1 != */./* ]] || die "bad relative path: $1"
}
case $piece in
config|kernel|dtb|module)
	KSRC=$root/linux
	CROSS=${CROSS_COMPILE:-aarch64-linux-gnu-}
	. res/kernel-build-stamps.sh
	if [[ $1 == deploy-* && $board != myir || $piece == module ]]; then
		[[ -f linux/.dev-profile ]] && grep -Fxq "$DEV_ROOT" linux/.dev-profile || die "build this profile first"
	fi
	if [[ $piece == module ]]; then
		safe_path "${MODULE:?set MODULE to a kernel-relative .ko path}"
		[[ $MODULE == */*.ko && -s linux/Module.symvers ]] || die "need a .ko path and a completed dev-kernel build"
	fi
	;;
milan|flexptpd)
	[[ $board != myir ]] || die "MYIR has no Milan or flexptpd profile"
	if [[ $piece == milan ]]; then PKG=milan-bridge; else PKG=flexptp-gptp; fi
	;;
pkg)
	[[ ${PKG:-} =~ ^[a-z0-9][a-z0-9+_.-]*$ ]] || die "set PKG to a Buildroot package name"
	case $PKG in milan-bridge|flexptp-gptp)
		[[ $board != myir ]] || die "package not enabled on MYIR"
		[[ $1 == dev-* ]] || die "use deploy-milan or deploy-flexptpd" ;;
	esac
	;;
overlay)
	safe_path "${FILE:?set FILE relative to rootfs-overlay}"
	src=$base/$DEV_OVERLAY/rootfs-overlay/$FILE
	if [[ ! -f $src && $board == sk ]]; then
		src=$base/$(tools/board-conf.sh pb2 DEV_OVERLAY)/rootfs-overlay/$FILE
	fi
	[[ -f $src ]] || src=$base/common/rootfs-overlay/$FILE
	[[ -f $src && ! -L $src ]] || die "missing overlay file: $FILE"
	head -1 "$src" | grep -q '^#!.*sh' || die "select an overlay shell script"
	sh -n "$src"
	;;
esac

if [[ $1 == dev-* ]]; then
	case $piece in
	config) configure ;;
	kernel|dtb|module)
		if [[ $board == myir && $piece != module ]]; then
			[[ -s ${BASE_DTB:-} ]] || die "supply the MYIR vendor blob with BASE_DTB=..."
			[[ $piece != dtb ]] || exec "$script" dtb
		fi
		if [[ ! -s linux/.config || ! -e linux/.dev-profile ]]; then
			[[ $piece != module ]] || die "run dev-kernel first"
			configure
		fi
		grep -Fxq "$DEV_ROOT" linux/.dev-profile || die "use separate kernel checkouts for MYIR and the shared image"
		if [[ $piece == kernel ]]; then
			[[ $board == myir ]] || "$script" dts
			"$script" dtb
			# The release build phase reapplies the patch series. Leave
			# edits to already patched driver sources in place here.
			. scripts/lib/board-build.sh
			JOBS=$jobs
			if [[ $board == sk ]]; then stage=$(tools/board-conf.sh pb2 STAGE_DIR); else stage=$(tools/board-conf.sh "$board" STAGE_DIR); fi
			[[ $stage == .kstage* && $stage != */* ]] || die "invalid kernel stage"
			STAGE=$root/$stage
			kernel_build
		elif [[ $piece == module ]]; then
			# A direct in-tree .ko target replaces modules.order with a single
			# entry. That loses symbols supplied by other modules at modpost.
			# Build just this object, then link against the full module list.
			stem=${MODULE%.ko}
			grep -Fxq "$stem.o" linux/modules.order || die "module not enabled in the last kernel build"
			M -j"$jobs" "$stem.o" "$stem.mod"
			touch linux/modules.order
			# Keep -o on the top-level make (it is lost across recursion).
			M -j"$jobs" --no-print-directory -o modules.order modules
			[[ -s linux/$MODULE ]] || die "module not produced"
		else
			"$script" dts
			M -j"$jobs" "ti/$dt"
			cp "linux/arch/arm64/boot/dts/ti/$dt" "$DTB_DIR/"
			sh res/tdm8-pb2/check-ethcap-dtb.sh "$DTB_DIR/$dt" "$DEV_PHY"
		fi
		;;
	pkg|milan|flexptpd)
		br=(make -C "${BR_SRC:-../buildroot}" "O=$out" "BR2_EXTERNAL=$root/br2-external" "BR2_JLEVEL=${BR2_JLEVEL:-$jobs}")
		[[ -f $out/.config ]] || "${br[@]}" "$DEV_ROOT"
		check_profile
		# Buildroot takes the "before" file list at configure time.
		# A plain -rebuild leaves an empty install manifest on a warm tree.
		"${br[@]}" "$PKG-reconfigure"
		echo "$target"
		;;
	overlay) echo "$src -> /$FILE" ;;
	esac
	exit
fi

case $piece in pkg|milan|flexptpd) check_profile ;; esac
[[ ${HOST:-} =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]] || die "set HOST to a root SSH alias"
# Pack only named files. The remote shell reads its program from the command
# argument, leaving stdin for tar. Single-quote it for the login shell.
remote() {
	local code
	code=$(cat tools/dev-remote.sh)
	for value; do [[ $value =~ ^[a-zA-Z0-9_./+-]*$ ]] || die "unsafe argument"; done
	ssh -T "$HOST" "sh -ec '${code//\'/\'\\\'\'}' dev $DEV_ID $piece $*"
}
case $piece in
kernel|dtb|slot)
	if [[ $board == myir ]]; then
		[[ $piece == kernel && ${EXTLINUX:-} == yes ]] || die "MYIR only supports deploy-kernel EXTLINUX=yes on the legacy card"
		[[ -f linux/.dev-profile ]] && grep -Fxq "$DEV_ROOT" linux/.dev-profile || die "build this profile first"
		ssh -T "$HOST" "grep -Fxq 'compatible=$DEV_ID' /etc/rauc/system.conf && test ! -e /run/board" ||
			die "cannot confirm MYIR identity"
		exec env BOARD="$HOST" "$script" deploy
	fi
	if [[ $piece == slot ]]; then remote </dev/null; exit; fi
	sh res/tdm8-pb2/check-ethcap-dtb.sh "$DTB_DIR/$dt" "$DEV_PHY"
	args=(-C "$root/$DTB_DIR" "$dt")
	if [[ $piece == kernel ]]; then
		rel=$(cat linux/include/config/kernel.release)
		stage=$(tools/board-conf.sh pb2 STAGE_DIR)
		[[ -f $stage/lib/modules/$rel/modules.order && $stage/lib/modules/$rel/modules.order -nt linux/arch/arm64/boot/Image.gz ]] ||
			die "build dev-kernel first"
		args+=(-C "$KSRC/arch/arm64/boot" Image.gz -C "$root/$stage/lib/modules" "$rel")
		# modules_install leaves the compression suffix out of modules.order.
		compression=$(awk '
			/^CONFIG_MODULE_COMPRESS_ALL=y$/  { compress = 1 }
			/^CONFIG_MODULE_COMPRESS_GZIP=y$/ { suffix = "gz" }
			/^CONFIG_MODULE_COMPRESS_XZ=y$/   { suffix = "xz" }
			/^CONFIG_MODULE_COMPRESS_ZSTD=y$/ { suffix = "zst" }
			END { if (compress) print suffix }
		' "$KSRC/include/config/auto.conf")
		# Keep this last. The receiver checks it before replacing the module tree.
		args+=(-C "$KSRC/include/config" kernel.release)
	fi
	tar --owner=0 --group=0 --exclude=build --exclude=source -cf - "${args[@]}" | remote "$dt" "${rel:-}" "${compression:-}"
	exit ;;
module)
	rel=$(cat linux/include/config/kernel.release)
	src=linux/$MODULE
	FILE=lib/modules/$rel/kernel/$MODULE ;;
overlay) ;;
pkg)
	safe_path "${FILE:?set FILE relative to the Buildroot target tree}"
	grep -Fxq "$PKG,./$FILE" "$out"/build/"$PKG"*/.files-list.txt || die "file not installed by $PKG"
	src=$target/$FILE ;;
milan)
	if [[ $board == sk ]]; then target=$target/usr/share/board/$DEV_ID; fi
	files=(usr/sbin/milan-ctrld usr/sbin/milan-mediad usr/sbin/milan-dp) ;;
flexptpd) files=(usr/sbin/flexptpd usr/bin/flexptpd-status) ;;
esac
if [[ $piece == module || $piece == overlay || $piece == pkg ]]; then
	[[ -f $src && ! -L $src ]] || die "missing regular file: $src"
	tar --owner=0 --group=0 -C "$(dirname "$src")" -cf - "$(basename "$src")" | remote "$FILE"
else
	for file in "${files[@]}"; do [[ -s $target/$file ]] || die "missing $target/$file"; done
	tar --owner=0 --group=0 -C "$target" -cf - "${files[@]}" | remote "${files[@]}"
fi
