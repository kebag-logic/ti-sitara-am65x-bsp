#!/bin/sh
# Check each board's /etc/tdm8/tdm8.env against what its readers accept.
# Usage: tools/check-tdm8-env.sh [FILE...]   (default: every tdm8.env in br2-external/board)
#
# The file is sourced at boot by S99usb_gadgets and tdm8-uac2.sh when a TDM8
# boot label runs the TDM8 gadget. A misspelled name is silently ignored there
# and a bad value stops the USB gadget, so both stop CI here instead.
#
# Stricter than the shell: a value is one unquoted word, or ${NAME:-} (the
# same name from the environment). Quotes and a trailing comment are refused.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

set -eu
cd "$(dirname "$0")/.."
OVERLAY=br2-external/board/common/rootfs-overlay
GADGET=$OVERLAY/usr/sbin/tdm8-uac2.sh
READERS="$GADGET $OVERLAY/etc/init.d/S99usb_gadgets"
KNOWN=$(grep -oh 'TDM8_[A-Z0-9_]*' $READERS | sort -u)

# The values tdm8-uac2.sh accepts, for the names it checks.
accepts() {
	name=$1 value=$2
	case "$name" in
	TDM8_ENABLE | TDM8_ECM | TDM8_CLK_SET_CUR | TDM8_SELF_POWERED | TDM8_NON_PREDEFINED_CHANNELS)
		pattern='yes|no' ;;
	TDM8_DIRECTION) pattern='duplex|capture|playback' ;;
	TDM8_FORMAT) pattern='S16_LE|S24_3LE|S32_LE' ;;
	TDM8_OUT_SYNC) pattern='async|adaptive' ;;
	TDM8_NET_FUNCTION) pattern='ecm|ncm|rndis' ;;
	TDM8_USB_PROFILE) pattern='|ios' ;;
	TDM8_RATE | TDM8_CHANNELS | TDM8_LATENCY_US | TDM8_WAIT_CARDS | TDM8_REQ_NUMBER | \
		TDM8_OUT_REQ_NUMBER | TDM8_FB_MAX | TDM8_LOOPBACK_CHANNELS | TDM8_CHANNEL_NAMES_LOOPBACK)
		pattern='[0-9]+' ;;
	# USB 2.0 allows 500 mA at most
	TDM8_MAX_POWER_MA) pattern='[0-9]{1,2}|[1-4][0-9]{2}|500' ;;
	# one of UAC2's 27 locations at least, none beyond them
	TDM8_OUT_CHMASK) pattern='|0x0*([1-7][0-9a-fA-F]{6}|[0-9a-fA-F]{1,6})' ;;
	TDM8_USB0_IP) pattern='|([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?' ;;
	TDM8_ECM_DEV_ADDR | TDM8_ECM_HOST_ADDR) pattern='|([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}' ;;
	*) return 0 ;;
	esac
	printf '%s\n' "$value" | grep -Eqx "$pattern" || {
		echo "$name=$value: tdm8-uac2.sh takes $pattern"
		return 1
	}
	if [ "$name" = TDM8_OUT_CHMASK ] && [ -n "$value" ] && [ "$((value))" = 0 ]; then
		echo "$name=$value: tdm8-uac2.sh takes a mask of one location at least"
		return 1
	fi
}

# NAME: the value the file being checked sets, else tdm8-uac2.sh's default.
setting() {
	printf '%s\n' "$settings" | sed -n "s/^$1=//p" | tail -n 1 | grep . ||
		sed -n "s/^$1=\\\${$1:-\\(.*\\)}\$/\\1/p" "$GADGET"
}

# tdm8-uac2.sh's loopback channels: board -> host only, beside a duplex
# stream of non-predefined channels, no more of them than TDM8_CHANNELS.
loopback_fits() {
	loop=$(setting TDM8_LOOPBACK_CHANNELS)
	[ "${loop:-0}" = 0 ] && return 0
	[ "$(setting TDM8_NON_PREDEFINED_CHANNELS)" = yes ] &&
		[ "$(setting TDM8_DIRECTION)" = duplex ] &&
		[ "$loop" -le "$(setting TDM8_CHANNELS)" ]
}

# FILE: every line is a comment, blank, or NAME=VALUE with a known NAME and a
# value its reader accepts.
check_file() {
	bad=0 n=0 settings=
	while IFS= read -r line || [ -n "$line" ]; do
		n=$((n + 1))
		case "$line" in '' | '#'*) continue ;; esac
		name=${line%%=*} value=${line#*=}
		if [ "$name" = "$line" ] || ! printf '%s\n' "$KNOWN" | grep -qx "$name"; then
			echo "$1:$n: not a setting tdm8-uac2.sh or S99usb_gadgets reads: $line" >&2
			bad=1
			continue
		fi
		[ "$value" = "\${$name:-}" ] && continue
		case "$value" in
		*[[:space:]\"\'\`\$\;\&\|\<\>\(\)]*)
			echo "$1:$n: not one unquoted word: $line" >&2
			bad=1
			continue
			;;
		esac
		settings="$settings
$line"
		msg=$(accepts "$name" "$value") || { echo "$1:$n: $msg" >&2; bad=1; }
	done <"$1"
	loopback_fits || {
		echo "$1: TDM8_LOOPBACK_CHANNELS needs TDM8_NON_PREDEFINED_CHANNELS=yes, TDM8_DIRECTION=duplex and no more than TDM8_CHANNELS" >&2
		bad=1
	}
	return "$bad"
}

[ "$#" -gt 0 ] || set -- $(git ls-files 'br2-external/board/*/tdm8.env')
[ "$#" -gt 0 ] || { echo "check-tdm8-env: no tdm8.env found" >&2; exit 1; }
status=0
for f in "$@"; do
	check_file "$f" || status=1
done
[ "$status" = 0 ] && echo "tdm8.env: OK ($# files)"
exit "$status"
