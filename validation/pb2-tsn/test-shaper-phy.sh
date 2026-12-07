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
# ASYM_PAUSE (phylink_ethtool_set_pauseparam, linkmode_set_pause). And the
# PHY's attachment (am65-cpsw-nuss.c: phylink_of_phy_connect at open,
# phylink_disconnect_phy at stop): with eth0 down no PHY is attached, so -s
# and -A change only phylink's stored copy, which ethtool then shows; the next
# attach shows the PHY's own advertisement again, and phylink sets pause in it
# again (phy_support_asym_pause, the MAC's MAC_SYM_PAUSE) whatever -a says.
# ethtool's core takes a request equal to what is shown as nothing to do (no
# driver call). "start" must set the link policy with eth0 up, and read it
# back from the PHY: also after a boot with eth0 down, after its own down/up
# for the layout, and after eth0 was taken down and up by hand.
#
# The strict TX DMA layout (docs/traffic-priority.md): with the device tree's
# layout (p0-rx-ptype-rrobin off, tx-dma-strict-bins on, four TX channels, the
# bins sent 3 2 1 0) "start" never takes the link down; otherwise it
# sets it with the link down; refused, or shown wrong (a firmware NACK, a
# wrong bin, a kernel without the flag), it fails with the link left down.
# The fake ethtool keeps the driver's rules (ethcap 0026): the flags change
# only while down, tx-dma-strict-bins needs rrobin off and at most four TX
# channels, ethtool -S shows the bins sent in configurations the firmware
# accepted (not a readback). Likewise the dma-bus-levels flag (ethcap 0030):
# it needs tx-dma-strict-bins, and ethtool -S shows the bus level sent for
# the RX channel (1) and each TX channel (the highest 0, then 2, 3, 4); on a
# device tree without the levels, none sent (dma_bus_levels_sent 0). And the
# tx-dma-bins-reset flag (ethcap 0034): it needs tx-dma-strict-bins, and
# every bin then shows 0.
# The fake ip refuses the VLAN's "up" while its parent is down (RTNETLINK
# answers: Network is down), as the kernel does; "start" must bring eth0 up
# also when the layout needed no down/up.
#
# usage: test-shaper-phy.sh [path to avb-shaper.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
SHAPER=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
mkdir -p "$T/bin" "$T/run" "$T/params"
export POLICY_SAMPLE="$HERE/samples/prio-q8-pass"
echo N > "$T/params/dscp_map"
echo Y > "$T/params/q8_layout"
echo 8 > "$T/params/rx_flows"
mkdir -p "$T/net/lo/queues/tx-0/byte_queue_limits"

cat > "$T/bin/ethtool" <<'FAKE'
#!/bin/sh
echo "ethtool $*" >> "$FAKE_LOG"
case "$1" in
-n) cat "$POLICY_SAMPLE/rules.txt" ;;
--show-priv-flags)
	echo "Private flags for $2:"
	echo "p0-rx-ptype-rrobin    : $(cat "$FAKE_STATE/rr")"
	[ "$(cat "$FAKE_STATE/fw")" = noflag ] || echo "tx-dma-strict-bins    : $(cat "$FAKE_STATE/strict")"
	case "$(cat "$FAKE_STATE/fw")" in noflag|nolevels) ;; *) echo "dma-bus-levels        : $(cat "$FAKE_STATE/lv")" ;; esac
	case "$(cat "$FAKE_STATE/fw")" in noflag|nolevels|noreset) ;; *) echo "tx-dma-bins-reset     : $(cat "$FAKE_STATE/rs")" ;; esac ;;
