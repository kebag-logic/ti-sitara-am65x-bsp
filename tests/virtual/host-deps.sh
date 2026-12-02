#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Check the host tools the virtual smoke set runs; install the missing ones.
# Usage: host-deps.sh [--install]
# Without --install it only lists what is missing, and exits 1 if anything is.
# --install adds the missing packages with apt-get (through sudo when not
# root), so it suits Debian and Ubuntu hosts such as the CI runner. A host
# that already has every tool is never changed.
# unsquashfs, needed only for RAUC bundles, is reported but never required.
# Requirements VT-1 and VT-7 of docs/virtual-testing.md.

set -eu

install=no
case "${1:-}" in
"") ;;
--install) install=yes ;;
*) echo "usage: $0 [--install]" >&2; exit 2 ;;
esac

# tool:Debian package. QEMU's -netdev dgram, which the frame ports use, needs 7.2 or later.
# bash and timeout run shell-functions.sh, which reads the image's service scripts.
tools="qemu-system-aarch64:qemu-system-arm fakeroot:fakeroot debugfs:e2fsprogs
mke2fs:e2fsprogs mcopy:mtools mdir:mtools mtype:mtools sfdisk:fdisk curl:curl
sha256sum:coreutils timeout:coreutils bash:bash python3:python3"

path=$PATH:/usr/sbin:/sbin  # debugfs, mke2fs and sfdisk live there on Debian
missing=
for pair in $tools; do
	PATH=$path command -v "${pair%%:*}" >/dev/null 2>&1 || missing="$missing $pair"
done
PATH=$path command -v unsquashfs >/dev/null 2>&1 ||
	echo "host-deps: no unsquashfs: RAUC bundles need squashfs-tools or UNSQUASHFS=<Buildroot>/output/host/bin/unsquashfs"

if [ -n "$missing" ]; then
	echo "host-deps: missing:$missing"
	[ "$install" = yes ] || exit 1
	packages=$(for pair in $missing; do echo "${pair#*:}"; done | sort -u)
	sudo=
	[ "$(id -u)" = 0 ] || sudo="sudo -n"
	$sudo apt-get update -q
	# shellcheck disable=SC2086  # one word per package
	$sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends $packages
fi

if ! qemu-system-aarch64 -machine none -netdev help | grep -qw dgram; then
	echo "host-deps: $(qemu-system-aarch64 --version | head -n 1) has no -netdev dgram (QEMU 7.2 or later)" >&2
	exit 1
fi
echo "host-deps: every tool is present ($(qemu-system-aarch64 --version | head -n 1))"
