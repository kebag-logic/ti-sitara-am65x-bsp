#!/bin/sh
# Prepare the Buildroot target tree for boot and installed kernel modules.
# Usage: post-build.sh TARGET_DIR (called by Buildroot).
# Inputs: merged overlays and optional KL_MODDIR. Output: updated target files.

# Buildroot post-build for the BeagleBoard.org PocketBeagle 2: make the init
# scripts + gadget helpers executable, lock down /root/.ssh, and bake the
# cross-built kernel modules into the rootfs so the produced image needs no
# post-flash scp.
#
# The executables come from two overlays - board/common/rootfs-overlay (the
# board-independent TDM8/gadget scripts) and this board's own - but Buildroot
# has already merged both into TARGET_DIR by the time this runs.
set -e
TARGET_DIR="$1"
HERE=$(cd "$(dirname "$0")" && pwd)
BSP=$(cd "$HERE/../../.." && pwd)          # .../ti-sitara-am65x-bsp

for f in etc/init.d/S99usb_gadgets etc/init.d/S05growrootfs etc/init.d/S95avb etc/init.d/S99bootgood \
	etc/init.d/S04watchdog etc/init.d/S51cgroups etc/network/if-pre-up.d/avb-pause \
	etc/init.d/S06usb_gadgets \
	root/setup_gadgets.sh root/remove_usb.sh usr/sbin/tdm8-uac2.sh \
	usr/sbin/avb-gptp.sh usr/sbin/avb-irq.sh usr/sbin/avb-shaper.sh usr/sbin/avb-prio.sh usr/sbin/avb-cgroup.sh usr/sbin/avb-link.sh; do
	chmod 0755 "$TARGET_DIR/$f" 2>/dev/null || true
done
for f in etc/tdm8/tdm8.env etc/avb/avb.env etc/avb/flexptpd.conf etc/avb/uac2-milan.env; do
	chmod 0644 "$TARGET_DIR/$f" 2>/dev/null || true
done

# Overlay files that were renamed: Buildroot copies the overlay into target/
# but never deletes, so the old name would stay and run too.
rm -f "$TARGET_DIR/etc/init.d/S12watchdog"            # now S04watchdog

# The RAUC A/B card's data partition (issue #27): state that has to survive a
# slot switch lives there, the Milan saved-state journal among it. nofail: a
# single-slot card has no fourth partition, and /data is then a plain
# directory of the root file system.
mkdir -p "$TARGET_DIR/data"
if ! grep -q '[[:space:]]/data[[:space:]]' "$TARGET_DIR/etc/fstab"; then
	printf '/dev/mmcblk1p4\t/data\t\text4\tdefaults,noatime,nofail\t0\t2\n' >> "$TARGET_DIR/etc/fstab"
fi
# Saved state (the journal, a generated USB serial) is in /var/lib/milan, a
# link into the data partition that both slots share. Its writers create the target.
DATA_DIR=/data
mkdir -p "$TARGET_DIR/var/lib"
ln -sfn "$DATA_DIR/milan" "$TARGET_DIR/var/lib/milan"

# gPTP is flexptpd, started by S95avb (avb-gptp.sh) after the shaper, since
# changing the CPSW TX channels takes eth0 down. linuxptp is not in the image;
# should a configuration bring it back, its stock S65ptp4l and S66phc2sys
# (UDPv4, end-to-end: not gPTP) must not run, so they are removed.
rm -f "$TARGET_DIR/etc/init.d/S65ptp4l" "$TARGET_DIR/etc/init.d/S66phc2sys"

# The serial console's getty in the "sessions" cgroup (avb-cgroup.sh), so a
# console login runs on CPU 0 alone, as an ssh one does. Buildroot writes the
# "# GENERIC_SERIAL" line anew on each build, before this runs. Idempotent.
INITTAB="$TARGET_DIR/etc/inittab"
if [ -f "$INITTAB" ] && ! grep -q 'avb-cgroup.sh exec sessions /sbin/getty' "$INITTAB"; then
	sed -i -E 's~^([^#:]*::respawn:)(/sbin/getty .*# GENERIC_SERIAL)$~\1/usr/sbin/avb-cgroup.sh exec sessions \2~' "$INITTAB"
	if grep -q 'avb-cgroup.sh exec sessions /sbin/getty' "$INITTAB"; then
		echo "post-build: the serial console's getty starts in the sessions cgroup"
	else
		echo "post-build: no GENERIC_SERIAL getty in inittab, console logins are not confined" >&2
	fi