-l) printf 'Current hardware settings:\nRX:\t%s\nTX:\t%s\n' "$(cat "$FAKE_STATE/rx")" "$(cat "$FAKE_STATE/tx")" ;;
-L)
	# the counts shown, the requested ones over them; RX or TX left at 0
	# refused, as ethtool's core does (after a failed restore, ethcap 0035
	# shows both at 0)
	[ "$(cat "$FAKE_STATE/link")" = down ] || { echo "netlink error: Device or resource busy" >&2; exit 1; }
	rx=$(cat "$FAKE_STATE/rx") tx=$(cat "$FAKE_STATE/tx"); shift 2
	while [ $# -ge 2 ]; do case "$1" in rx) rx=$2 ;; tx) tx=$2 ;; esac; shift 2; done
	[ "$rx" -gt 0 ] && [ "$tx" -gt 0 ] || { echo "netlink error: requested channel counts would result in no RX or TX channel being configured" >&2; exit 1; }
	[ "$(cat "$FAKE_STATE/strict")" = on ] && [ "$tx" -gt 4 ] && { echo "netlink error: Invalid argument" >&2; exit 1; }
	echo "$rx" > "$FAKE_STATE/rx"; echo "$tx" > "$FAKE_STATE/tx" ;;
--set-priv-flags)
	[ "$(cat "$FAKE_STATE/link")" = down ] || { echo "Cannot set private flags: Device or resource busy" >&2; exit 1; }
	[ "$(cat "$FAKE_STATE/fw")" = refuse ] && { echo "Cannot set private flags: Invalid argument" >&2; exit 1; }
	shift 2
	rr=$(cat "$FAKE_STATE/rr") st=$(cat "$FAKE_STATE/strict") lv=$(cat "$FAKE_STATE/lv") rs=$(cat "$FAKE_STATE/rs")
	while [ $# -ge 2 ]; do
		case "$1" in
		p0-rx-ptype-rrobin) rr=$2 ;;
		tx-dma-strict-bins) [ "$(cat "$FAKE_STATE/fw")" = noflag ] && { echo "unknown flag $1" >&2; exit 1; }; st=$2 ;;
		dma-bus-levels)
			case "$(cat "$FAKE_STATE/fw")" in noflag|nolevels) echo "unknown flag $1" >&2; exit 1 ;; esac
			lv=$2 ;;
		tx-dma-bins-reset)
			case "$(cat "$FAKE_STATE/fw")" in noflag|nolevels|noreset) echo "unknown flag $1" >&2; exit 1 ;; esac
			rs=$2 ;;
		esac
		shift 2
	done
	[ "$st" = on ] && { [ "$rr" = on ] || [ "$(cat "$FAKE_STATE/tx")" -gt 4 ]; } && { echo "Cannot set private flags: Invalid argument" >&2; exit 1; }
	[ "$lv" = on ] && [ "$st" != on ] && { echo "Cannot set private flags: Invalid argument" >&2; exit 1; }
	[ "$rs" = on ] && [ "$st" != on ] && { echo "Cannot set private flags: Invalid argument" >&2; exit 1; }
	echo "$rr" > "$FAKE_STATE/rr"; echo "$st" > "$FAKE_STATE/strict"; echo "$lv" > "$FAKE_STATE/lv"
	echo "$rs" > "$FAKE_STATE/rs"
	if [ "$lv" = on ]; then rm -f "$FAKE_STATE/levels-dt"; fi ;;
-S)
	# the bins acknowledged at channel request: none if the firmware NACKs,
	# all 0 if the flag is off, the highest channel in bin 0 if it is on
	[ "$(cat "$FAKE_STATE/fw")" = noflag ] && { echo "NIC statistics:"; echo "     ale_drop: 0"; exit 0; }
	n=$(cat "$FAKE_STATE/tx")
	sent=1; [ "$(cat "$FAKE_STATE/fw")" = nack ] && sent=0
	echo "NIC statistics:"; echo "     ale_drop: 0"; echo "     tx_dma_sched_bins_sent: $sent"
	c=0
	while [ "$c" -lt "$n" ]; do
		b=0
		[ "$(cat "$FAKE_STATE/strict")" = on ] && [ "$sent" = 1 ] && [ "$(cat "$FAKE_STATE/rs")" != on ] && b=$((n - 1 - c))
		[ "$(cat "$FAKE_STATE/fw")" = wrong ] && b=0
		echo "     tx${c}_dma_sched_bin_sent: $b"
		c=$((c + 1))
	done
	# the bus levels sent: the RX channel at 1, the TX channels in their
	# bins' order around it; all 0 with the flag off
	[ "$(cat "$FAKE_STATE/fw")" = nolevels ] && exit 0
	lv=$(cat "$FAKE_STATE/lv"); rx=0; [ "$lv" = on ] && [ "$sent" = 1 ] && rx=1
	# a device tree without the levels, the flag never turned on: none sent
	lsent=$sent; [ -e "$FAKE_STATE/levels-dt" ] && lsent=0
	echo "     dma_bus_levels_sent: $lsent"; echo "     rx_dma_bus_level_sent: $rx"
	c=0
	while [ "$c" -lt "$n" ]; do
		l=0
		if [ "$lv" = on ] && [ "$sent" = 1 ]; then l=$((n - 1 - c)); [ "$l" -lt 1 ] || l=$((l + 1)); fi
		[ "$(cat "$FAKE_STATE/fw")" = wronglevel ] && l=0
		echo "     tx${c}_dma_bus_level_sent: $l"
		c=$((c + 1))
	done ;;
