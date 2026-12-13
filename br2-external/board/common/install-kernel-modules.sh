#!/bin/sh
# Copy staged kernel modules into a Buildroot target tree.
# Usage: install-kernel-modules.sh TARGET_DIR DEFAULT_MODDIR
# Environment:
#   KL_MODDIR       a <...>/lib/modules directory from `make modules_install`
#                   (default DEFAULT_MODDIR), or "none" to install nothing
#   KL_KERNEL_TREE  the kernel tree the modules come from
#                   (default $KSRC, then <bsp>/linux)
#   KL_MODDIR_OPTIONAL=1 turns a missing or stale MODDIR into a warning.
#
# The releases it installs are listed beside the target tree (Buildroot's
# output directory), so a rerun removes them and no other: Buildroot packages
# may own other releases under lib/modules.
#
# The kernel is built outside Buildroot, so nothing orders the two builds: a
# root file system made before the kernel's `build` phase would ship without
# the TDM8 and gadget modules, and one made after a kernel rebuild without
# its modules_install would ship the previous modules.
set -e
TARGET_DIR="${1:?usage: install-kernel-modules.sh TARGET_DIR DEFAULT_MODDIR}"
MODDIR="${KL_MODDIR:-$2}"
BSP=$(cd "$(dirname "$0")/../../.." && pwd)
KERNEL_TREE="${KL_KERNEL_TREE:-${KSRC:-$BSP/linux}}"
INSTALLED="${TARGET_DIR%/}/../.installed-kernel-modules"

# Stop the build on $1, or only warn under KL_MODDIR_OPTIONAL=1.
stop_or_warn() {
	if [ "${KL_MODDIR_OPTIONAL:-0}" = 1 ]; then
		echo "post-build: warning: $1 (KL_MODDIR_OPTIONAL=1)" >&2
		return 0
	fi
	echo "post-build: $1" >&2
	echo "  $2" >&2
	exit 1
}

# modules_install rewrites modules.order every time, with or without depmod.
# Older than the kernel image of the same release means the kernel was rebuilt
# and its modules were not staged again. The tree is shared between boards, so
# it only says something about MODDIR when the release names match.
check_fresh() {
	rel=$(cat "$KERNEL_TREE/include/config/kernel.release" 2>/dev/null || true)
	image="$KERNEL_TREE/arch/arm64/boot/Image.gz"
	[ -n "$rel" ] && [ -d "$MODDIR/$rel" ] && [ -f "$image" ] || return 0
	[ "$MODDIR/$rel/modules.order" -nt "$image" ] ||
		stop_or_warn "STALE kernel modules: $MODDIR/$rel is older than $image" \
			"stage them again (the kernel's build phase), set KL_KERNEL_TREE if the kernel was built in another tree, or KL_MODDIR_OPTIONAL=1 if a copy reset the file dates"
}

# A rerun on the same target tree starts from none of the modules this script
# installed, so a release or a module no longer staged does not stay behind.
remove_installed() {
	[ -f "$INSTALLED" ] || return 0
	while read -r name; do
		case "$name" in '' | . | .. | */*) continue ;; esac
		rm -rf "$TARGET_DIR/lib/modules/$name"
	done <"$INSTALLED"
	rm -f "$INSTALLED"
}

[ -d "$TARGET_DIR" ] || { echo "post-build: no target directory $TARGET_DIR" >&2; exit 1; }
remove_installed
[ "$MODDIR" != none ] || exit 0
if ! ls "$MODDIR"/*/modules.order >/dev/null 2>&1; then
	stop_or_warn "NO staged kernel modules in $MODDIR" \
		"build the kernel first (its build phase stages them), set KL_MODDIR, or KL_MODDIR=none"
	exit 0
fi
check_fresh

for rel in "$MODDIR"/*; do
	[ -d "$rel" ] || continue
	name=${rel##*/}
	dst="$TARGET_DIR/lib/modules/$name"
	rm -rf "$dst"
	echo "$name" >>"$INSTALLED"
	mkdir -p "$dst"
	cp -a "$rel"/. "$dst"/
	# these point into the build host's kernel tree; dangling on target
	rm -f "$dst/build" "$dst/source"
	echo "post-build: installed kernel modules for $name"
done
