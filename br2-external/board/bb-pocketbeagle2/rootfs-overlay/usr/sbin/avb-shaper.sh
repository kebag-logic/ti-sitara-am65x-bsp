#!/bin/sh
# Configure AVB traffic classes and hardware egress shaping.
# Usage: avb-shaper.sh [start|stop|status|layout] (default: status).
# Inputs: AVB_ENV and a CPSW interface; root is required for changes.
# Outputs: VLAN/qdisc state, class-A parent file and diagnostics.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# AVB egress on the PocketBeagle 2 Ethernet Cap (issue #5): the VLAN of the
# streams, the socket-priority to PCP map, and the am65-cpsw class A/B shaper.
#
# am65-cpsw shapes in hardware, per port FIFO priority: mqprio in channel mode
# gives each traffic class its own host TX DMA channel and priority, and the
# port a committed rate for it. AVB_SHAPER picks how that rate is set:
#   cbs     (the default) a cbs qdisc on each SR class's queue, offloaded to that
#           priority's shaper (the kernel's ethcap patch 0011). Class A starts
#           at the full budget below; milan-ctrld -Q then sets its idle slope to
#           what SRP admits for the declared talkers (802.1Q-2018 34.3, Milan
#           v1.2 4.3.3.2). The class A qdisc's parent is written to
#           /run/avb/shaper-class-a, where milan-bridge.sh finds it. A kernel
#           that refuses the offload fails Q8 startup.
#   rlimit  mqprio's "shaper bw_rlimit": a fixed committed (min_rate) and
#           excess (max_rate) rate, in whole Mbit/s.
# Two things must hold first, and both can change only while every CPSW port
# is down:
#   - the private flag p0-rx-ptype-rrobin is off. With it on (the driver's
#     default) the host port serves its TX channels round robin and sends all
#     host traffic to port FIFO 0, so no traffic class is ever shaped;
#   - the number of TX channels equals the number of traffic classes.
# So "start" takes the interface down and up once when either is wrong. After
# that, the link policy (docs/link-policy.md):
#   - the PHY advertises 100BASE-TX and 1000BASE-T full duplex only
#     (AVB_LINK_ADVERTISE=full, the default; "phy" leaves the PHY's link
#     modes): gPTP runs on full-duplex links only (IEEE 802.1AS-2011 clause
#     11) and AVB needs 100 Mb/s or more (IEEE 802.1BA), so never 10 Mb/s and
#     never half duplex (the owner's decision of 12-01);
#   - flow control off, whatever AVB_LINK_ADVERTISE says: neither PAUSE nor
#     ASYM_PAUSE advertised, and RX and TX pause forced off rather than
#     negotiated ("ethtool -A autoneg off rx off tx off", the owner's 12-03
#     06:38). A PAUSE frame stops the port's every queue, class A and gPTP
#     too. am65-cpsw offers symmetric pause (MAC_SYM_PAUSE), so phylink
#     advertises it until told not to;
#   - EEE is never advertised: the device tree and the DP83867 driver see to
#     that before the link first comes up, not this script.
# Changing the link modes renegotiates the link once; the pause settings
# take the MAC's link down and up once. avb-link.sh check reads all of it
# back from the PHY. eth0 is also the management link: run this from usb0 or
# the serial console, or expect an ssh session over eth0 to stall for the
# few seconds autonegotiation takes.
#
# The traffic classes follow the owner's order of 12-03 (docs/traffic-priority.md),
# highest first: class A; gPTP and MRP; ATDECC and MAAP; best effort.
#
# Q8: TX channel 7 -> FIFO7, with wire PCP3 preserved (RX_REMAP_VLAN=0).
# FIFO: 7 AAF+CRF (one CBS); 6 spare; 5 gPTP; 4 MRP; 3 ATDECC/MAAP;
#       2 reserved; 1 interactive IP; 0 bulk/default.
# Queue offsets by TC: 0 1 2 4 5 6 3 7. PN_TX_PRI_MAP = 0x75436210.
# Class B stays disabled: hardware permits shaping only contiguous highest
# FIFOs (TRM 12.3.1.4.6.6.2), so reserved FIFO 2 cannot host CBS independently.
#
# layout prints the traffic-class layout start sets: num_tc|map|queues|min|max.
#
# usage: avb-shaper.sh {start|stop|status|layout}

set -e

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

