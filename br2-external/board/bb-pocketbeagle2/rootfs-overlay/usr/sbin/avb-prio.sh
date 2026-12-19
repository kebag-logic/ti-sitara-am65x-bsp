#!/bin/sh
# Classify the AVB interface's traffic in the owner's order, at the NIC.
# Usage: avb-prio.sh [start|stop|status] (default: status).
# Inputs: AVB_ENV; tc and ethtool; root is required for start and stop.
# Outputs: the egress filters and receive steering rules, and their counters.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Q8: AAF+CRF > gPTP > MRP > ATDECC/MAAP > interactive > bulk.
# The ALE has no AVTP subtype or transport-port match. Class A is AVTP/PCP3.
# RX interactive is IP/PCP1; untagged IP (ssh included) remains on bulk flow 1.
# TX recognizes local untagged SSH, ICMP and NTP by protocol/port, never DSCP.
# Relay filters run later and return all forwarded non-ATDECC traffic to bulk.
# Requires ethcap 0013; no destination-only fallback for Q8.

set -e

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

IF=${AVB_INTERFACE:-eth0}
NETCTL_PRIO=${AVB_NETCTL_PRIO:-7}
AVDECC_PRIO=${AVB_AVDECC_PRIO:-6}
NETCTL_FLOW=${AVB_NETCTL_RX_FLOW:-5}
MRP_FLOW=${AVB_MRP_RX_FLOW:-6}
INTERACTIVE_FLOW=${AVB_INTERACTIVE_RX_FLOW:-7}
AVDECC_FLOW=${AVB_AVDECC_RX_FLOW:-4}
STREAM_FLOW=${AVB_NAPI_RX_FLOW:-2}
LOC=${AVB_PRIO_RULE_LOC:-15}
STEER=${AVB_PRIO_STEER:-auto}
# where a kernel with ethcap-patches/0013 shows its dscp_map
CPSW_PARAMS=${AVB_CPSW_PARAMS:-/sys/module/ti_am65_cpsw_nuss/parameters}
TC=${AVB_TC:-tc}
ETHTOOL=${AVB_ETHTOOL:-ethtool}

