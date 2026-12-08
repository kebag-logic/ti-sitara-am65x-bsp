#!/bin/sh
# Configure AVB traffic classes and hardware egress shaping.
# Usage: avb-shaper.sh [start|queues|attach|admit|admitted|stop|status|layout|verify] (default: status).
# Inputs: AVB_ENV and a CPSW interface; root is required for changes.
# Outputs: VLAN/qdisc state, class-A parent file and diagnostics.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# AVB egress on the PocketBeagle 2 Ethernet Cap (issue #5): the VLAN of the
# streams, the socket-priority to PCP map, and the am65-cpsw class A/B shaper.
#
# am65-cpsw shapes in hardware, per port FIFO priority: mqprio in channel mode
# gives each traffic class its own host TX DMA channel and priority. Class A,
# and class A only, is shaped: a cbs qdisc on its queue, offloaded to its FIFO's
# shaper (the kernel's ethcap patch 0011), so that it never starves the lower
# queues (owner 12-06). It starts at the full budget below; milan-ctrld -Q then
# sets its idle slope to what SRP admits for the declared talkers (802.1Q-2018
# 34.3, Milan v1.2 4.3.3.2). The class A qdisc's parent is written to
# /run/avb/shaper-class-a, where milan-bridge.sh finds it. A kernel that
# refuses the offload fails startup. AVB_SHAPER must be cbs.
# The strict TX DMA layout must hold first. The ethcap device tree sets it at
# probe (ethcap 0024-0026), so the boot needs no down/up for it:
#   - four TX channels, as many as traffic classes;
#   - the private flag p0-rx-ptype-rrobin off: the host port serves its TX
#     channels in fixed priority, never round robin;
#   - the private flag tx-dma-strict-bins on, and ethtool -S showing that each
#     channel's DMA scheduling bin went in a channel configuration the system
#     firmware accepted: tx_dma_sched_bins_sent 1, tx0..tx3 in bins 3, 2, 1,
#     0. This is what the driver sent, not a readback: the firmware owns the
#     scheduling registers and accepts fields a channel lacks;
#   - the private flag dma-bus-levels on (ethcap 0030), every DMA channel on
#     a bus priority level of its own, sent the same way:
#     dma_bus_levels_sent 1, the RX channel at 1, tx0..tx3 at 4, 3, 2, 0;
#     with AVB_DMA_BUS_LEVELS=no (fault isolation only), the flag off and
#     every level 0 (sent, or never sent on a device tree without them);
#   - the private flag tx-dma-bins-reset off (ethcap 0034); with
#     AVB_DMA_SCHED_BINS=no (the bench A/B of BOARD-CHECK B5 only, never in
#     service) on, every TX channel sent bin 0 as at reset, the rest kept.
# Any of them wrong (an older device tree, a changed flag), "start" sets them
# with eth0 down; they can change only while every CPSW port is down. If one
# is refused or shows wrong, eth0 is left down and start fails, so that
# the AVB stack is not started (fail closed). Then eth0 is brought up,
# whether or not it had to go down for the layout (an interfaces file without
# "auto eth0", a restart after fail closed). After that, with eth0 up and so
# the PHY attached (am65-cpsw attaches it at open and detaches it at stop;
# with no PHY, ethtool -s and -A change only phylink's copy, and the next
# attach puts the PHY's own advertisement back, pause included), the link
# policy (docs/link-policy.md), read back from the PHY:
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
#     advertises it at every PHY attach until told not to: ethtool -a can
#     read off while the PHY advertises pause again;
#   - EEE is never advertised: the device tree and the DP83867 driver see to
#     that before the link first comes up, not this script.
# Changing the link modes renegotiates the link once; the pause settings
# take the MAC's link down and up once. avb-link.sh check reads all of it
# back from the PHY. eth0 is also the management link: run this from usb0 or
# the serial console, or expect an ssh session over eth0 to stall for the
# few seconds autonegotiation takes.
#
# The traffic classes follow the owner's order of 12-06 (docs/traffic-priority.md),
# strict at every arbitration point, highest first: class A; gPTP; MRP;
# ATDECC and MAAP; interactive; bulk. No round robin anywhere.
#
# Strict priority (ethcap 0024-0027, from the device tree): four TX
# channels, each alone in its PKTDMA scheduling bin (TCHAN_TST_SCHED, TRM
# SPRUIV7D Table 14-17634: strict between bins, round robin within one), wire
# PCP3 preserved (RX_REMAP_VLAN=0):
#   channel 3 class A (AAF+CRF)  bin 0  FIFO 7, one CBS, the only shaper
#   channel 2 gPTP               bin 1  FIFO 6
#   channel 1 MRP                bin 2  FIFO 5
#   channel 0 ATDECC/MAAP,       bin 3  FIFO 4; in front of its ring a prio
#             interactive, bulk         qdisc (ATDECC/MAAP, then interactive,
#                                       then bulk) and a byte limit (BQL)
# Queue offsets by TC: 0 1 2 3. PN_TX_PRI_MAP = 0x00007654. No rate limit on
# any other queue. Class B stays disabled.
#
# layout prints the traffic-class layout start sets: num_tc|map|queues|min|max.
# verify checks DMA settings, live qdiscs, egress classifiers, BQL and
# replayed ALE rules. admit arms phylink after queue placement.
#
# usage: avb-shaper.sh {start|queues|attach|admit|admitted|stop|status|layout|verify}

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
CPSW_PARAMS=${AVB_CPSW_PARAMS:-/sys/module/ti_am65_cpsw_nuss/parameters}
# No frame is longer than a VLAN-tagged maximum-size frame, 1522 octets: the
# frame size the cbs credits are derived with, as milan-ctrld's (cbs_qdisc.c)
MAX_FRAME_OCTETS=1522
# The byte limit on the shared channel's ring (BQL limit_max of TX queue 0),
# 3028 B. BQL stops the queue only once more than this is queued, and counts a
# frame before padding, so an ATDECC frame leaving the prio qdisc waits in
# the ring behind at most 36.9 us of full-size frames at 1 Gbit/s, 60.7 us
# from IP senders, 157.5 us from a raw packet socket. For frames the prio
# qdisc admits only: an ordinary XDP transmit on channel 0 (XDP_TX, a redirect
# into eth0) is counted by BQL but does not stop at its limit, up to the
# channel's 2048 descriptors, about 25 ms at 1 Gbit/s; the image has none
# (docs/traffic-priority.md derives each bound, S8).
BE_BQL_BYTES=${AVB_BE_BQL_BYTES:-3028}
# skb priority -> band of the shared channel's prio qdisc: 6 (ATDECC/MAAP) band
# 0, 1 (interactive) band 1, every other one band 2 (bulk)
BE_PRIOMAP="2 1 2 2 2 2 0 2 2 2 2 2 2 2 2 2"

