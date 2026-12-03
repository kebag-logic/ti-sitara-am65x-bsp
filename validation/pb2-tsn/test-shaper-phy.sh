#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-shaper.sh's PHY step, with ethtool, ip and tc faked: "start"
# leaves the PHY advertising 100BASE-TX and 1000BASE-T full duplex only (the
# owner's 12-01 18:15 decision: never 10 Mb/s, never half duplex), also when it
# takes the link down and up for the TX channels; a PHY already so is left
# alone (no renegotiation), and its downshift is never changed;
# AVB_LINK_ADVERTISE=phy leaves the PHY's link modes as they are.
# Flow control (the owner's 12-03 06:38): "start" leaves pause autonegotiation,
# RX and TX pause off, and neither PAUSE nor ASYM_PAUSE advertised, whatever
# AVB_LINK_ADVERTISE says; already so, it is left alone; an ethtool -A that is
# refused fails "start".
#
# The fake ethtool keeps phylink's rules (drivers/net/phy/phylink.c): an
# "advertise" mask replaces the advertisement, pause bits too
# (phylink_ethtool_ksettings_set); -A rx off tx off clears PAUSE and
# ASYM_PAUSE (phylink_ethtool_set_pauseparam, linkmode_set_pause).
#
# usage: test-shaper-phy.sh [path to avb-shaper.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
SHAPER=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
mkdir -p "$T/bin" "$T/run" "$T/params"
echo Y > "$T/params/q8_layout"

cat > "$T/bin/ethtool" <<'FAKE'
#!/bin/sh
echo "ethtool $*" >> "$FAKE_LOG"
case "$1" in
--show-priv-flags) echo "p0-rx-ptype-rrobin    : off" ;;
-l) printf 'Current hardware settings:\nRX:\t1\nTX:\t%s\n' "$FAKE_TX" ;;
--get-phy-tunable) if [ "$(cat "$FAKE_STATE/ds")" = on ]; then echo "Downshift count: 2"; else echo "Downshift disabled"; fi ;;
--set-phy-tunable) echo off > "$FAKE_STATE/ds" ;;
-s)
	case "$*" in
	*"advertise 0x028") echo 100+1000 > "$FAKE_STATE/adv" ;;
	*"advertise 0x020") echo 1000 > "$FAKE_STATE/adv" ;;
	*) echo other > "$FAKE_STATE/adv" ;;
	esac
	echo No > "$FAKE_STATE/padv" ;;
-a)
	set -- $(cat "$FAKE_STATE/pause")
	printf 'Pause parameters for %s:\nAutonegotiate:\t%s\nRX:\t\t%s\nTX:\t\t%s\n' lo "$1" "$2" "$3"
	[ "$1" = on ] && printf 'RX negotiated: off\nTX negotiated: off\n'
	;;
-A)
	[ -e "$FAKE_STATE/refuse-A" ] && { echo "netlink error: Operation not supported" >&2; exit 1; }
	shift 2
	set -- $(cat "$FAKE_STATE/pause") "$@"
	a=$1 r=$2 t=$3; shift 3
	while [ $# -ge 2 ]; do
		case "$1" in autoneg) a=$2 ;; rx) r=$2 ;; tx) t=$2 ;; esac
		shift 2
	done
	echo "$a $r $t" > "$FAKE_STATE/pause"
	if [ "$r" = off ] && [ "$t" = off ]; then echo No > "$FAKE_STATE/padv"; else echo Symmetric > "$FAKE_STATE/padv"; fi
	;;
-*) ;;
*)
	echo "Settings for $1:"
	case "$(cat "$FAKE_STATE/adv")" in
	all) printf '\tAdvertised link modes:  10baseT/Half 10baseT/Full \n\t                        100baseT/Half 100baseT/Full \n\t                        1000baseT/Full \n' ;;
	100+1000) printf '\tAdvertised link modes:  100baseT/Full \n\t                        1000baseT/Full \n' ;;
	1000) printf '\tAdvertised link modes:  1000baseT/Full \n' ;;
	*) printf '\tAdvertised link modes:  Not reported\n' ;;
	esac
	printf '\tAdvertised pause frame use: %s\n\tSpeed: 1000Mb/s\n' "$(cat "$FAKE_STATE/padv")"
	;;