# Classic BPF from validation/pb2-tsn/prio_bpf.py: "prio_bpf.py NAME" prints
# a program, "prio_bpf.py --list NAME" its listing (docs/traffic-priority.md).
# prio_bpf.py [--list] UNTAGGED
BPF_UNTAGGED="8,32 0 0 4294963248,21 0 5 0,40 0 0 12,21 3 0 33024,21 2 0 34984,21 0 0 0,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] TAGGED_NOT_SR
BPF_TAGGED_NOT_SR="13,32 0 0 4294963248,21 2 0 0,32 0 0 4294963244,21 4 4 0,40 0 0 12,21 1 0 33024,21 0 5 34984,40 0 0 14,116 0 0 13,21 2 0 3,21 1 0 2,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] NETCTL
BPF_NETCTL="45,32 0 0 4294963248,21 18 0 0,32 0 0 4294963244,116 0 0 13,21 39 0 3,21 38 0 2,40 0 0 12,21 3 0 33024,21 2 0 34984,21 33 0 35063,21 33 33 0,40 0 0 14,116 0 0 13,21 30 0 3,21 29 0 2,40 0 0 16,21 27 0 33024,21 26 0 34984,21 24 0 35063,21 24 24 0,40 0 0 12,21 3 0 33024,21 2 0 34984,21 19 0 35063,21 19 19 0,40 0 0 14,116 0 0 13,21 16 0 3,21 15 0 2,40 0 0 16,21 3 0 33024,21 2 0 34984,21 10 0 35063,21 10 10 0,40 0 0 18,116 0 0 13,21 7 0 3,21 6 0 2,40 0 0 20,21 4 0 33024,21 3 0 34984,21 1 0 35063,21 1 1 0,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] MRP
BPF_MRP="55,32 0 0 4294963248,21 22 0 0,32 0 0 4294963244,116 0 0 13,21 49 0 3,21 48 0 2,40 0 0 12,21 5 0 33024,21 4 0 34984,21 43 0 8938,21 42 0 35061,21 41 0 35062,21 41 41 0,40 0 0 14,116 0 0 13,21 38 0 3,21 37 0 2,40 0 0 16,21 35 0 33024,21 34 0 34984,21 32 0 8938,21 31 0 35061,21 30 0 35062,21 30 30 0,40 0 0 12,21 5 0 33024,21 4 0 34984,21 25 0 8938,21 24 0 35061,21 23 0 35062,21 23 23 0,40 0 0 14,116 0 0 13,21 20 0 3,21 19 0 2,40 0 0 16,21 5 0 33024,21 4 0 34984,21 14 0 8938,21 13 0 35061,21 12 0 35062,21 12 12 0,40 0 0 18,116 0 0 13,21 9 0 3,21 8 0 2,40 0 0 20,21 6 0 33024,21 5 0 34984,21 3 0 8938,21 2 0 35061,21 1 0 35062,21 1 1 0,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] AVDECC
BPF_AVDECC="70,32 0 0 4294963248,21 28 0 0,32 0 0 4294963244,116 0 0 13,21 64 0 3,21 63 0 2,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 59 8944,48 0 0 14,21 56 0 250,21 55 0 251,21 54 0 252,21 53 0 254,21 53 53 0,40 0 0 14,116 0 0 13,21 50 0 3,21 49 0 2,40 0 0 16,21 47 0 33024,21 46 0 34984,21 0 45 8944,48 0 0 18,21 42 0 250,21 41 0 251,21 40 0 252,21 39 0 254,21 39 39 0,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 35 8944,48 0 0 14,21 32 0 250,21 31 0 251,21 30 0 252,21 29 0 254,21 29 29 0,40 0 0 14,116 0 0 13,21 26 0 3,21 25 0 2,40 0 0 16,21 8 0 33024,21 7 0 34984,21 0 21 8944,48 0 0 18,21 18 0 250,21 17 0 251,21 16 0 252,21 15 0 254,21 15 15 0,40 0 0 18,116 0 0 13,21 12 0 3,21 11 0 2,40 0 0 20,21 9 0 33024,21 8 0 34984,21 0 7 8944,48 0 0 22,21 4 0 250,21 3 0 251,21 2 0 252,21 1 0 254,21 1 1 0,6 0 0 1,6 0 0 0"

PREF_BE=48001
PREF_TAGGED=48002
PREF_NETCTL=48003
PREF_AVDECC=48004

die() { echo "avb-prio: $*" >&2; exit 1; }

# tc's skbedit reads a priority as a class id: hexadecimal
hexprio() { printf '%x' "$1"; }

# the kind of steering rules: ethertype (ethcap-patches/0013), dst (0008) or no
steer_kind() {
	case "$STEER" in
	auto|yes|ethertype) [ -e "$CPSW_PARAMS/dscp_map" ] || die "Q8 needs ethcap 0013"; echo ethertype ;;
	*) die "Q8 requires EtherType steering" ;;
	esac
}

# the steering rules of a kind: "<location> <what> <flow> <ethtool's match words>"
# No rule matches PCP 2: under strict priority the port gives untagged non-IP
# frames priority 2 (ethcap 0031), and such a rule ahead of ATDECC/MAAP's
# would take untagged ATDECC; tagged PCP 2 AVTP goes with ATDECC/MAAP.
rules() {
	case "$1" in
	ethertype)
		echo "$LOC class-A $STREAM_FLOW proto 0x22f0 vlan 0x6000 m 0x1fff"
		echo "$((LOC + 1)) gPTP $NETCTL_FLOW proto 0x88f7"
		echo "$((LOC + 2)) MSRP $MRP_FLOW proto 0x22ea"
		echo "$((LOC + 3)) MVRP $MRP_FLOW proto 0x88f5"
		echo "$((LOC + 4)) ATDECC/MAAP $AVDECC_FLOW proto 0x22f0"
		echo "$((LOC + 5)) interactive-IPv4 $INTERACTIVE_FLOW proto 0x0800 vlan 0x2000 m 0x1fff"
		echo "$((LOC + 6)) interactive-IPv6 $INTERACTIVE_FLOW proto 0x86dd vlan 0x2000 m 0x1fff"
		echo "$((LOC + 7)) MMRP $MRP_FLOW proto 0x88f6" ;;
	esac
}