die() { echo "avb-shaper: $*" >&2; exit 1; }

# Class A bandwidth in bits per second. Rounding belongs to class_a_mbit
# and class_a_kbit. One frame on the wire is the
# 8-byte preamble and SFD, the 18-byte tagged Ethernet header, the 24-byte AAF
# header, the payload, the 4-byte FCS and the 12-byte gap: 66 bytes + payload.
# AVB_CLASS_A_STREAM_CHANNELS lists each AAF stream's channels (8,8,8,8): the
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

# mqprio with no rate of its own, a cbs on class A's queue, a FIFO on each
# control queue and the strict prio qdisc on the shared one. mqprio's class
# 100:n is TX queue n - 1: class A on queue 3 (100:4), gPTP on 2 (100:3), MRP
# on 1 (100:2), ATDECC/MAAP and best effort on 0 (100:1).
# Fails, with the root qdisc removed, if the kernel refuses an offload.
CLASS_A_QUEUE=3
SHARED_QUEUE=0
cbs_start() { # <num_tc> <map> <queues>
	# shellcheck disable=SC2086 # the lists are meant to split
	tc qdisc replace dev "$IF" root handle 100: mqprio num_tc "$1" map $2 \
		queues $3 hw 1 mode channel || return 1
	a_parent="100:$((CLASS_A_QUEUE + 1))"
	if cbs_qdisc "$a_parent" "$(class_a_kbps)" &&
	   tc qdisc replace dev "$IF" parent 100:3 handle 13: pfifo &&
	   tc qdisc replace dev "$IF" parent 100:2 handle 12: pfifo &&
	   shared_start; then
		mkdir -p "$(dirname "$CLASS_A_FILE")"
		echo "$a_parent" > "$CLASS_A_FILE"
		return 0
	fi
	tc qdisc del dev "$IF" root 2>/dev/null || true
	return 1
}

