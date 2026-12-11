#!/bin/bash
# Clone firmware, bootloader, kernel and Buildroot sources for local builds.
# Usage: fetch.sh (no arguments).
# Inputs: git, network access and free destination directories.
# Outputs: local source clones; versions and locations are assigned below.

#set -x
# Most of the documentation is found here:
# https://software-dl.ti.com/processor-sdk-linux/esd/AM62X/latest/exports/docs/linux/Foundational_Components/U-Boot/BG-Build-K3.html
# https://docs.u-boot.org/en/stable/board/ti/k3.html

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

LNX_FW_REPO=git://git.ti.com/processor-firmware/ti-linux-firmware.git
OPTEE_REPO=https://github.com/OP-TEE/optee_os/
UBOOT_PB_REPO=https://openbeagle.org/beagleboard/u-boot.git
TFA_REPO=https://review.trustedfirmware.org/TF-A/trusted-firmware-a.git
K3_IMG_GEN_REPO=https://git.ti.com/git/k3-image-gen/k3-image-gen.git
LINUX_REPO= https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
BUILDROOT_REPO=https://gitlab.com/buildroot.org/buildroot.git
SNAGBOOT_REPO=https://github.com/bootlin/snagboot.git


LNX_FW_PATH=${SCRIPT_DIR}/ti-linux-firmware/
OPTEE_PATH=${SCRIPT_DIR}/optee_os
UBOOT_PB_PATH=${SCRIPT_DIR}/u-boot-pb
TFA_PATH=${SCRIPT_DIR}/trusted-firmware-a/
K3_IMG_GEN_PATH=
LINUX_PATH=
SNAGBOOT_PATH=
BUILDROOT_PATH=${SCRIPT_DIR}/../buildroot   # sibling of ti-bsp; build with BR2_EXTERNAL=../ti-sitara-am65x-bsp/br2-external

git clone $LNX_FW_REPO $LNX_FW_PATH
git clone $OPTEE_REPO $OPTEE_PATH
git clone $UBOOT_PB_REPO -b v2025.04-rc4-pocketbeagle2 $UBOOT_PB_PATH
git clone $TFA_REPO $TFA_PATH
git clone $K3_IMG_GEN_REPO $K3_IMG_GEN_PATH
git clone $LINUX_REPO $LINUX_PATH
git clone $SNAGBOOT_REPO $SNAGBOOT_PATH
# Buildroot at the pinned revision (buildroot.pin), not a branch head: the
# release tag then names the exact Buildroot its images are built from.
. "$SCRIPT_DIR/buildroot.pin"
git clone -b "$BUILDROOT_BRANCH" "$BUILDROOT_REPO" "$BUILDROOT_PATH" &&
	git -C "$BUILDROOT_PATH" checkout --detach "$BUILDROOT_REV"