# every location either kind takes, and one more: a kernel update can change
# the kind, and an earlier release had a ninth rule
steer_clear() {
	for i in 0 1 2 3 4 5 6 7 8; do
		$ETHTOOL -N "$IF" delete "$((LOC + i))" 2>/dev/null || true
	done
}

egress_add() { # <pref> <bytecode> <priority> <what>
	$TC filter replace dev "$IF" egress pref "$1" protocol all bpf bytecode "$2" \
		action skbedit priority "$(hexprio "$3")" continue
	echo "avb-prio: $IF egress pref $1: $4 -> skb priority $3"
}

egress_start() {
	# A reopened netdev can retain clsact. Clear our handles while the
	# strict MAC is held, including BPF handles auto-assigned by tc.
	if $TC qdisc show dev "$IF" | grep -q "qdisc clsact"; then
		for pref in 48001 48002 48003 48004 48005 48006 48007; do
			$TC filter del dev "$IF" egress pref "$pref" 2>/dev/null || true
		done
	else
		$TC qdisc add dev "$IF" clsact
	fi
	egress_add "$PREF_BE" "$BPF_UNTAGGED" 0 "untagged"
	egress_add "$PREF_TAGGED" "$BPF_TAGGED_NOT_SR" 0 "tagged, PCP neither 3 nor 2"
	egress_add "$PREF_NETCTL" "$BPF_NETCTL" "$NETCTL_PRIO" "gPTP"
	egress_add "$PREF_AVDECC" "$BPF_AVDECC" "$AVDECC_PRIO" "ADP, AECP, ACMP, MAAP"
	egress_add 48005 "$BPF_MRP" 4 "MSRP, MVRP, MMRP"
	# One preference, distinct flower handles. Only untagged IP; fragmented
	# or extension-header packets that flower cannot parse stay best effort.
	for proto in ip ipv6; do
		icmp=1; pref=48006; [ "$proto" = ip ] || { icmp=0x3a; pref=48007; }
		$TC filter add dev "$IF" egress pref "$pref" protocol "$proto" flower skip_hw \
			ip_proto "$icmp" action skbedit priority 1 continue
		for dir in src_port dst_port; do
			$TC filter add dev "$IF" egress pref "$pref" protocol "$proto" flower skip_hw \
				ip_proto tcp "$dir" 22 action skbedit priority 1 continue
			$TC filter add dev "$IF" egress pref "$pref" protocol "$proto" flower skip_hw \
				ip_proto udp "$dir" 123 action skbedit priority 1 continue
		done
	done
}

steer_start() {
	kind=$(steer_kind)
	[ "$kind" != no ] || { echo "avb-prio: AVB_PRIO_STEER=no: no receive steering"; return 0; }
	steer_clear
	rc=0
	rules "$kind" | {
		while read -r loc what flow match; do
			# $match unquoted: ethtool takes its words
			if $ETHTOOL -N "$IF" flow-type ether $match action "$flow" loc "$loc"; then
				echo "avb-prio: $IF rule $loc: $what ($match) -> RX flow $flow"
			else
				echo "avb-prio: $IF refuses rule $loc ($match -> RX flow $flow): ethcap-patches/0013 ($kind" \
					"rules: 0008 for dst) and rx_flows > $flow?" >&2
				rc=1
			fi
		done
		exit $rc
	}
	if [ "$kind" = ethertype ] && [ "$(cat "$CPSW_PARAMS/dscp_map" 2>/dev/null)" = Y ]; then
		echo "avb-prio: ti_am65_cpsw_nuss.dscp_map=1: unsupported configuration; use the default DSCP map off" >&2
	fi
}