--get-phy-tunable) if [ "$(cat "$FAKE_STATE/ds")" = on ]; then echo "Downshift count: 2"; else echo "Downshift disabled"; fi ;;
--set-phy-tunable) echo off > "$FAKE_STATE/ds" ;;
-s)
	case "$*" in
	*"advertise 0x028") m=100+1000 ;;
	*"advertise 0x020") m=1000 ;;
	*) m=other ;;
	esac
	# no PHY attached (eth0 down): phylink's stored copy only
	s=; [ "$(cat "$FAKE_STATE/link")" = up ] || s=s
	[ "$(cat "$FAKE_STATE/${s}adv")" = "$m" ] && [ "$(cat "$FAKE_STATE/${s}padv")" = No ] && exit 0
	echo "$m" > "$FAKE_STATE/${s}adv"
	echo No > "$FAKE_STATE/${s}padv" ;;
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
	# the same setting again: ethtool's core calls no driver
	[ "$a $r $t" = "$(cat "$FAKE_STATE/pause")" ] && exit 0
	echo "$a $r $t" > "$FAKE_STATE/pause"
	s=; [ "$(cat "$FAKE_STATE/link")" = up ] || s=s
	if [ "$r" = off ] && [ "$t" = off ]; then echo No > "$FAKE_STATE/${s}padv"; else echo Symmetric > "$FAKE_STATE/${s}padv"; fi
	;;
-*) ;;
*)
	echo "Settings for $1:"
	# no PHY attached: phylink's stored copy
	s=; [ "$(cat "$FAKE_STATE/link")" = up ] || s=s
	case "$(cat "$FAKE_STATE/${s}adv")" in
	all) printf '\tAdvertised link modes:  10baseT/Half 10baseT/Full \n\t                        100baseT/Half 100baseT/Full \n\t                        1000baseT/Full \n' ;;
	100+1000) printf '\tAdvertised link modes:  100baseT/Full \n\t                        1000baseT/Full \n' ;;
	1000) printf '\tAdvertised link modes:  1000baseT/Full \n' ;;
	*) printf '\tAdvertised link modes:  Not reported\n' ;;
	esac
	printf '\tAdvertised pause frame use: %s\n\tSpeed: 1000Mb/s\n' "$(cat "$FAKE_STATE/${s}padv")"
	;;
esac
FAKE
cat > "$T/bin/tc" <<'FAKE'
#!/bin/sh
echo "tc $*" >> "$FAKE_LOG"
case "$*" in
"qdisc show dev lo") cat "${POLICY_QDISCS:-$POLICY_SAMPLE/qdisc.txt}" ;;
"filter show dev lo egress") cat "${POLICY_FILTERS:-$POLICY_SAMPLE/filters-tc.txt}" ;;
esac
FAKE
# a link taken down resets the PHY's downshift and detaches the PHY:
# phylink keeps a copy of its advertisement; brought up, the PHY is attached
# again with its own advertisement, pause set in it again
cat > "$T/bin/ip" <<'FAKE'
#!/bin/sh
echo "ip $*" >> "$FAKE_LOG"
case "$*" in
"link set lo.2 up")
	[ "$(cat "$FAKE_STATE/link")" = up ] || { echo "RTNETLINK answers: Network is down" >&2; exit 2; } ;;
*" down")
	echo on > "$FAKE_STATE/ds"
	if [ "$(cat "$FAKE_STATE/link")" = up ]; then
		cp "$FAKE_STATE/adv" "$FAKE_STATE/sadv"; cp "$FAKE_STATE/padv" "$FAKE_STATE/spadv"
	fi
	echo down > "$FAKE_STATE/link" ;;
