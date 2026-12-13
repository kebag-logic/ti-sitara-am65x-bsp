#!/bin/sh
# Prepare the Buildroot target tree for boot and installed kernel modules.
# Usage: post-build.sh TARGET_DIR (called by Buildroot).
# Inputs: merged overlays and staged kernel modules (KL_MODDIR). Output: updated target files.

# Buildroot post-build: make the init scripts + gadget/ssh helpers executable,
# lock down /root/.ssh, and bake the cross-built kernel modules into the rootfs
# so the produced image needs no post-flash scp.
set -e
TARGET_DIR="$1"
HERE=$(cd "$(dirname "$0")" && pwd)
BSP=$(cd "$HERE/../../.." && pwd)          # .../ti-sitara-am65x-bsp

# drop the stale audio-only gadget init (superseded by the composite S99usb_gadgets); target/ is incremental so overlay deletion alone won't remove it
rm -f "$TARGET_DIR/etc/init.d/S50uac2gadget"
for f in etc/init.d/S95avb etc/init.d/S99bootgood etc/init.d/S99usb_gadgets \
	root/setup_gadgets.sh root/remove_usb.sh usr/sbin/setup-uac2-gadget.sh \
	usr/sbin/tdm8-uac2.sh; do
	chmod 0755 "$TARGET_DIR/$f" 2>/dev/null || true
done
chmod 0644 "$TARGET_DIR/etc/tdm8/tdm8.env" 2>/dev/null || true

# sshd StrictModes: key-based root login needs 0700 dir + 0600 authorized_keys
chmod 0700 "$TARGET_DIR/root/.ssh" 2>/dev/null || true
chmod 0600 "$TARGET_DIR/root/.ssh/authorized_keys" 2>/dev/null || true

# Kernel modules: the TDM8 kernel's (build-tdm8-uac2.sh build), or the plain
# kernel's with KL_MODDIR=$BSP/.kstage/lib/modules. KL_MODDIR=none skips them;
# see board/common/install-kernel-modules.sh for KL_MODDIR_OPTIONAL.
KL_MODDIR="${KL_MODDIR:-$BSP/.kstage-tdm8/lib/modules}"
sh "$HERE/../common/install-kernel-modules.sh" "$TARGET_DIR" "$KL_MODDIR" "$BSP/linux"
