#!/bin/sh
# Check each board's /etc/tdm8/tdm8.env against what its readers accept.
# Usage: tools/check-tdm8-env.sh [FILE...]   (default: every tdm8.env in br2-external/board)
#
# The file is sourced at boot by S99usb_gadgets and tdm8-uac2.sh. A misspelled
# name is silently ignored there and a bad value stops the USB gadget, so both
# stop CI here instead.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

set -eu
cd "$(dirname "$0")/.."
OVERLAY=br2-external/board/common/rootfs-overlay
READERS="$OVERLAY/usr/sbin/tdm8-uac2.sh $OVERLAY/etc/init.d/S99usb_gadgets"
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
	TDM8_RATE | TDM8_CHANNELS | TDM8_LATENCY_US | TDM8_WAIT_CARDS | TDM8_REQ_NUMBER | \
		TDM8_OUT_REQ_NUMBER | TDM8_FB_MAX | TDM8_MAX_POWER_MA | TDM8_LOOPBACK_CHANNELS)
		pattern='[0-9]+' ;;
	TDM8_USB0_IP) pattern='|([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?' ;;
	TDM8_ECM_DEV_ADDR | TDM8_ECM_HOST_ADDR) pattern='|([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}' ;;
	*) return 0 ;;
	esac
	printf '%s\n' "$value" | grep -Eqx "$pattern" || {
		echo "$name=$value: tdm8-uac2.sh takes $pattern"
		return 1
	}
}

# FILE: every line is a comment, blank, or NAME=VALUE with a known NAME; a
# value may also be ${NAME:-}, the same name from the environment.
check_file() {
	bad=0 n=0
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
		msg=$(accepts "$name" "$value") || { echo "$1:$n: $msg" >&2; bad=1; }
	done <"$1"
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