# the shared channel: ATDECC/MAAP strictly before interactive before bulk,
# then at most BE_BQL_BYTES in its ring
# AVB_SYSFS_NET: another sysfs net tree, for the host tests
bql_file() { echo "${AVB_SYSFS_NET:-/sys/class/net}/$IF/queues/tx-$SHARED_QUEUE/byte_queue_limits/limit_max"; }
shared_start() {
	# shellcheck disable=SC2086 # the priomap is meant to split
	tc qdisc replace dev "$IF" parent "100:$((SHARED_QUEUE + 1))" handle 10: prio bands 3 \
		priomap $BE_PRIOMAP || { echo "avb-shaper: $IF refuses the prio qdisc (CONFIG_NET_SCH_PRIO?)" >&2; return 1; }
	echo "$BE_BQL_BYTES" > "$(bql_file)" ||
		{ echo "avb-shaper: $IF tx-$SHARED_QUEUE refuses limit_max $BE_BQL_BYTES (CONFIG_BQL?)" >&2; return 1; }
}

read_flags() { ethtool --show-priv-flags "$IF" 2>/dev/null; }
read_stats() { ethtool -S "$IF" 2>/dev/null; }

priv_flag() { # <flag> -> on|off, empty if the driver has no such flag
	read_flags |
		awk -F: -v f="$1" '{ k = $1; gsub(/[ \t]/, "", k) } k == f { gsub(/[ \t]/, "", $2); print $2 }'
}
priv_rrobin() { priv_flag p0-rx-ptype-rrobin; }

# the DMA scheduling bins sent in configurations the firmware accepted
# (ethtool -S, ethcap 0026; not a readback):
# "<sent> <tx0's bin> <tx1's bin> ...", empty on a kernel without them
sched_bins() {
	read_stats | awk -F: '
		{ k = $1; v = $2; gsub(/[ \t]/, "", k); gsub(/[ \t]/, "", v) }
		k == "tx_dma_sched_bins_sent" { sent = v }
		k ~ /^tx[0-9]+_dma_sched_bin_sent$/ { n = k; sub(/^tx/, "", n); sub(/_.*/, "", n); bin[n + 0] = v; if (n + 1 > max) max = n + 1 }
		END { if (sent == "") exit; printf "%s", sent; for (i = 0; i < max; i++) printf " %s", bin[i]; print "" }'
}

# the RX DMA channel's bus priority level, the ethcap device tree's
# ti,rx-dma-bus-priority: the TX channels take the others in their bins'
# order, the highest channel 0 (ethcap 0030)
RX_BUS_LEVEL=1
BUS_LEVELS=${AVB_DMA_BUS_LEVELS:-yes}
# no: tx-dma-bins-reset on, every TX channel in bin 0 (BOARD-CHECK B5's A/B)
SCHED_BINS=${AVB_DMA_SCHED_BINS:-yes}

# the DMA bus priority levels sent in configurations the firmware accepted
# (ethtool -S, ethcap 0030; not a readback):
# "<sent> <the RX channel's> <tx0's> <tx1's> ...", empty on a kernel without them
bus_levels() {
	read_stats | awk -F: '
		{ k = $1; v = $2; gsub(/[ \t]/, "", k); gsub(/[ \t]/, "", v) }
		k == "dma_bus_levels_sent" { sent = v }
		k == "rx_dma_bus_level_sent" { rx = v }
		k ~ /^tx[0-9]+_dma_bus_level_sent$/ { n = k; sub(/^tx/, "", n); sub(/_.*/, "", n); l[n + 0] = v; if (n + 1 > max) max = n + 1 }
		END { if (sent == "") exit; printf "%s %s", sent, rx; for (i = 0; i < max; i++) printf " %s", l[i]; print "" }'
}