start() {
	[ "$(cat "$CPSW_PARAMS/dscp_map" 2>/dev/null)" = N ] || die "Q8 requires DSCP mapping disabled"
	[ -d "/sys/class/net/$IF" ] || die "no $IF"
	case "$NETCTL_PRIO,$AVDECC_PRIO" in
	*[!0-9,]*|,*|*,) die "AVB_NETCTL_PRIO/AVB_AVDECC_PRIO: numbers" ;;
	esac
	egress_start
	steer_start
}

# Read tc's actual classifiers, including classic BPF instructions and the
# five flower matches per IP family. The optional relay follows them.
check_egress() {
	relay_file=${CONTROL_RELAY_BPF:-/etc/avb/control-relay.bpf}
	adp_file=${CONTROL_RELAY_AVDECC_BPF:-${relay_file%.bpf}-avdecc.bpf}
	relay=""; relay_adp=""
	[ ! -r "$relay_file" ] || read -r relay < "$relay_file"
	[ ! -r "$adp_file" ] || read -r relay_adp < "$adp_file"
	listing=$($TC filter show dev "$IF" egress) || return 1
	printf '%s\n' "$listing" | awk -v relay="$relay" -v relay_adp="$relay_adp" -v be="$BPF_UNTAGGED" -v tagged="$BPF_TAGGED_NOT_SR" \
	    -v ptp="$BPF_NETCTL" -v adp="$BPF_AVDECC" -v mrp="$BPF_MRP" '
		BEGIN {
			code[48001]=be; code[48002]=tagged; code[48003]=ptp; code[48004]=adp; code[48005]=mrp
			split("0 0 7 6 4 1 1", prio)
			# The mirror rejects marked copies. The wire priority selector
			# uses the same ATDECC predicate with the mark test reversed.
			split(relay_adp, ins, ","); marked=relay_adp
			sub(/,69 [0-9]+ 0 1073741824,/, ",69 0 " (ins[1]-3) " 1073741824,", marked)
			relaycode[49150]=marked; relaycode[49152]=relay_adp; relaycode[49153]=relay
			quote=sprintf("%c",39)
		}
		/^filter / {
			p=$5; active=(/ handle /)
			if ($7!="chain" || $8!=0 || !(p>=48001 && p<=48007 || p>=49150 && p<=49153)) bad=1
			if (!active) next
			handles[p]++
			if (p>=49150) {
				if ($3!="all" || handles[p]!=1) bad=1
				if (p==49151) {
					if ($6!="fw" || $10!="0x40000000/0x40000000" || NF!=10) bad=1
				} else if ($6!="bpf" || relaycode[p]=="" ||
				           !index($0, "bytecode " quote relaycode[p] quote)) bad=1
				next
			}
			if (/direct-action|skip_sw|classid|flowid/) bad=1
			key=""; proto=""; port=""
			if (p in code) {
				if ($3 != "all" || $6 != "bpf" || !index($0, "bytecode " sprintf("%c",39) code[p] sprintf("%c",39))) bad=1
			} else if ($6 != "flower" || $3 != (p==48006 ? "ip" : "ipv6")) bad=1
		}
		active && (p==48006 || p==48007) && NF &&
			$1 !~ /^(filter|eth_type|ip_proto|src_port|dst_port|skip_hw|not_in_hw|action|index)$/ { bad=1 }
		active && $1=="ip_proto" { proto=$2 }
		active && ($1=="src_port" || $1=="dst_port") { port=$1 " " $2 }
		active && p>=49150 && $1=="action" {
			i=++actions[p]
			if ($3!=i ":") bad=1
			if (p==49150 && i==1) ok=(NF==7 && $4=="skbedit" && $5=="priority" && $6==":6" && $7=="pipe")
			else if (p==49151 && i==1) ok=(NF==9 && $4=="skbedit" && $5=="queue_mapping" && $6==0 && $7=="priority" && $8=="none" && $9=="pipe")
			else if (p>=49152 && i<=2) ok=($4=="police" && / action continue\/pipe / &&
				(i==1 ? / rate 1Mbit burst 8Kb / : / pkts_rate 500 pkts_burst 16 /))
			else if (p>=49152 && i==3) ok=($0 ~ /mirred \(Egress Mirror to device cr-e\) pipe *$/)
			else ok=(NF==6 && $4=="gact" && $5=="action" && $6=="pass")
			if (!ok) bad=1
			next
		}
		active && $1=="action" {
			val=$6; sub(/^:/,"",val); if (val=="none") val="0"
			if (NF!=7 || $3!="1:" || $4!="skbedit" || $5!="priority" || val!=prio[p-48000] || $7!="continue") bad=1
			if (!(p in code)) {
				key=proto " " port
				if (!(proto==(p==48006 ? "icmp" : "icmpv6") && !port) &&
				    !(proto=="tcp" && port ~ /^(src|dst)_port 22$/) &&
				    !(proto=="udp" && port ~ /^(src|dst)_port 123$/)) bad=1
			}
			if (++seen[p,key] != 1) bad=1
			count[p]++
		}
		END {
			for (p=48001; p<=48007; p++) if (handles[p] != count[p] || count[p] != (p<=48005 ? 1 : 5)) bad=1
			for (p=49150; p<=49153; p++)
				if (handles[p] && actions[p]!=(p<=49151 ? 2 : 4)) bad=1
			exit bad
		}'
}