esac
FAKE
printf '#!/bin/sh\necho "tc $*" >> "$FAKE_LOG"\n' > "$T/bin/tc"
# a link taken down resets the PHY's downshift; the advertisement is kept
cat > "$T/bin/ip" <<'FAKE'
#!/bin/sh
echo "ip $*" >> "$FAKE_LOG"
case "$*" in *" down") echo on > "$FAKE_STATE/ds" ;; esac
FAKE
chmod +x "$T/bin/"*

rc=0
mkdir -p "$T/state"
# <name> <adv all|1000|100+1000> <downshift on|off> <TX channels> <AVB_LINK_ADVERTISE>
# <pause "an rx tx"> <pause advertised Symmetric|No> <want renegotiate yes|no> <want -A yes|no>
# <want adv> <want downshift> [<want exit, 0>]
run() {
	: > "$T/log"; rm -f "$T/state/refuse-A"
	echo "$2" > "$T/state/adv"; echo "$3" > "$T/state/ds"; echo "$6" > "$T/state/pause"; echo "$7" > "$T/state/padv"
	[ "${12:-0}" = 0 ] || touch "$T/state/refuse-A"
	env PATH="$T/bin:$PATH" FAKE_LOG="$T/log" FAKE_STATE="$T/state" FAKE_TX="$4" AVB_ENV=/nonexistent \
		AVB_CPSW_PARAMS="$T/params" AVB_INTERFACE=lo AVB_RUN_DIR="$T/run" AVB_LINK_ADVERTISE="$5" sh "$SHAPER" start > "$T/out" 2>&1
	r=$?
	neg=no; grep -q '^ethtool -s lo autoneg on advertise ' "$T/log" && neg=yes
	pa=no; grep -q '^ethtool -A lo autoneg off rx off tx off$' "$T/log" && pa=yes
	adv=$(cat "$T/state/adv"); ds=$(cat "$T/state/ds"); pause=$(cat "$T/state/pause"); padv=$(cat "$T/state/padv")
	if [ "${12:-0}" != 0 ]; then
		# the refusal must fail start, and say so
		if [ "$r" -ne 0 ] && grep -q 'ethtool -A lo autoneg off rx off tx off refused' "$T/out"; then
			echo "PASS $1: exit $r, $(grep refused "$T/out")"
		else
			echo "FAIL $1: exit $r (want non-zero and the refusal named)"; sed 's/^/    /' "$T/out"; rc=1
		fi
		return
	fi
	if [ "$r" -eq 0 ] && [ "$neg" = "$8" ] && [ "$pa" = "$9" ] && [ "$adv" = "${10}" ] && [ "$ds" = "${11}" ] &&
	   [ "$pause" = "off off off" ] && [ "$padv" = No ]; then
		echo "PASS $1: renegotiated $neg, pause set $pa; then advertising $adv, pause $pause (advertised $padv)," \
		     "downshift $ds"
	else
		echo "FAIL $1: exit $r, renegotiated $neg (want $8), pause set $pa (want $9); then advertising $adv" \
		     "(want ${10}), downshift $ds (want ${11}), pause $pause (want off off off), advertised $padv (want No)"
		sed 's/^/    /' "$T/out"; rc=1
	fi
}

# the kernel's own pause default: autonegotiated, nothing forced, symmetric pause advertised (MAC_SYM_PAUSE)
K="on off off"
run "10/100/1000 half and full"                    all      on  8 full "$K"         Symmetric yes yes 100+1000 on
run "1000 full only"                               1000     on  8 full "$K"         Symmetric yes yes 100+1000 on
run "100 and 1000 full, pause off already: alone"  100+1000 off 8 full "off off off" No        no  no  100+1000 off
run "100 and 1000 full, pause still negotiated"    100+1000 off 8 full "$K"         No        no  yes 100+1000 off
run "the default is full"                          all      on  8 ""   "$K"         Symmetric yes yes 100+1000 on
run "AVB_LINK_ADVERTISE=phy: modes kept, pause off" all     on  8 phy  "$K"         Symmetric no  yes all      on
run "flow control on (ethtool -A rx on tx on)"     100+1000 off 8 full "on on on"   Symmetric no  yes 100+1000 off
run "forced on, not negotiated"                    100+1000 off 8 full "off on on"  Symmetric no  yes 100+1000 off
run "after the TX channels' down/up"               all      on  2 full "$K"         Symmetric yes yes 100+1000 on
run "ethtool -A refused: start fails"              100+1000 off 8 full "$K"         Symmetric no  yes 100+1000 off 1
exit "$rc"
