#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of the early USB gadget (S06usb_gadgets, S99usb_gadgets early),
# on copies of both scripts whose absolute paths point into a tree of their
# own, with tdm8-uac2.sh, avb-irq.sh, setup_gadgets.sh and remove_usb.sh
# faked:
#   - with the AVB gadget (avb.env's profile, the interface present),
#     S06usb_gadgets start brings it up once and pins, and marks it; the
#     boot's S99usb_gadgets start then does nothing and clears the mark, so the
#     gadget is never made twice; a later start makes it again, and stop
#     takes it down;
#   - a failed gadget-up in early leaves no mark, and S99usb_gadgets start
#     tries again;
#   - without the AVB gadget (no interface, the TDM8 labels), early does
#     nothing and start keeps its usual TDM8 or plain gadget.
#
# usage: test-usb-gadgets-early.sh [repository root]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=${1:-$HERE/../..}
S99=$ROOT/br2-external/board/common/rootfs-overlay/etc/init.d/S99usb_gadgets
S06=$ROOT/br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S06usb_gadgets
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
mkdir -p "$T/etc/init.d" "$T/etc/avb" "$T/etc/tdm8" "$T/usr/sbin" "$T/run" "$T/root" "$T/sys/class/net"

for s in "$S99" "$S06"; do
	sed -e "s|/etc/|$T/etc/|g" -e "s|/usr/sbin/|$T/usr/sbin/|g" -e "s|/run/|$T/run/|g" \
		-e "s|/root/|$T/root/|g" -e "s|/sys/class/net/|$T/sys/class/net/|g" \
		"$s" > "$T/etc/init.d/$(basename "$s")"
done
for f in usr/sbin/tdm8-uac2.sh usr/sbin/avb-irq.sh root/setup_gadgets.sh root/remove_usb.sh; do
	printf '#!/bin/sh\necho "%s $*${TDM8_ENV:+ env=$TDM8_ENV}" >> %s/log\n' "$(basename "$f")" "$T" > "$T/$f"
done
# a failing gadget-up while $T/fail exists
printf '[ -e %s/fail ] && exit 1\nexit 0\n' "$T" >> "$T/usr/sbin/tdm8-uac2.sh"
chmod +x "$T/etc/init.d/"* "$T/usr/sbin/"* "$T/root/"*
echo "TDM8_ENABLE=yes" > "$T/etc/tdm8/tdm8.env"
: > "$T/etc/avb/uac2-milan.env"
printf 'AVB_INTERFACE=eth0\nAVB_GADGET_ENV=%s/etc/avb/uac2-milan.env\n' "$T" > "$T/etc/avb/avb.env"

rc=0
ok()  { echo "PASS $*"; }
bad() { echo "FAIL $*"; sed 's/^/    log: /' "$T/log"; rc=1; }
run() { sh "$T/etc/init.d/$1" "$2" > "$T/out" 2>&1; }
n() { grep -c -e "$1" "$T/log"; }
GUP="^tdm8-uac2.sh gadget-up env=$T/etc/avb/uac2-milan.env\$"

# the AVB gadget
mkdir -p "$T/sys/class/net/eth0"
: > "$T/log"; rm -f "$T/fail"
run S06usb_gadgets start; r=$?
if [ "$r" -eq 0 ] && [ "$(n "$GUP")" = 1 ] && [ "$(n '^avb-irq.sh pin$')" = 1 ] && [ -e "$T/run/usb_gadgets.early" ]; then
	ok "S06 start: the AVB gadget up once, pinned, marked"
else bad "S06 start: exit $r"; fi
: > "$T/log"
run S99usb_gadgets start; r=$?
if [ "$r" -eq 0 ] && [ ! -s "$T/log" ] && [ ! -e "$T/run/usb_gadgets.early" ] && grep -q 'since S06usb_gadgets' "$T/out"; then
	ok "S99 start after S06: the gadget left as it is, the mark cleared"
else bad "S99 start after S06: exit $r, touched the gadget"; fi
: > "$T/log"
run S99usb_gadgets start; r=$?
if [ "$r" -eq 0 ] && [ "$(n "$GUP")" = 1 ] && [ "$(n '^avb-irq.sh pin$')" = 1 ]; then
	ok "a later S99 start: the gadget made again, as before"
else bad "a later S99 start: exit $r"; fi
: > "$T/log"
run S06usb_gadgets stop; r1=$?
run S99usb_gadgets stop; r=$?
if [ "$r1" -eq 0 ] && [ "$r" -eq 0 ] && [ "$(cat "$T/log")" = "tdm8-uac2.sh gadget-down env=$T/etc/avb/uac2-milan.env" ]; then
	ok "stop: S06 nothing, S99 the gadget down"
else bad "stop: exit $r1/$r"; fi

# a failing gadget in early
: > "$T/log"; touch "$T/fail"
run S06usb_gadgets start; r=$?
rm -f "$T/fail"
if [ "$r" -ne 0 ] && [ ! -e "$T/run/usb_gadgets.early" ] && [ "$(n '^avb-irq.sh pin$')" = 0 ]; then
	ok "S06 start, gadget-up failing: exit $r, no mark, no pin"
else bad "S06 start, gadget-up failing: exit $r"; fi
: > "$T/log"
run S99usb_gadgets start; r=$?
if [ "$r" -eq 0 ] && [ "$(n "$GUP")" = 1 ] && [ "$(n '^avb-irq.sh pin$')" = 1 ]; then
	ok "S99 start after a failed early: the gadget made at its usual place"
else bad "S99 start after a failed early: exit $r"; fi

# no AVB interface: the TDM8 labels
rmdir "$T/sys/class/net/eth0"
: > "$T/log"
run S06usb_gadgets start; r=$?
if [ "$r" -eq 0 ] && [ ! -s "$T/log" ] && [ ! -e "$T/run/usb_gadgets.early" ]; then
	ok "S06 start without the AVB interface: nothing done"
else bad "S06 start without the AVB interface: exit $r"; fi
: > "$T/log"
run S99usb_gadgets start; r=$?
sleep 0.2 # the bridge is started in the background
if [ "$r" -eq 0 ] && [ "$(n '^tdm8-uac2.sh gadget-up$')" = 1 ] && [ "$(n '^tdm8-uac2.sh bridge-up$')" = 1 ]; then
	ok "S99 start without the AVB interface: the TDM8 gadget and bridge, as before"
else bad "S99 start without the AVB interface: exit $r"; fi
echo "TDM8_ENABLE=no" > "$T/etc/tdm8/tdm8.env"
: > "$T/log"
run S99usb_gadgets start; r=$?
if [ "$r" -eq 0 ] && [ "$(cat "$T/log")" = "setup_gadgets.sh " ]; then
	ok "S99 start, TDM8 off: the plain gadget, as before"
else bad "S99 start, TDM8 off: exit $r"; fi
exit "$rc"