# The driver accepts EtherType, optional PCP, destination MAC and flow.
# Read back the eight exact matches in their precedence order. A successful
# insertion alone cannot establish that the subsequent ALE replay succeeded.
check_ingress() {
	want=$(rules ethertype | awk '{ proto=$5; sub(/^0x0+/, "0x", proto); print $1,proto,$7,$9,$3 }')
	got=$($ETHTOOL -n "$IF" | awk '
		/^Filter:/ { loc=$2; proto=""; vlan=""; mask="" }
		$1=="Ethertype:" && $4=="0x0" { proto=tolower($2); sub(/^0x0+/, "0x", proto) }
		$1=="VLAN:" { vlan=$2; mask=$4 }
		$1=="Action:" && $2=="Direct" {print loc,proto,vlan,mask,$NF}
	' | sort -n)
	[ "$got" = "$want" ] && [ "$(cat "$CPSW_PARAMS/dscp_map")" = N ]
}

verify() {
	check_egress || die "$IF egress classification differs from the strict policy"
	check_ingress || die "$IF receive steering differs from the strict policy"
}

stop() {
	for p in "$PREF_BE" "$PREF_TAGGED" "$PREF_NETCTL" "$PREF_AVDECC" 48005 48006 48007; do
		$TC filter del dev "$IF" egress pref "$p" 2>/dev/null || true
	done
	[ "$(steer_kind)" = no ] || steer_clear
	echo "avb-prio: $IF egress classification and receive steering removed (clsact and the root qdisc left)"
}

status() {
	kind=$(steer_kind)
	echo "egress: bulk -> 0, SSH/ICMP/NTP -> 1, MRP -> 4, gPTP -> $NETCTL_PRIO, ATDECC/MAAP -> $AVDECC_PRIO"
	$TC -s filter show dev "$IF" egress 2>/dev/null |
		awk '/^filter / { show = / pref 4800[1-7] / } show'
	case "$kind" in
	ethertype) echo "ingress steering by EtherType: AAF+CRF -> flow $STREAM_FLOW, gPTP -> $NETCTL_FLOW, MRP -> $MRP_FLOW, IP/PCP1 -> $INTERACTIVE_FLOW," \
		"ATDECC/MAAP (AECP too) -> flow $AVDECC_FLOW; DSCP map: $(cat "$CPSW_PARAMS/dscp_map" 2>/dev/null)" ;;
	dst) echo "ingress steering by destination: gPTP/MRP -> flow $NETCTL_FLOW, ADP/ACMP/MAAP -> flow $AVDECC_FLOW" ;;
	*) echo "ingress steering: none (AVB_PRIO_STEER=no)" ;;
	esac
	$ETHTOOL -n "$IF" 2>/dev/null || echo "  $IF lists no rules"
}

case "${1:-status}" in
start)  start ;;
verify) verify ;;
stop)   stop ;;
status) status ;;
*) echo "usage: $0 {start|stop|status}" >&2; exit 1 ;;
esac
