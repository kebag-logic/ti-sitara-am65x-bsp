#!/bin/sh
# Prepare the Buildroot target tree for boot and installed kernel modules.
# Usage: post-build.sh TARGET_DIR (called by Buildroot).
# Inputs: merged overlays and optional KL_MODDIR. Output: updated target files.

# Buildroot post-build for the TI SK-AM62B-P1. The SK runs the PocketBeagle 2's
# bridge image (ti_sk_am62b_avb_defconfig): this runs the PocketBeagle 2's
# post-build, which does everything the image needs, then changes the few
# settings in which the SK differs, each checked:
#
#   /etc/avb/avb.env       AVB_IDENTIFY_BUTTON: SW5, the PMIC's push button
#                          (tps65219-pwrbutton), for the PB2's USER gpio-key
#   /etc/rauc/system.conf  compatible: an SK bundle never installs on a PB2,
#                          nor a PB2 bundle on an SK
#
# and adds the headphone jack, which the PocketBeagle 2 does not have
# (docs/integrator/bring-up-sk-am62b.md):
#
#   /etc/avb/avb.env       AVB_JACK_PCM, the codec's playback PCM, and
#                          AVB_JACK_SETUP, its mixer set once (sk-jack-mixer.sh)
#   /etc/avb/uac2-milan.env  TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2: the SK model's
#                          cluster names have the jack's two after the 32
#                          inputs', which no USB channel takes
#
# The kernel modules default to the SK kernel's staging directory,
# .kstage-tdm8-sk (build-tdm8-uac2-sk.sh build). KL_MODDIR=none skips them.
set -e
TARGET_DIR="$1"
HERE=$(cd "$(dirname "$0")" && pwd)
BSP=$(cd "$HERE/../../.." && pwd)          # .../ti-sitara-am65x-bsp

KL_MODDIR="${KL_MODDIR:-$BSP/.kstage-tdm8-sk/lib/modules}" \
	"$HERE/../bb-pocketbeagle2/post-build.sh" "$@"

# <file> <key> <value>: set key=value in place, and fail if it did not take
set_key() {
	[ -f "$TARGET_DIR/$1" ] || { echo "post-build: no /$1" >&2; exit 1; }
	sed -i "s|^$2=.*|$2=$3|" "$TARGET_DIR/$1"
	grep -qx "$2=$3" "$TARGET_DIR/$1" || { echo "post-build: could not set $2=$3 in /$1" >&2; exit 1; }
	echo "post-build: /$1 $2=$3"
}

# <file> <key> <value>: a key the PocketBeagle 2's file does not have, appended
add_key() {
	[ -f "$TARGET_DIR/$1" ] || { echo "post-build: no /$1" >&2; exit 1; }
	if ! grep -q "^$2=" "$TARGET_DIR/$1"; then
		printf '%s=%s\n' "$2" "$3" >> "$TARGET_DIR/$1"
	fi
	set_key "$@"
}

set_key etc/avb/avb.env AVB_IDENTIFY_BUTTON tps65219-pwrbutton
set_key etc/rauc/system.conf compatible sk-am62b-p1-am62x
add_key etc/avb/avb.env AVB_JACK_PCM hw:CARD=AM62xSKEVM,DEV=0
add_key etc/avb/avb.env AVB_JACK_SETUP /usr/sbin/sk-jack-mixer.sh
add_key etc/avb/uac2-milan.env TDM8_CHANNEL_NAMES_EXTRA_INPUTS 2