*" up")
	[ "$(cat "$FAKE_STATE/link")" = up ] || echo Symmetric > "$FAKE_STATE/padv"
	echo up > "$FAKE_STATE/link" ;;
esac
FAKE
chmod +x "$T/bin/"*

rc=0
mkdir -p "$T/state"
# <name> <adv all|1000|100+1000> <downshift on|off> <TX channels> <AVB_LINK_ADVERTISE>
# <pause "an rx tx"> <pause advertised Symmetric|No> <want renegotiate yes|no> <want -A yes|no>
# <want adv> <want downshift> [<want exit, 0>]
run() {
	: > "$T/log"; rm -f "$T/state/refuse-A" "$T/net/lo/queues/tx-0/byte_queue_limits/limit_max"
	echo "$2" > "$T/state/adv"; echo "$3" > "$T/state/ds"; echo "$6" > "$T/state/pause"; echo "$7" > "$T/state/padv"
	# phylink's copy, as of the last detach (LINK0=down: the PHY's own)
	cp "$T/state/adv" "$T/state/sadv"; cp "$T/state/padv" "$T/state/spadv"
	# the device tree's strict layout, the link up (LINK0=down: down)
	echo off > "$T/state/rr"; echo on > "$T/state/strict"; echo on > "$T/state/lv"; echo "$4" > "$T/state/tx"
	echo 8 > "$T/state/rx"; echo off > "$T/state/rs"; rm -f "$T/state/levels-dt"
	echo ack > "$T/state/fw"; echo "${LINK0:-up}" > "$T/state/link"
	[ "$4" -le 4 ] || { echo off > "$T/state/strict"; echo off > "$T/state/lv"; }
	[ "${12:-0}" = 0 ] || touch "$T/state/refuse-A"
	env PATH="$T/bin:$PATH" FAKE_LOG="$T/log" FAKE_STATE="$T/state" AVB_ENV=/nonexistent \
		AVB_CPSW_PARAMS="$T/params" AVB_SYSFS_NET="$T/net" AVB_INTERFACE=lo AVB_RUN_DIR="$T/run" AVB_LINK_ADVERTISE="$5" sh "$SHAPER" start > "$T/out" 2>&1
	r=$?
	neg=no; grep -q '^ethtool -s lo autoneg on advertise ' "$T/log" && neg=yes
	pa=no; grep -q '^ethtool -A lo autoneg off rx off tx off$' "$T/log" && pa=yes
	# the PHY's own advertisement: start leaves eth0 up, the PHY attached
	adv=$(cat "$T/state/adv"); ds=$(cat "$T/state/ds"); pause=$(cat "$T/state/pause"); padv=$(cat "$T/state/padv")
	[ "$(cat "$T/state/link")" = up ] || { adv="$adv (eth0 down)"; padv="$padv (eth0 down)"; }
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
	   [ "$pause" = "off off off" ] && [ "$padv" = No ] &&
	   [ "$(cat "$T/net/lo/queues/tx-0/byte_queue_limits/limit_max" 2>/dev/null)" = 3028 ]; then
		echo "PASS $1: renegotiated $neg, pause set $pa; then advertising $adv, pause $pause (advertised $padv)," \
		     "downshift $ds, ring limit 3028"
	else
		echo "FAIL $1: exit $r, renegotiated $neg (want $8), pause set $pa (want $9); then advertising $adv" \
		     "(want ${10}), downshift $ds (want ${11}), pause $pause (want off off off), advertised $padv (want No)," \
		     "ring limit $(cat "$T/net/lo/queues/tx-0/byte_queue_limits/limit_max" 2>/dev/null) (want 3028)"
		sed 's/^/    /' "$T/out"; rc=1
	fi
}

