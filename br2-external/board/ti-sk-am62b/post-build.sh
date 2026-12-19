#!/bin/sh
# Make the TI SK-AM62B-P1's board data in the PocketBeagle 2 image.
# Usage: post-build.sh TARGET_DIR (called by Buildroot, after
# board/bb-pocketbeagle2/post-build.sh: bb_pocketbeagle2_avb_defconfig lists both).
# Inputs: the finished target tree. Output: TARGET_DIR/usr/share/board/sk-am62b.

# The SK runs the PocketBeagle 2's image: the same kernel, root file system and
# binaries. What differs is board data, and /usr/sbin/board-detect.sh mounts
# the SK's over the image's files when the device tree says ti,am625-sk. This
# makes it from the PocketBeagle 2's own files, each change checked:
#
#   /etc/avb/avb.env         no AVB_IDENTIFY_BUTTON: the SK has no identify
#                            key (SW5 is the power button; milan-bridge.sh
#                            gives the LED alone there); AVB_JACK_PCM, the codec's playback PCM, and
#                            AVB_JACK_SETUP, its mixer set once (sk-jack-mixer.sh),
#                            for the headphone jack the PB2 does not have;
#                            UBOOT_ENV_MIGRATE=bootdelay:2:0, for S99bootgood:
#                            a card made before 4.0.4 boots with no autoboot wait
#   /etc/avb/uac2-milan.env  TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2 and
#                            TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS=1: the SK model's
#                            cluster names have the jack's two outputs among
#                            the inputs' and its microphone among the outputs',
#                            which no USB channel takes (as the stream-port
#                            loopback's two on every stream port, the PB2's
#                            TDM8_CHANNEL_NAMES_PORT_EXTRA=2)
#   /etc/tdm8/tdm8.env       the SK's TDM8 trees (board-data/etc/tdm8/tdm8.env)
#   /etc/inittab             the console's getty on ttyS2, the SK's main_uart0
#                            (the PB2's is ttyS3)
#   /etc/milan/entity.conf   the SK entity model (milan-linux/config/sk-am62b,
#   and the milan daemons    the jack's clusters), built by the milan-bridge
#   that embed it            package (BR2_PACKAGE_MILAN_BRIDGE_BOARD_PROFILES)
#
# A file left the same as the image's is dropped, so the tree holds only what
# the SK changes. See docs/integrator/porting-sk-am62b.md.
set -e
TARGET_DIR="$1"
HERE=$(cd "$(dirname "$0")" && pwd)
BOARD=usr/share/board/sk-am62b
D="$TARGET_DIR/$BOARD"

# <file>: the image's file, as the start of the board's
board_copy() {
	[ -f "$TARGET_DIR/$1" ] || { echo "post-build: no /$1" >&2; exit 1; }
	mkdir -p "$D/$(dirname "$1")"
	cp -p "$TARGET_DIR/$1" "$D/$1"
}

# <file> <key> <value>: set key=value in the board's file, and fail if it did
# not take
set_key() {
	sed -i "s|^$2=.*|$2=$3|" "$D/$1"
	grep -qx "$2=$3" "$D/$1" || { echo "post-build: could not set $2=$3 in $BOARD/$1" >&2; exit 1; }
	echo "post-build: sk-am62b /$1 $2=$3"
}

# <file> <key>: drop the key from the board's file, and fail if it stays
del_key() {
	sed -i "/^$2=/d" "$D/$1"
	! grep -q "^$2=" "$D/$1" || { echo "post-build: could not drop $2 from $BOARD/$1" >&2; exit 1; }
	echo "post-build: sk-am62b /$1 no $2"
}

# <file> <key> <value>: a key the PocketBeagle 2's file does not have
add_key() {
	grep -q "^$2=" "$D/$1" || printf '%s=%s\n' "$2" "$3" >> "$D/$1"
	set_key "$@"
}

board_copy etc/avb/avb.env
del_key etc/avb/avb.env AVB_IDENTIFY_BUTTON
add_key etc/avb/avb.env AVB_JACK_PCM hw:CARD=AM62xSKEVM,DEV=0
add_key etc/avb/avb.env AVB_JACK_SETUP /usr/sbin/sk-jack-mixer.sh
add_key etc/avb/avb.env UBOOT_ENV_MIGRATE bootdelay:2:0
[ -x "$TARGET_DIR/usr/sbin/sk-jack-mixer.sh" ] || { echo "post-build: no /usr/sbin/sk-jack-mixer.sh" >&2; exit 1; }

board_copy etc/avb/uac2-milan.env
add_key etc/avb/uac2-milan.env TDM8_CHANNEL_NAMES_EXTRA_INPUTS 2
add_key etc/avb/uac2-milan.env TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS 1

install -D -m 0644 "$HERE/board-data/etc/tdm8/tdm8.env" "$D/etc/tdm8/tdm8.env"

# the image's getty line, which post-build of the PB2 has already put in the
# sessions cgroup, on the SK's port: the one line that changes
board_copy etc/inittab
sed -i '/# GENERIC_SERIAL$/s/ttyS3/ttyS2/g' "$D/etc/inittab"
if [ "$(diff "$TARGET_DIR/etc/inittab" "$D/etc/inittab" | grep -c '^>')" != 1 ] ||
   ! grep -q '^ttyS2::respawn:.*/sbin/getty .* ttyS2 .*# GENERIC_SERIAL$' "$D/etc/inittab"; then
	echo "post-build: the image's inittab has no ttyS3 getty line to move to ttyS2" >&2
	exit 1
fi
echo "post-build: sk-am62b /etc/inittab getty on ttyS2"

# the SK entity model, from the milan-bridge package
grep -qx 'entity_model_id=0x024B4C534B000104' "$D/etc/milan/entity.conf" 2>/dev/null || {
	echo "post-build: no SK entity model in $BOARD/etc/milan (BR2_PACKAGE_MILAN_BRIDGE_BOARD_PROFILES)" >&2
	exit 1
}

# keep only what differs from the image, and only files that replace one
for f in $(cd "$D" && find . -type f | sort); do
	f=${f#./}
	[ -f "$TARGET_DIR/$f" ] || { echo "post-build: $BOARD/$f replaces no /$f" >&2; exit 1; }
	if cmp -s "$D/$f" "$TARGET_DIR/$f"; then
		rm -f "$D/$f"
	else
		echo "post-build: sk-am62b replaces /$f"
	fi
done
find "$D" -type d -empty -delete
# milan-ctrld carries the AEM image: the SK's must be its own
[ -f "$D/usr/sbin/milan-ctrld" ] || {
	echo "post-build: the SK milan-ctrld is the PB2's: no SK entity model in it" >&2
	exit 1
}