# "<p0-rx-ptype-rrobin> <tx-dma-strict-bins> <TX channels> <sched_bins>
#  <tx-dma-bins-reset> <dma-bus-levels> <bus_levels>". With dma-bus-levels off,
# levels never sent (a device tree without them: "0 0 0 ...") are the same
# layout as levels sent 0: every channel on its reset level 0; both read
# "1 0 0 ...".
strict_state() (
	# All predicates for one check use the same driver snapshot. A later
	# check after reconfiguration always reads the hardware again.
	flags=$(read_flags) && stats=$(read_stats) || exit 1
	read_flags() { printf '%s\n' "$flags"; }
	read_stats() { printf '%s\n' "$stats"; }
	echo "$(priv_rrobin) $(priv_flag tx-dma-strict-bins) $(tx_channels) $(sched_bins)" \
	     "$(priv_flag tx-dma-bins-reset) $(priv_flag dma-bus-levels) $(bus_levels)" |
		awk '{ n = $3 + 0; f = 7 + n
			if ($(f - 1) == "off" && $f == "0") { z = 1; for (i = f + 1; i <= NF; i++) if ($i != "0") z = 0; if (z) $f = "1" }
			print }'
)

# dma-bus-levels and tx-dma-bins-reset as AVB_DMA_BUS_LEVELS and
# AVB_DMA_SCHED_BINS ask
levels_flag() { if [ "$BUS_LEVELS" = no ]; then echo off; else echo on; fi; }
reset_flag() { if [ "$SCHED_BINS" = no ]; then echo on; else echo off; fi; }

# what strict_state reads with <n> TX channels: each alone in its bin, the
# highest channel in bin 0 (with AVB_DMA_SCHED_BINS=no, every bin 0); each
# DMA channel alone on its bus level, the highest TX channel at 0, the RX
# channel at RX_BUS_LEVEL (with AVB_DMA_BUS_LEVELS=no, every level 0)
strict_want() { # <tx channels>
	w="off on $1 1"
	c=0
	while [ "$c" -lt "$1" ]; do
		if [ "$SCHED_BINS" = no ]; then w="$w 0"; else w="$w $(( $1 - 1 - c ))"; fi
		c=$((c + 1))
	done
	w="$w $(reset_flag)"
	if [ "$BUS_LEVELS" = no ]; then w="$w off 1 0"; else w="$w on 1 $RX_BUS_LEVEL"; fi
	c=0
	while [ "$c" -lt "$1" ]; do
		r=$(( $1 - 1 - c ))
		[ "$r" -lt "$RX_BUS_LEVEL" ] || r=$((r + 1))
		[ "$BUS_LEVELS" != no ] || r=0
		w="$w $r"
		c=$((c + 1))
	done
	echo "$w"
}

# fail closed: eth0 down, so that nothing runs on a round robin layout
fail_closed() {
	ip link set "$IF" down 2>/dev/null || true
	die "$*: $IF left down, the AVB stack not started"
}

tx_channels() {
	ethtool -l "$IF" 2>/dev/null |
		awk '/^Current hardware settings/ { c = 1 } c && /^TX:/ { print $2; exit }'
}

# the RX flow count to ask with ethtool -L: the current one; 0 means no
# channel is in place (a failed change whose restore failed too, ethcap
# 0035), then the count the driver was probed with
rx_channels() {
	r=$(ethtool -l "$IF" 2>/dev/null |
		awk '/^Current hardware settings/ { c = 1 } c && /^RX:/ { print $2; exit }')
	[ "${r:-0}" -gt 0 ] 2>/dev/null || r=$(cat "$CPSW_PARAMS/rx_flows" 2>/dev/null)
	echo "$r"
}