# the kernel's own pause default: autonegotiated, nothing forced, symmetric pause advertised (MAC_SYM_PAUSE)
K="on off off"
run "10/100/1000 half and full"                    all      on  4 full "$K"         Symmetric yes yes 100+1000 on
run "1000 full only"                               1000     on  4 full "$K"         Symmetric yes yes 100+1000 on
run "100 and 1000 full, pause off already: alone"  100+1000 off 4 full "off off off" No        no  no  100+1000 off
run "100 and 1000 full, pause still negotiated"    100+1000 off 4 full "$K"         No        no  yes 100+1000 off
run "the default is full"                          all      on  4 ""   "$K"         Symmetric yes yes 100+1000 on
run "AVB_LINK_ADVERTISE=phy: modes kept, pause off" all     on  4 phy  "$K"         Symmetric no  yes all      on
run "flow control on (ethtool -A rx on tx on)"     100+1000 off 4 full "on on on"   Symmetric no  yes 100+1000 off
run "forced on, not negotiated"                    100+1000 off 4 full "off on on"  Symmetric no  yes 100+1000 off
run "after the TX channels' down/up"               all      on  2 full "$K"         Symmetric yes yes 100+1000 on
run "ethtool -A refused: start fails"              100+1000 off 4 full "$K"         Symmetric no  yes 100+1000 off 1
# the PHY attached only while eth0 is up: eth0 down at
# start, the PHY never configured since power-up (an interfaces file without
# "auto eth0", a failed ifup, a re-bind as in BOARD-CHECK B4b)
LINK0=down
run "eth0 down, PHY never configured: set once up"  all      on  4 full "$K"         Symmetric yes yes 100+1000 on
# eth0 down after an earlier start (BOARD-CHECK B3): pause off as asked, the
# modes kept by the PHY; the attach advertises pause again
run "eth0 down after an earlier start"             100+1000 off 4 full "off off off" No        no  yes 100+1000 off
LINK0=up
# eth0 taken down and up by hand, then a restart (B4a): -a says off, the PHY
# advertises pause again
run "eth0 down and up by hand, then start"         100+1000 off 4 full "off off off" Symmetric no  yes 100+1000 off
run "the same, AVB_LINK_ADVERTISE=phy"             all      on  4 phy  "off off off" Symmetric no  yes all      on

