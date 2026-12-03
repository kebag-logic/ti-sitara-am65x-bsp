#!/bin/bash
# Copy the MYIR bootloader chain to an already mounted boot partition.
# Usage: BOOT_MOUNT=/path/to/mount deploy_sd.sh.
# Inputs: built MYIR bootloaders and a writable BOOT_MOUNT.
# Output: u-boot.img, tiboot3.bin and tispl.bin replaced at that mount.

: "${BOOT_MOUNT:?set the mounted boot partition}"

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

UBOOT_PATH=${SCRIPT_DIR}/u-boot-official
TIBOOT3_BIN_PATH=${UBOOT_PATH}/out_myir/r5/tiboot3-am62x-gp-myc-am62x.bin
TISPL_BIN_PATH=${UBOOT_PATH}/out_myir/a53/tispl.bin_unsigned
UBOOT_BIN_PATH=${UBOOT_PATH}/out_myir/a53/u-boot.img

#mount /dev/sda1 ${BOOT_MOUNT}

#cp uImage  ${BOOT_MOUNT}
cp "$UBOOT_BIN_PATH" "$BOOT_MOUNT/"
cp "$TIBOOT3_BIN_PATH" "$BOOT_MOUNT/tiboot3.bin"
cp "$TISPL_BIN_PATH" "$BOOT_MOUNT/tispl.bin"