# The traffic-class layout: "num_tc map queues min_rate max_rate", one line.
# RX_REMAP_VLAN is clear: channel q selects port FIFO q + 4 via PN_TX_PRI_MAP,
# for tagged and untagged traffic alike. Wire PCP is independent of that map.
# skb priority 3 (class A) -> tc 3, 7 (gPTP) -> 2, 4 (MRP) -> 1, the rest 0.
# The rates are class A's; strict priority sets them with cbs only.
layout() {
	a=$(class_a_mbit)
	[ "$a" -gt 0 ] || die "class A bandwidth is 0 Mbit/s"
	[ "$A_PRIO,$B_PRIO,$NETCTL_PRIO,$AVDECC_PRIO" = "3,2,7,6" ] ||
		die "strict priority requires priorities A=3 B=2 gPTP=7 ATDECC=6"
	[ "$B_MBIT" -eq 0 ] || die "class B disabled: FIFO 7 alone may be shaped"
	echo "4|0 0 0 3 1 0 0 2 0 0 0 0 0 0 0 0|1@0 1@1 1@2 1@3|0 0 0 ${a}mbit|0 0 0 ${a}mbit"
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

# the pause frame use the PHY advertises, as ethtool gives it: No, Symmetric,
# Transmit-only, Symmetric Receive-only
advertised_pause() {
	ethtool "$IF" 2>/dev/null | awk '/Advertised pause frame use:/ { sub(/.*Advertised pause frame use:[ \t]*/, ""); sub(/[ \t]+$/, ""); print; exit }'
}

# the pause settings as ethtool -a gives them: "<autonegotiate> <rx> <tx>"
pause_params() {
	ethtool -a "$IF" 2>/dev/null | awk -F: '
		$1 == "Autonegotiate" { a = $2 } $1 == "RX" { r = $2 } $1 == "TX" { t = $2 }
		END { gsub(/[ \t]/, "", a); gsub(/[ \t]/, "", r); gsub(/[ \t]/, "", t); print a, r, t }'
}

# The link policy, with eth0 up: the PHY is attached only then, and ethtool
# -s and -A reach it only then (phylink_ethtool_ksettings_set,
# phylink_ethtool_set_pauseparam). Read back from the PHY; not so, start fails.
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
	# with the PHY attached, phylink clears PAUSE and ASYM_PAUSE from its
	# advertisement for rx off tx off (phy_set_asym_pause), and with
	# autonegotiate off never takes the partner's pause bits either
	p=$(pause_params)
	pa=$(advertised_pause)
	if [ "$p" != "off off off" ] || [ "$pa" != No ]; then
		echo "avb-shaper: $IF pause ${p:-?} (autonegotiate rx tx), advertised ${pa:-?}: flow control off, never advertised"
		# already off as asked, the PHY advertising pause again (re-attached
		# since): ethtool's core takes the same setting as nothing to do, so
		# change it once; pause stays off throughout
		if [ "$p" = "off off off" ]; then
			ethtool -A "$IF" autoneg on rx off tx off ||
				die "ethtool -A $IF autoneg on rx off tx off refused"
		fi
		ethtool -A "$IF" autoneg off rx off tx off ||
			die "ethtool -A $IF autoneg off rx off tx off refused"
	fi
	p=$(pause_params)
	pa=$(advertised_pause)
	[ "$p" = "off off off" ] && [ "$pa" = No ] ||
		die "$IF pause ${p:-?} (autonegotiate rx tx), advertised ${pa:-?} after ethtool -A: want off off off, No"
	if [ "$ADVERTISE" = full ]; then
		adv=$(advertised)
		[ "$adv" = "100baseT/Full 1000baseT/Full" ] ||
			die "$IF advertises ${adv:-?} after ethtool -s: want 100baseT/Full 1000baseT/Full"
	fi
}