# the strict TX DMA layout: <name> <rrobin> <strict> <bus levels> <TX channels>
# <firmware ack|nack|wrong|wronglevel|refuse|noflag|nolevels|noreset> <want exit 0|1>
# [<avb-shaper.sh action, start>]; LINK0=down starts with the link down, RS=on with
# tx-dma-bins-reset on, LVDT=no with a device tree that never sent a bus level,
# BL=no and SB=no as AVB_DMA_BUS_LEVELS and AVB_DMA_SCHED_BINS
strict() {
	: > "$T/log"; rm -f "$T/state/refuse-A" "$T/state/levels-dt"
	echo 100+1000 > "$T/state/adv"; echo off > "$T/state/ds"; echo "off off off" > "$T/state/pause"; echo No > "$T/state/padv"
	cp "$T/state/adv" "$T/state/sadv"; cp "$T/state/padv" "$T/state/spadv"
	echo "$2" > "$T/state/rr"; echo "$3" > "$T/state/strict"; echo "$4" > "$T/state/lv"; echo "$5" > "$T/state/tx"
	echo "${RX0:-8}" > "$T/state/rx"
	echo "${RS:-off}" > "$T/state/rs"; [ "${LVDT:-yes}" = yes ] || touch "$T/state/levels-dt"
	echo "$6" > "$T/state/fw"; echo "${LINK0:-up}" > "$T/state/link"
	env PATH="$T/bin:$PATH" FAKE_LOG="$T/log" FAKE_STATE="$T/state" AVB_ENV=/nonexistent AVB_CPSW_PARAMS="$T/params" \
		AVB_SYSFS_NET="$T/net" AVB_INTERFACE=lo AVB_RUN_DIR="$T/run" AVB_DMA_BUS_LEVELS="${BL:-yes}" \
		AVB_DMA_SCHED_BINS="${SB:-yes}" sh "$SHAPER" "${8:-start}" > "$T/out" 2>&1
	r=$?
	link=$(cat "$T/state/link")
	downs=$(grep -c '^ip link set lo down$' "$T/log")
	mq=no; grep -q 'mqprio' "$T/log" && mq=yes
	state="$(cat "$T/state/rr") $(cat "$T/state/strict") $(cat "$T/state/lv") $(cat "$T/state/tx") $(cat "$T/state/rs")"
	# the PHY's advertisement once start is done: the policy kept through any down/up
	phy="$(cat "$T/state/adv") $(cat "$T/state/padv")"
	if [ "$7" = 0 ]; then
		# up, strict, the qdiscs set (start); no down/up if the layout was already right
		lv=on; [ "${BL:-yes}" = no ] && lv=off
		rs=off; [ "${SB:-yes}" = no ] && rs=on
		want_downs=1; [ "$2 $3 $4 $5 $6 ${RS:-off}" = "off on $lv 4 ack $rs" ] && want_downs=0
		want_mq=yes; [ "${8:-start}" = verify ] && want_mq=no
		want_link=up; [ "${8:-start}" = verify ] && want_link=${LINK0:-up}
		if [ "$r" -eq 0 ] && [ "$link" = "$want_link" ] && [ "$state" = "off on $lv 4 $rs" ] && [ "$downs" = "$want_downs" ] &&
		   [ "$mq" = "$want_mq" ] && [ "$phy" = "100+1000 No" ]; then
			echo "PASS strict $1: exit 0, link $link, rrobin/strict/levels/TX/reset $state, $downs down/up, qdiscs $mq," \
			     "PHY advertising $phy"
		else
			echo "FAIL strict $1: exit $r, link $link (want $want_link), rrobin/strict/levels/TX/reset $state" \
			     "(want off on $lv 4 $rs), $downs down/up (want $want_downs), qdiscs $mq, PHY advertising $phy" \
			     "(want 100+1000 No)"
			sed 's/^/    /' "$T/out"; rc=1
		fi
	else
		# fail closed: non-zero, the link left down, no qdisc, the reason named
		if [ "$r" -ne 0 ] && [ "$link" = down ] && [ "$mq" = no ] && grep -q 'left down, the AVB stack not started' "$T/out"; then
			echo "PASS strict $1: exit $r, link down, no qdisc: $(grep 'left down' "$T/out" | head -1)"
		else
			echo "FAIL strict $1: exit $r, link $link, qdiscs $mq (want non-zero, down, none)"; sed 's/^/    /' "$T/out"; rc=1
		fi
	fi
}
strict "the device tree's layout: no down/up"          off on  on  4 ack        0
strict "an older device tree (rrobin on, 8 TX)"        on  off off 8 ack        0
strict "tx-dma-strict-bins off at run time"            off off off 4 ack        0
strict "dma-bus-levels off at run time"                off on  off 4 ack        0
strict "flags refused"                                 on  off off 8 refuse     1
strict "firmware NACK: no bin or level sent"           on  off off 8 nack       1
strict "a bin shows wrong"                             off on  on  4 wrong      1
strict "a bus level shows wrong"                       off on  on  4 wronglevel 1
strict "a kernel without tx-dma-strict-bins"           off off off 4 noflag     1
strict "a kernel without dma-bus-levels"               off on  off 4 nolevels   1
strict "a kernel without tx-dma-bins-reset"            off on  on  4 noreset    1
# no channel left by a failed change whose restore failed too: ethcap 0035
# shows RX 0 and TX 0; start asks both counts again (RX as probed, rx_flows)
RX0=0
strict "no channel after a failed restore: rebuilt"    off on  on  0 ack        0
RX0=8
RS=on
strict "tx-dma-bins-reset left on: set off"            off on  on  4 ack        0
strict "verify: tx-dma-bins-reset on"                  off on  on  4 ack        1 verify
RS=off
# eth0 down at start with the device tree's layout (an interfaces file without
# "auto eth0", a restart after fail closed, BOARD-CHECK B3): start brings it
# up, with no down/up for the layout, before the VLAN
LINK0=down
strict "the device tree's layout, eth0 down: brought up"  off on  on  4 ack     0
if ! awk '
	/^tc qdisc replace .* handle 10: prio / { ready = 1 }
	/^ip link set lo up$/ { ups++; if (!ready) exit 1 }
	END { if (ups != 1) exit 1 }
' "$T/log"; then
	echo "FAIL first open must follow the complete TX policy and occur once"; rc=1
