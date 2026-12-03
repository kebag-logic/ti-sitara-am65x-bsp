#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Build the guest's root disk from an image's root file system.
# Usage: fakeroot stage-root.sh {tar|ext4} SOURCE STAGING ROOT_DISK ETH_MAC USB_MAC
# SOURCE is a root file system tarball (tar) or an ext4 partition copy (ext4).
# It is unpacked into the empty directory STAGING, adapted by guest-profile.sh
# and written as the ext4 file ROOT_DISK. Run under one fakeroot session, so
# the image's owners and modes survive unpacking and mke2fs without privilege.
# SOURCE is only read. ETH_MAC and USB_MAC go to guest-profile.sh, which names
# the guest's NICs after them. Requirement VT-1 of docs/virtual-testing.md.

set -eu

here=$(cd "$(dirname "$0")" && pwd)
kind=$1
source=$2
staging=$3
disk=$4
eth_mac=$5
usb_mac=$6

case "$kind" in
tar) tar -xpf "$source" -C "$staging" ;;  # GNU tar detects gzip and xz by itself
ext4)
	# debugfs takes its command as one string, so a path with a space would split.
	case "$staging" in *[[:space:]]*) echo "stage-root: no spaces in $staging" >&2; exit 2 ;; esac
	debugfs -R "rdump / $staging" "$source" 2>/dev/null
	;;
*) echo "stage-root: unknown kind $kind" >&2; exit 2 ;;
esac
# debugfs reports a failed rdump only on stderr; an init proves the copy. It is
# usually an absolute symlink, which -e would resolve on the host, so -L too.
[ -e "$staging/sbin/init" ] || [ -L "$staging/sbin/init" ] ||
	{ echo "stage-root: no /sbin/init in $source" >&2; exit 1; }

sh "$here/guest-profile.sh" "$staging" "$eth_mac" "$usb_mac"

# The image's size plus a quarter and 256 MiB: the guest writes logs and
# journals, and the snapshot drive keeps every write out of this file anyway.
kib=$(du -sk "$staging" | cut -f1)
mke2fs -q -t ext4 -L vt-root -d "$staging" -F "$disk" "$((kib + kib / 4 + 262144))k"