IF=${AVB_INTERFACE:-eth0}
VID=${AVB_VLAN_ID:-2}
VIF="$IF.$VID"
A_PRIO=${AVB_CLASS_A_PRIO:-3}
B_PRIO=${AVB_CLASS_B_PRIO:-2}
B_MBIT=${AVB_CLASS_B_MBIT:-0}
NETCTL_PRIO=${AVB_NETCTL_PRIO:-7}
AVDECC_PRIO=${AVB_AVDECC_PRIO:-6}
SHAPER=${AVB_SHAPER:-cbs}
ADVERTISE=${AVB_LINK_ADVERTISE:-full}
CLASS_A_FILE=${AVB_RUN_DIR:-/run/avb}/shaper-class-a
# No frame is longer than a VLAN-tagged maximum-size frame, 1522 octets: the
# frame size the cbs credits are derived with, as milan-ctrld's (cbs_qdisc.c)
MAX_FRAME_OCTETS=1522

die() { echo "avb-shaper: $*" >&2; exit 1; }

# Class A bandwidth in bits per second. Rounding belongs to class_a_mbit
# and class_a_kbit. One frame on the wire is the
# 8-byte preamble and SFD, the 18-byte tagged Ethernet header, the 24-byte AAF
# header, the payload, the 4-byte FCS and the 12-byte gap: 66 bytes + payload.
# AVB_CLASS_A_STREAM_CHANNELS lists each AAF stream's channels (8,8,4,4): the
# rate is then what SRP reserves for them, Milan v1.2 Table 4.4 (AAF PCM32
# 48 kHz, N channels: 1536 N + 4288 kb/s; a CRF stream, AVB_CLASS_A_CRF_STREAMS:
# 5632 kb/s), so the shaper passes every frame SRP admits. Without it,
# AVB_CLASS_A_STREAMS streams of AVB_CLASS_A_CHANNELS each, by the wire size.
# AVB_CLASS_A_MBIT, when set, overrides it.
class_a_bps() {
	if [ -n "$AVB_CLASS_A_MBIT" ]; then echo $(( AVB_CLASS_A_MBIT * 1000000 )); return; fi
	fps=${AVB_CLASS_A_FRAMES_PER_SEC:-8000}
	per=$(( ${AVB_CLASS_A_SAMPLES_PER_FRAME:-6} * ${AVB_CLASS_A_SAMPLE_BYTES:-4} ))
	bps=0
	if [ -n "$AVB_CLASS_A_STREAM_CHANNELS" ]; then
		for ch in $(echo "$AVB_CLASS_A_STREAM_CHANNELS" | tr ',' ' '); do
			bps=$(( bps + (1536 * ch + 4288) * 1000 ))
		done
		bps=$(( bps + ${AVB_CLASS_A_CRF_STREAMS:-0} * 5632000 ))
	else
		bps=$(( ${AVB_CLASS_A_STREAMS:-1} * fps * (66 + per * ${AVB_CLASS_A_CHANNELS:-8}) * 8 ))
	fi
	echo "$bps"
}

# the class A budget rounded up: to the rate limiter's 1 Mbit/s step, or in kbit/s
class_a_mbit() { echo $(( ($(class_a_bps) + 999999) / 1000000 )); }
class_a_kbps() { echo $(( ($(class_a_bps) + 999) / 1000 )); }

# the port's rate in kbit/s, 1 Gbit/s when the link reports none
link_kbps() {
	mbps=$(cat "/sys/class/net/$IF/speed" 2>/dev/null || echo 0)
	[ "$mbps" -gt 0 ] 2>/dev/null || mbps=1000
	echo $(( mbps * 1000 ))
}

# A cbs qdisc, offloaded, on one class's queue at an idle slope (kbit/s). The
# send slope and credits are IEEE 802.1Q-2018 Annex L's for that slope, as
# milan-ctrld sets them; the CPSW runs its own credits.
cbs_qdisc() { # <parent class> <idle slope kbit/s>
	idle=$2
	link=$(link_kbps)
	send=$(( idle - link ))
	hi=$(( (MAX_FRAME_OCTETS * idle + link - 1) / link ))
	lo=$(( -((MAX_FRAME_OCTETS * -send + link - 1) / link) ))
	tc qdisc replace dev "$IF" parent "$1" cbs idleslope "$idle" sendslope "$send" \
		hicredit "$hi" locredit "$lo" offload 1
}

# mqprio with no rate of its own, then a cbs on each SR class's queue.
# mqprio's class 100:n is TX queue n - 1: layout puts class A, the highest
# class, on queue 7 (100:8). Q8 rejects class B in layout().
# Fails, with the root qdisc removed, if the kernel refuses an offload.
CLASS_A_QUEUE=7
CLASS_B_QUEUE=2
cbs_start() {
 # <num_tc> <map> <queues>
	# shellcheck disable=SC2086 # the lists are meant to split
	tc qdisc replace dev "$IF" root handle 100: mqprio num_tc "$1" map $2 \
		queues $3 hw 1 mode channel
	a_parent="100:$((CLASS_A_QUEUE + 1))"
	if cbs_qdisc "$a_parent" "$(class_a_kbps)" &&
	   { [ "$B_MBIT" -eq 0 ] || cbs_qdisc "100:$((CLASS_B_QUEUE + 1))" $(( B_MBIT * 1000 )); }; then
		mkdir -p "$(dirname "$CLASS_A_FILE")"
		echo "$a_parent" > "$CLASS_A_FILE"
		return 0
	fi
	tc qdisc del dev "$IF" root 2>/dev/null || true
	return 1
}