# The device tree's layout: nothing to change at boot. Otherwise eth0 down
# (the qdisc removed first: the driver refuses the flag under mqprio), the
# channels, then the flags (tx-dma-strict-bins needs at most four channels),
# checked. The caller opens the port after the qdiscs are in place.
link_prepare() { # <tx channels>
	want=$(strict_want "$1")
	cur=$(strict_state)
	[ "$cur" = "$want" ] && return 0
	[ -n "$(priv_rrobin)" ] || fail_closed "$IF has no p0-rx-ptype-rrobin flag: not an am65-cpsw port?"
	[ -n "$(priv_flag tx-dma-strict-bins)" ] ||
		fail_closed "$IF has no tx-dma-strict-bins flag: the kernel lacks ethcap 0026"
	[ -n "$(priv_flag dma-bus-levels)" ] ||
		fail_closed "$IF has no dma-bus-levels flag: the kernel lacks ethcap 0030"
	[ -n "$(priv_flag tx-dma-bins-reset)" ] ||
		fail_closed "$IF has no tx-dma-bins-reset flag: the kernel lacks ethcap 0034"
	echo "avb-shaper: $IF down/up: strict layout (rrobin, strict bins, TX channels, bins sent, bins reset," \
	     "bus levels) '$cur' -> '$want' (the ethcap device tree sets it at probe)"
	tc qdisc del dev "$IF" root 2>/dev/null || true
	ip link set "$IF" down
	rx=$(rx_channels)
	ethtool -L "$IF" tx "$1" rx "$rx" || fail_closed "ethtool -L $IF tx $1 rx $rx refused"
	ethtool --set-priv-flags "$IF" p0-rx-ptype-rrobin off tx-dma-strict-bins on \
		tx-dma-bins-reset "$(reset_flag)" dma-bus-levels "$(levels_flag)" ||
		fail_closed "p0-rx-ptype-rrobin off tx-dma-strict-bins on tx-dma-bins-reset $(reset_flag)" \
			"dma-bus-levels $(levels_flag) refused (another CPSW port up? firmware NACK?)"
	cur=$(strict_state)
	[ "$cur" = "$want" ] || fail_closed "strict layout shows '$cur', want '$want'"
}

check_qdiscs() {
	tc qdisc show dev "$IF" | awk -v priomap="$BE_PRIOMAP" '
		{ $1=$1 }
		$1=="qdisc" { root=0 }
		/^qdisc mqprio 100: root / {
			root=1; off=($0 ~ / offloaded /)
			map=($0 ~ / tc 4 map 0 0 0 3 1 0 0 2 0 0 0 0 0 0 0 0$/)
		}
		root && /mode:channel/ { off=1 }
		root && /^queues:[ ]*\(0:0\) \(1:1\) \(2:2\) \(3:3\)$/ { queues=1 }
		/^qdisc cbs / { cbs++; if (/ parent 100:4 / && / offload 1( |$)/) shaped=1 }
		/^qdisc pfifo 13: parent 100:3 / { ptp=1 }
		/^qdisc pfifo 12: parent 100:2 / { mrp=1 }
		/^qdisc prio 10: parent 100:1 / { sub(/^.* bands 3 priomap /,""); shared=($0==priomap) }
		$1=="qdisc" && $2 !~ /^(mqprio|cbs|pfifo|prio|clsact)$/ { extra=1 }
		END { exit !(off && map && queues && cbs==1 && shaped && ptp && mrp && shared && !extra) }'
}

# On a gated port this file exists from probe. ndo_open attaches the PHY
# with the MAC disabled. The driver accepts the bitmap only after replay.
policy_file=${AVB_SYSFS_NET:-/sys/class/net}/$IF/avb_policy
policy_mask() {
	loc=${AVB_PRIO_RULE_LOC:-15}
	[ "$loc" -ge 0 ] && [ "$loc" -le 16 ] || return 1
	printf '0x%x\n' "$((255 << loc))"
}

check_rules() {
	mask=$(policy_mask) || return 1
	read -r state active < "$policy_file" || return 1
	case "$state" in held|armed) ;; *) return 1 ;; esac
	[ "$active" = "$mask" ]
}

