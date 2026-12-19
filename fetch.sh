#!/bin/bash
# Clone firmware, bootloader and Buildroot sources for local builds.
# Usage: fetch.sh (no arguments). Run again at will: a tree that is already
# there is left alone, so a local branch (the MYIR U-Boot port) is never touched.
# Inputs: git, network access.
# Outputs: source clones next to this script, Buildroot one level up.
#
# The kernel is not cloned here: ./linux is a submodule, and the
# build-*-kernel / build-tdm8-* scripts clone it at KVER (v7.3) when empty.

#set -x
# Most of the documentation is found here:
# https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components/U-Boot/BG-Build-K3.html
# https://docs.u-boot.org/en/stable/board/ti/k3.html

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

LNX_FW_REPO=https://github.com/TexasInstruments/ti-linux-firmware.git
OPTEE_REPO=https://github.com/OP-TEE/optee_os/
UBOOT_REPO=https://git.u-boot-project.org/u-boot/u-boot.git
UBOOT_TAG=v2026.04
UBOOT_PB_REPO=https://openbeagle.org/beagleboard/u-boot.git
UBOOT_PB_BRANCH=v2025.04-rc4-pocketbeagle2
TFA_REPO=https://review.trustedfirmware.org/TF-A/trusted-firmware-a.git
TFA_TAG=v2.16.0     # the K3 bl31 build.sh makes is checked against this release
K3_IMG_GEN_REPO=https://git.ti.com/git/k3-image-gen/k3-image-gen.git
SNAGBOOT_REPO=https://github.com/bootlin/snagboot.git

LNX_FW_PATH=${SCRIPT_DIR}/ti-linux-firmware
OPTEE_PATH=${SCRIPT_DIR}/optee_os
UBOOT_PATH=${SCRIPT_DIR}/u-boot-official
UBOOT_PB_PATH=${SCRIPT_DIR}/u-boot-pb
TFA_PATH=${SCRIPT_DIR}/trusted-firmware-a
K3_IMG_GEN_PATH=${SCRIPT_DIR}/k3-image-gen
SNAGBOOT_PATH=${SCRIPT_DIR}/snagboot
LOADERS_SRC=${SCRIPT_DIR}/loaders-src        # ./build.sh SK, see res/uboot/loaders.pin
BUILDROOT_PATH=${SCRIPT_DIR}/../buildroot   # sibling of ti-bsp; build with BR2_EXTERNAL=../ti-sitara-am65x-bsp/br2-external

failed=""

# clone DIR git-clone-args...: skip a DIR that is already a checkout; refuse
# one that exists but is not, without deleting anything in it.
clone() {
	local dir=$1; shift
	if [ -e "$dir/.git" ]; then
		echo "fetch.sh: $dir exists, left as it is"
		return 0
	fi
	if [ -e "$dir" ] && [ -n "$(ls -A "$dir")" ]; then
		echo "fetch.sh: $dir exists but is not a git checkout; move it away and rerun" >&2
		failed="$failed $dir"
		return 1
	fi
	git clone "$@" "$dir" || { failed="$failed $dir"; return 1; }
}

# pin DIR TAG: warn when a checkout is not at its pinned tag, as one left as it
# is may be; nothing is checked out, build.sh builds whatever is there
pin() {
	local at
	[ -e "$1/.git" ] || return 0
	at=$(git -C "$1" describe --tags 2>/dev/null)
	if [ "$at" != "$2" ]; then
		echo "fetch.sh: warning: $1 is at ${at:-an untagged commit}, not the pinned $2" >&2
	fi
}

clone "$LNX_FW_PATH" "$LNX_FW_REPO"
clone "$OPTEE_PATH" "$OPTEE_REPO"
# Mainline U-Boot: SK-AM62B (am62x_evm_*) builds from it as is; the MYIR board
# port is a local branch on top of the same tag (docs/build/uboot.md).
clone "$UBOOT_PATH" --depth 1 -b "$UBOOT_TAG" "$UBOOT_REPO"
pin "$UBOOT_PATH" "$UBOOT_TAG"
# PocketBeagle 2's U-Boot: BeagleBoard's fork, not in mainline at this tag.
clone "$UBOOT_PB_PATH" -b "$UBOOT_PB_BRANCH" "$UBOOT_PB_REPO"
clone "$TFA_PATH" -b "$TFA_TAG" "$TFA_REPO"
pin "$TFA_PATH" "$TFA_TAG"
clone "$K3_IMG_GEN_PATH" "$K3_IMG_GEN_REPO"
clone "$SNAGBOOT_PATH" "$SNAGBOOT_REPO"
# The sources of the PocketBeagle 2's pinned loaders (res/uboot/loaders.pin),
# which ./build.sh SK builds the SK-AM62B-P1's loaders from: worktrees of the
# three clones above at those commits, in loaders-src/, so that the clones
# keep their own pins for the other boards. U-Boot is u-boot-pb itself.
. "$SCRIPT_DIR/res/uboot/loaders.pin"
# worktree DIR REPO REV: an existing DIR is left as it is, with a warning when
# it is not at REV
worktree() {
	if [ -e "$1/.git" ]; then
		if [ "$(git -C "$1" rev-parse HEAD)" != "$3" ]; then
			echo "fetch.sh: warning: $1 is not at the pinned $3" >&2
		fi
		return 0
	fi
	if ! { [ -e "$2/.git" ] && git -C "$2" worktree add --detach "$1" "$3"; }; then
		failed="$failed $1@$3"
	fi
}
worktree "$LOADERS_SRC/trusted-firmware-a" "$TFA_PATH" "$TFA_REV"
worktree "$LOADERS_SRC/optee_os" "$OPTEE_PATH" "$OPTEE_REV"
worktree "$LOADERS_SRC/ti-linux-firmware" "$LNX_FW_PATH" "$TI_FW_REV"
if [ -e "$UBOOT_PB_PATH/.git" ] && [ "$(git -C "$UBOOT_PB_PATH" rev-parse HEAD)" != "$UBOOT_PB_REV" ]; then
	echo "fetch.sh: warning: $UBOOT_PB_PATH is not at $UBOOT_PB_REV, which ./build.sh SK needs" >&2
fi
# Buildroot at the pinned revision (buildroot.pin), not a branch head: the
# release tag then names the exact Buildroot its images are built from.
. "$SCRIPT_DIR/buildroot.pin"
if [ -e "$BUILDROOT_PATH/.git" ]; then
	echo "fetch.sh: $BUILDROOT_PATH exists, left as it is (pin: $BUILDROOT_REV)"
	if [ "$(git -C "$BUILDROOT_PATH" rev-parse HEAD)" != \
	     "$(git -C "$BUILDROOT_PATH" rev-parse -q --verify "$BUILDROOT_REV^{commit}")" ]; then
		echo "fetch.sh: warning: $BUILDROOT_PATH is not at the pinned $BUILDROOT_REV" >&2
	fi
# clone() names the path in $failed itself when the clone fails
elif clone "$BUILDROOT_PATH" -b "$BUILDROOT_BRANCH" "$BUILDROOT_REPO"; then
	git -C "$BUILDROOT_PATH" checkout --detach "$BUILDROOT_REV" ||
		failed="$failed $BUILDROOT_PATH@$BUILDROOT_REV"
fi

if [ -n "$failed" ]; then
	echo "fetch.sh: not fetched:$failed" >&2
	exit 1
fi
echo "fetch.sh: all sources in place"