rlimit_start() { # <num_tc> <map> <queues> <min_rate> <max_rate>
	# shellcheck disable=SC2086 # the lists are meant to split
	tc qdisc replace dev "$IF" root handle 100: mqprio num_tc "$1" map $2 \
		queues $3 hw 1 mode channel shaper bw_rlimit \
		min_rate $4 max_rate $5
}

priv_rrobin() {
	ethtool --show-priv-flags "$IF" 2>/dev/null |
		awk -F: '/p0-rx-ptype-rrobin/ { gsub(/[ \t]/, "", $2); print $2 }'
}

tx_channels() {
	ethtool -l "$IF" 2>/dev/null |
		awk '/^Current hardware settings/ { c = 1 } c && /^TX:/ { print $2; exit }'
}

# The traffic-class layout: "num_tc map queues min_rate max_rate", one line.
# Q8 clears RX_REMAP_VLAN: channel q selects port FIFO via PN_TX_PRI_MAP,
# for tagged and untagged traffic alike. Wire PCP is independent of that map.
# FIFO7 has the single aggregate AAF+CRF CBS; class B stays disabled.
layout() {
	a=$(class_a_mbit)
	[ "$a" -gt 0 ] || die "class A bandwidth is 0 Mbit/s"
	[ "$A_PRIO,$B_PRIO,$NETCTL_PRIO,$AVDECC_PRIO" = "3,2,7,6" ] ||
		die "Q8 requires priorities A=3 B=2 gPTP=7 ATDECC=6"
	[ "$B_MBIT" -eq 0 ] || die "Q8 class B disabled: FIFO 2 cannot be CBS-shaped below unshaped FIFOs 3-6"
	echo "8|0 1 0 7 4 0 3 5 0 0 0 0 0 0 0 0|1@0 1@1 1@2 1@4 1@5 1@6 1@3 1@7|0 0 0 0 0 0 0 ${a}mbit|0 0 0 0 0 0 0 ${a}mbit"
}

# the link modes the PHY advertises, one line
advertised() {
	ethtool "$IF" 2>/dev/null | awk '
		/Advertised link modes:/ { c = 1; sub(/.*Advertised link modes:/, ""); print; next }
		c && /:/ { exit }
		c { print }' | tr -s ' \t\n' ' ' | sed 's/^ //; s/ $//'
}

# 100baseT/Full (0x008) and 1000baseT/Full (0x020), ethtool's link mode bits
FULL_DUPLEX_MODES=0x028

# the pause settings as ethtool -a gives them: "<autonegotiate> <rx> <tx>"
pause_params() {
	ethtool -a "$IF" 2>/dev/null | awk -F: '
		$1 == "Autonegotiate" { a = $2 } $1 == "RX" { r = $2 } $1 == "TX" { t = $2 }
		END { gsub(/[ \t]/, "", a); gsub(/[ \t]/, "", r); gsub(/[ \t]/, "", t); print a, r, t }'
}

phy_prepare() {
	case "$ADVERTISE" in
	phy|full) ;;
	*) die "AVB_LINK_ADVERTISE=$ADVERTISE: full or phy" ;;
	esac
	if [ "$ADVERTISE" = full ]; then
		adv=$(advertised)
		if [ "$adv" != "100baseT/Full 1000baseT/Full" ]; then
			echo "avb-shaper: $IF advertises ${adv:-?}: 100baseT/Full 1000baseT/Full only, renegotiating"
			ethtool -s "$IF" autoneg on advertise "$FULL_DUPLEX_MODES" ||
				die "ethtool -s $IF advertise $FULL_DUPLEX_MODES refused"
		fi
	fi
	# phylink clears PAUSE and ASYM_PAUSE from the advertisement for rx off
	# tx off (phylink_ethtool_set_pauseparam), and with autonegotiate off
	# never takes the partner's pause bits either
	p=$(pause_params)
	if [ "$p" = "off off off" ]; then return 0; fi
	echo "avb-shaper: $IF pause ${p:-?} (autonegotiate rx tx): flow control off, never advertised"
	ethtool -A "$IF" autoneg off rx off tx off ||
		die "ethtool -A $IF autoneg off rx off tx off refused"
}