verify() {
	l=$(layout)
	want=$(strict_want "${l%%|*}")
	cur=$(strict_state)
	[ "$cur" = "$want" ] || fail_closed "strict layout shows '$cur', want '$want'"
	check_qdiscs || fail_closed "live mqprio, class-A CBS or shared queue differs"
	[ "$(cat "$(bql_file)")" = "$BE_BQL_BYTES" ] || fail_closed "shared queue BQL differs"
	"${0%/*}/avb-prio.sh" verify || fail_closed "live traffic classification differs"
	check_rules || fail_closed "strict MAC gate or active ALE rules differ"
	echo "avb-shaper: $IF strict layout: p0-rx-ptype-rrobin off, tx-dma-strict-bins on, ${l%%|*} TX channels," \
	     "DMA scheduling bins sent: $(sched_bins | cut -d' ' -f2-) (tx-dma-bins-reset $(reset_flag));" \
	     "dma-bus-levels $(levels_flag), bus levels sent (RX, tx0 ...): $(bus_levels | cut -d' ' -f2-)"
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

# Configure the final TX layout before attaching the PHY. Boot installs RX
# steering during PHY training while forwarding remains disabled.
queues() {
	[ "$(cat "$CPSW_PARAMS/q8_layout" 2>/dev/null)" = Y ] ||
		die "strict priority needs ethcap 0014 and ti_am65_cpsw_nuss.q8_layout=1 before shaping"
	[ "$SHAPER" = cbs ] || die "AVB_SHAPER=$SHAPER: strict priority shapes class A with cbs only"
	[ -d "/sys/class/net/$IF" ] || die "no $IF: the ethcap device tree not booted, or the CPSW probe failed (dmesg)"
	l=$(layout)
	ntc=${l%%|*}; r=${l#*|}
	map=${r%%|*}; r=${r#*|}
	queues=${r%%|*}
	link_prepare "$ntc"
	tc qdisc del dev "$IF" root 2>/dev/null || true
	rm -f "$CLASS_A_FILE"
	if cbs_start "$ntc" "$map" "$queues"; then
		echo "avb-shaper: $IF num_tc $ntc, class A cbs at $(cat "$CLASS_A_FILE")," \
		     "$(class_a_kbps) kbit/s until SRP's idle slope (prio $A_PRIO)," \
		     "shared queue prio ATDECC > interactive > bulk, ring limit $BE_BQL_BYTES B"
		return 0
	fi
	die "$IF refused the strict-priority qdiscs or the class-A CBS offload; it cannot qualify without them"
}

attach() {
	if [ "$(pause_params)" != "off off off" ]; then
		ethtool -A "$IF" autoneg off rx off tx off || die "ethtool -A $IF autoneg off rx off tx off refused"
	fi
	[ "$(pause_params)" = "off off off" ] || die "$IF MAC PAUSE is still enabled"
	ip link set "$IF" up || die "ip link set $IF up refused"
	phy_prepare
	vlan_up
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
		echo "shaper: none"
	fi
	echo "p0-rx-ptype-rrobin: $(priv_rrobin)  tx-dma-strict-bins: $(priv_flag tx-dma-strict-bins)" \
	     "tx-dma-bins-reset: $(priv_flag tx-dma-bins-reset)  TX channels: $(tx_channels)"
	echo "DMA scheduling bins (sent, tx0 tx1 ...; not a readback): $(sched_bins)"
	echo "dma-bus-levels: $(priv_flag dma-bus-levels)  bus levels (sent, RX, tx0 tx1 ...; not a readback): $(bus_levels)"
	echo "shared ring limit: $(cat "$(bql_file)" 2>/dev/null) B"
	echo "advertised: $(advertised)"
	echo "pause (autonegotiate rx tx): $(pause_params)"
	tc -s qdisc show dev "$IF"
	if [ -d "/sys/class/net/$VIF" ]; then ip -d link show "$VIF"; else echo "no $VIF"; fi
}

case "${1:-status}" in
start)  queues; attach ;;
queues) queues ;;
attach) attach ;;
resume-phy) phy_prepare ;;
admitted) mask=$(policy_mask) && [ "$(cat "$policy_file")" = "armed $mask" ] ;;
admit)  mask=$(policy_mask) && [ -e "$policy_file" ] && printf '%u %s %u %u %u %u %u\n' "${2:?missing open id}" "$mask" "${AVB_NAPI_RX_FLOW:-2}" "${AVB_NETCTL_RX_FLOW:-5}" \
	    "${AVB_MRP_RX_FLOW:-6}" "${AVB_AVDECC_RX_FLOW:-4}" "${AVB_INTERACTIVE_RX_FLOW:-7}" > "$policy_file" &&
	[ "$(cat "$policy_file")" = "armed $mask" ] || fail_closed "driver refused strict port admission"
	read -r uptime _ < /proc/uptime && echo "avb-shaper: k$uptime $IF armed $mask" ;;
stop)   stop ;;
status) status ;;
layout) layout ;;
verify) verify ;;
*) echo "usage: $0 {start|queues|attach|admit|admitted|stop|status|layout|verify}" >&2; exit 1 ;;
esac
