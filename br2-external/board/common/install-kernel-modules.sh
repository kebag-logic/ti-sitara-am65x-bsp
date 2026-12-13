#!/bin/sh
# Copy staged kernel modules into a Buildroot target tree.
# Usage: install-kernel-modules.sh TARGET_DIR MODDIR KERNEL_TREE
#   MODDIR       a <...>/lib/modules directory from `make modules_install`,
#                or "none" to install nothing
#   KERNEL_TREE  the kernel source tree the modules were built from
# Environment: KL_MODDIR_OPTIONAL=1 turns a missing or stale MODDIR into a
# warning and installs whatever is there, the behaviour before these checks.
#
# The kernel is built outside Buildroot, so nothing orders the two builds: a
# root file system made before the kernel's `build` phase would ship without
# the TDM8 and gadget modules, and one made after a kernel rebuild without
# its modules_install would ship the previous modules.
set -e
TARGET_DIR="$1"
MODDIR="$2"
KERNEL_TREE="$3"

# <problem>: stop the build, or only warn under KL_MODDIR_OPTIONAL=1
fail() {
	if [ "${KL_MODDIR_OPTIONAL:-0}" = 1 ]; then
		echo "post-build: warning: $1 (KL_MODDIR_OPTIONAL=1)" >&2
		return 0
	fi
	echo "post-build: $1" >&2
	echo "  build the kernel first (its build phase stages the modules), set KL_MODDIR," >&2
	echo "  or KL_MODDIR_OPTIONAL=1 for an image without kernel modules" >&2
	exit 1
}

# The release the kernel tree is configured for, if any: the tree is shared
# between boards, so it only says something about MODDIR when the names match.
tree_release() {
	cat "$KERNEL_TREE/include/config/kernel.release" 2>/dev/null || true
}

# A kernel image newer than the modules of its own release means the kernel
# was rebuilt and its modules were not staged again.
check_fresh() {
	rel=$(tree_release)
	image="$KERNEL_TREE/arch/arm64/boot/Image.gz"
	[ -n "$rel" ] && [ -d "$MODDIR/$rel" ] && [ -f "$image" ] || return 0
	[ "$MODDIR/$rel/modules.dep" -nt "$image" ] ||
		fail "STALE kernel modules: $MODDIR/$rel is older than $image"
}

[ "$MODDIR" != none ] || exit 0
if ! ls "$MODDIR"/*/modules.dep >/dev/null 2>&1; then
	fail "NO staged kernel modules in $MODDIR"
	exit 0
fi
check_fresh

for rel in "$MODDIR"/*; do
	[ -d "$rel" ] || continue
	name=$(basename "$rel")
	mkdir -p "$TARGET_DIR/lib/modules/$name"
	cp -a "$rel"/. "$TARGET_DIR/lib/modules/$name/"
	# these point into the build host's kernel tree; dangling on target
	rm -f "$TARGET_DIR/lib/modules/$name/build" \
	      "$TARGET_DIR/lib/modules/$name/source"
	echo "post-build: installed kernel modules for $name"
done