link_prepare() { # <tx channels>
	ntx=$1
	rr=$(priv_rrobin)
	cur=$(tx_channels)
	[ -n "$rr" ] || die "$IF has no p0-rx-ptype-rrobin flag: not an am65-cpsw port?"
	if [ "$rr" = off ] && [ "$cur" = "$ntx" ]; then return 0; fi
	echo "avb-shaper: $IF down/up: p0-rx-ptype-rrobin $rr -> off, TX channels $cur -> $ntx"
	ip link set "$IF" down
	ethtool --set-priv-flags "$IF" p0-rx-ptype-rrobin off ||
		{ ip link set "$IF" up; die "p0-rx-ptype-rrobin refused (another CPSW port up?)"; }
	ethtool -L "$IF" tx "$ntx" || { ip link set "$IF" up; die "ethtool -L $IF tx $ntx refused"; }
	ip link set "$IF" up
}

vlan_up() {
	if [ ! -d "/sys/class/net/$VIF" ]; then
		ip link add link "$IF" name "$VIF" type vlan id "$VID" \
			egress-qos-map "$A_PRIO:$A_PRIO" "$B_PRIO:$B_PRIO"
	else
		ip link set "$VIF" type vlan egress-qos-map "$A_PRIO:$A_PRIO" "$B_PRIO:$B_PRIO"
	fi
	# raw L2 only: no address, and no IPv6 link-local chatter on the stream VLAN
	{ echo 1 > "/proc/sys/net/ipv6/conf/$VIF/disable_ipv6"; } 2>/dev/null || true
	ip link set "$VIF" up
}

start() {
	params=${AVB_CPSW_PARAMS:-/sys/module/ti_am65_cpsw_nuss/parameters}
	[ "$(cat "$params/q8_layout" 2>/dev/null)" = Y ] ||
		die "Q8 needs ethcap 0014 and ti_am65_cpsw_nuss.q8_layout=1 before shaping"
	[ -d "/sys/class/net/$IF" ] || die "no $IF (booted without the ethcap label?)"
	l=$(layout)
	ntc=${l%%|*}; r=${l#*|}
	map=${r%%|*}; r=${r#*|}
	queues=${r%%|*}; r=${r#*|}
	minr=${r%%|*}; maxr=${r#*|}
	link_prepare "$ntc"
	phy_prepare
	vlan_up
	tc qdisc del dev "$IF" root 2>/dev/null || true
	rm -f "$CLASS_A_FILE"
	if [ "$SHAPER" = cbs ]; then
		if cbs_start "$ntc" "$map" "$queues"; then
			echo "avb-shaper: $IF num_tc $ntc, class A cbs at $(cat "$CLASS_A_FILE")," \
			     "$(class_a_kbps) kbit/s until SRP's idle slope (prio $A_PRIO)," \
			     "class B $B_MBIT Mbit/s, VLAN $VID on $VIF"
			return 0
		fi
		die "$IF refused the class-A CBS offload; Q8 cannot qualify without it"
	fi
	rlimit_start "$ntc" "$map" "$queues" "$minr" "$maxr"
	echo "avb-shaper: $IF num_tc $ntc, class A $(class_a_mbit) Mbit/s rate limit (prio $A_PRIO)," \
	     "class B $B_MBIT Mbit/s, VLAN $VID on $VIF"
}

stop() {
	tc qdisc del dev "$IF" root 2>/dev/null || true
	rm -f "$CLASS_A_FILE"
	if [ -d "/sys/class/net/$VIF" ]; then ip link del "$VIF"; fi
	echo "avb-shaper: shaper and $VIF removed (p0-rx-ptype-rrobin and TX channels left as they are)"
}

status() {
	echo "class A budget: $(class_a_kbps) kbit/s, class B: $B_MBIT Mbit/s"
	if [ -r "$CLASS_A_FILE" ]; then
		echo "shaper: cbs, class A at $(cat "$CLASS_A_FILE") (its idle slope milan-ctrld's)"
	else
		echo "shaper: rate limiter (mqprio bw_rlimit)"
	fi
	echo "p0-rx-ptype-rrobin: $(priv_rrobin)  TX channels: $(tx_channels)"
	echo "advertised: $(advertised)"
	echo "pause (autonegotiate rx tx): $(pause_params)"
	tc -s qdisc show dev "$IF"
	if [ -d "/sys/class/net/$VIF" ]; then ip -d link show "$VIF"; else echo "no $VIF"; fi
}

case "${1:-status}" in
start)  start ;;
stop)   stop ;;
status) status ;;
layout) layout ;;
*) echo "usage: $0 {start|stop|status|layout}" >&2; exit 1 ;;
esac