fi
strict "an older device tree, eth0 down"                  on  off off 8 ack     0
LINK0=up
echo 'armed 0x7f8000' > "$T/net/lo/avb_policy"
echo 3028 > "$T/net/lo/queues/tx-0/byte_queue_limits/limit_max"
strict "verify: the device tree's layout"              off on  on  4 ack        0 verify
# Faults after successful rule/qdisc installation, with DMA still correct.
export POLICY_QDISCS="$T/cbs-lost"
sed '/^qdisc cbs /d' "$POLICY_SAMPLE/qdisc.txt" > "$POLICY_QDISCS"
strict "verify: class-A CBS removed" off on on 4 ack 1 verify
unset POLICY_QDISCS
echo 'held 0x7e8000' > "$T/net/lo/avb_policy"
strict "verify: ALE replay lost rule 16" off on on 4 ack 1 verify
echo 'armed 0x7f8000' > "$T/net/lo/avb_policy"
export POLICY_FILTERS="$T/filters-lost"
sed '/^filter .*pref 48003 /,/^$/d' "$POLICY_SAMPLE/filters-tc.txt" > "$POLICY_FILTERS"
strict "verify: gPTP egress filter removed" off on on 4 ack 1 verify
unset POLICY_FILTERS
strict "verify: bins not sent"                         off on  on  4 nack       1 verify
strict "verify: three TX channels"                     off on  on  3 ack        1 verify
strict "verify: dma-bus-levels off"                    off on  off 4 ack        1 verify
# AVB_DMA_BUS_LEVELS=no (fault isolation, BOARD-CHECK B5's A/B): the flag
# off, every level 0, the bins kept
BL=no
strict "AVB_DMA_BUS_LEVELS=no: the levels turned off"     off on  on  4 ack        0
strict "AVB_DMA_BUS_LEVELS=no: already off, no down/up"   off on  off 4 ack        0
strict "AVB_DMA_BUS_LEVELS=no, verify: levels off"        off on  off 4 ack        0 verify
strict "AVB_DMA_BUS_LEVELS=no, verify: levels on"         off on  on  4 ack        1 verify
# a device tree without the levels: none ever sent (dma_bus_levels_sent 0),
# every level at its reset 0, the same layout as "off, sent 0"
LVDT=no
strict "AVB_DMA_BUS_LEVELS=no, a tree without levels: none sent, no down/up" off on off 4 ack 0
strict "AVB_DMA_BUS_LEVELS=no, a tree without levels, verify"                off on off 4 ack 0 verify
BL=yes
strict "a tree without levels, AVB_DMA_BUS_LEVELS=yes: set at run time"      off on off 4 ack 0
LVDT=yes
# AVB_DMA_SCHED_BINS=no (BOARD-CHECK B5's A/B of the bins alone):
# tx-dma-bins-reset on, every bin 0, the levels and the rest kept
SB=no
strict "AVB_DMA_SCHED_BINS=no: every bin 0"               off on  on  4 ack        0
strict "AVB_DMA_SCHED_BINS=no, verify"                    off on  on  4 ack        1 verify
RS=on
strict "AVB_DMA_SCHED_BINS=no, already reset: no down/up" off on  on  4 ack        0
strict "AVB_DMA_SCHED_BINS=no, verify: reset"             off on  on  4 ack        0 verify
RS=off
SB=yes

# the qdiscs "start" sets, strict priority (docs/traffic-priority.md): mqprio
# with four classes, the one cbs on class A's queue (100:4), a FIFO on gPTP's
# and MRP's, the shared queue's prio qdisc; no other shaper
run "strict qdiscs: setup"                         100+1000 off 4 full "off off off" No        no  no  100+1000 off
want="tc qdisc del dev lo root
tc qdisc replace dev lo root handle 100: mqprio num_tc 4 map 0 0 0 3 1 0 0 2 0 0 0 0 0 0 0 0 queues 1@0 1@1 1@2 1@3 hw 1 mode channel
tc qdisc replace dev lo parent 100:4 cbs idleslope 16512 sendslope -983488 hicredit 26 locredit -1497 offload 1
tc qdisc replace dev lo parent 100:3 handle 13: pfifo
tc qdisc replace dev lo parent 100:2 handle 12: pfifo
tc qdisc replace dev lo parent 100:1 handle 10: prio bands 3 priomap 2 1 2 2 2 2 0 2 2 2 2 2 2 2 2 2"
got=$(grep '^tc ' "$T/log")
if [ "$got" = "$want" ]; then
	echo "PASS strict qdiscs: mqprio 4 classes, cbs on 100:4 alone, prio ATDECC > interactive > bulk on 100:1"
else
	echo "FAIL strict qdiscs:"; echo "$got" | sed 's/^/    got  /'; echo "$want" | sed 's/^/    want /'; rc=1
fi
exit "$rc"