fi

# sshd StrictModes: key-based root login needs 0700 dir + 0600 authorized_keys
chmod 0700 "$TARGET_DIR/root/.ssh" 2>/dev/null || true
chmod 0600 "$TARGET_DIR/root/.ssh/authorized_keys" 2>/dev/null || true

# ssh password login, as well as keys. root is the only account, and OpenSSH's
# default "PermitRootLogin prohibit-password" refuses its password even though
# PasswordAuthentication defaults to yes, so both are set explicitly. The
# password is BR2_TARGET_GENERIC_ROOT_PASSWD. sshd takes the first value it
# reads, so each stock "#Keyword ..." line is turned into the active one in
# place rather than appending a second one after it. Idempotent.
SSHD_CONFIG="$TARGET_DIR/etc/ssh/sshd_config"
if [ -f "$SSHD_CONFIG" ]; then
	for kv in "PermitRootLogin yes" "PasswordAuthentication yes"; do
		k=${kv%% *}
		if grep -qE "^#?[[:space:]]*$k[[:space:]]" "$SSHD_CONFIG"; then
			sed -i -E "0,/^#?[[:space:]]*$k[[:space:]].*/s//$kv/" "$SSHD_CONFIG"
		else
			echo "$kv" >> "$SSHD_CONFIG"
		fi
		grep -q "^$kv\$" "$SSHD_CONFIG" || { echo "post-build: could not set '$kv'" >&2; exit 1; }
	done
	echo "post-build: sshd allows password login (PermitRootLogin yes, PasswordAuthentication yes)"
fi

# Kernel modules. KL_MODDIR is a <...>/lib/modules directory holding one or more
# <kernelrelease> trees produced by `make modules_install INSTALL_MOD_PATH=...`.
# Default: the PocketBeagle 2 TDM8 kernel's staging dir, so
# `build-tdm8-uac2-pb2.sh build` followed by a Buildroot `make` yields an image
# with the TDM8 stack already in it. Set KL_MODDIR=none to skip. Nothing fails
# if the directory is absent.
KL_MODDIR="${KL_MODDIR:-$BSP/.kstage-tdm8-pb2/lib/modules}"
if [ "$KL_MODDIR" != none ] && [ -d "$KL_MODDIR" ]; then
	for rel in "$KL_MODDIR"/*; do
		[ -d "$rel" ] || continue
		name=$(basename "$rel")
		mkdir -p "$TARGET_DIR/lib/modules/$name"
		cp -a "$rel"/. "$TARGET_DIR/lib/modules/$name/"
		# these point into the build host's kernel tree; dangling on target
		rm -f "$TARGET_DIR/lib/modules/$name/build" \
		      "$TARGET_DIR/lib/modules/$name/source"
		echo "post-build: installed kernel modules for $name"
	done
fi

# A public root filesystem contains no deployed host keys or access grants.
find "$TARGET_DIR/etc/ssh" -maxdepth 1 -name 'ssh_host_*' -exec rm -f {} +
rm -f "$TARGET_DIR/root/.ssh/authorized_keys"
sed -i '/^[[:space:]]*AuthorizedKeysFile[[:space:]]/d' "$SSHD_CONFIG"
printf '\nAuthorizedKeysFile /data/etc/ssh/authorized_keys\n' >> "$SSHD_CONFIG"
printf 'bosphorus\n' > "$TARGET_DIR/etc/hostname"
sed -i 's/^127\.0\.1\.1.*/127.0.1.1\tbosphorus/' "$TARGET_DIR/etc/hosts"
chmod 0755 "$TARGET_DIR/usr/sbin/bridge-provision.sh" "$TARGET_DIR/etc/init.d/S00hostname" \
    "$TARGET_DIR/etc/init.d/S02provision"
python3 "$BSP/tools/version.py" stamp --target "$TARGET_DIR"

# Development-only package files have no role on the runtime image.
find "$TARGET_DIR/usr" -type f \( -name '*-gdb.py' -o -name '*.a' -o -name '*.la' \) -exec rm -f {} +
rm -rf "$TARGET_DIR/usr/include" "$TARGET_DIR/usr/share/doc" \
    "$TARGET_DIR/usr/share/man" "$TARGET_DIR/usr/share/info" \
    "$TARGET_DIR/usr/lib/pkgconfig" "$TARGET_DIR/usr/share/pkgconfig"
