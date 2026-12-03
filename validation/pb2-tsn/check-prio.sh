#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Q8 live/saved readback. Requires eight RX/TX queues, q8_layout=Y,
# zc_rx_flows=4, dscp_map=N, hardware mqprio, one CBS on 100:8, the Q8
# protocol filters and steering rules, FIFO7/5/3 activity, no protected FIFO
# drops, and every RX/TX NAPI policy, priority and affinity.
# usage: check-prio.sh [--dev eth0] [--interval 10] [--expect-class-a]
#                      [--expect-avdecc] [--files DIR] [--self-test]
# --files uses layout/qdisc/filters/rules/napi/params/channels/privflags.txt,
# registers.txt (od -An -v -tu4 of ethtool raw dump), dscp.txt, stats-before/after.txt and irq-before/after.txt. napi rows:
#   rx|tx QUEUE pid PID policy POLICY prio PRIORITY cpu CPU
# Exit 0 pass, 1 wrong state, 2 missing inputs or usage.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
SELF=$HERE/$(basename "$0")
ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi
DEV=eth0
INTERVAL=10
EXPECT_A=no
EXPECT_AVDECC=no
FILES=
NAPI_PRIO=${AVB_NAPI_PRIO:-68}
NETCTL_NAPI_PRIO=${AVB_NAPI_NETCTL_PRIO:-66}
MRP_NAPI_PRIO=${AVB_NAPI_MRP_PRIO:-58}
AVDECC_NAPI_PRIO=${AVB_NAPI_AVDECC_PRIO:-39}
BE_NAPI_PRIO=${AVB_NAPI_BE_PRIO:-1}
A_RX=${AVB_NAPI_RX_FLOW:-2}
NETCTL_RX=${AVB_NETCTL_RX_FLOW:-5}
AVDECC_RX=${AVB_AVDECC_RX_FLOW:-4}

usage() { sed -n '/^# usage:/,/^# Exit/p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

judge() { # <dir>
	d=$1
	bad=0
	awk -f "$HERE/check-q8-regs.awk" "$d/registers.txt" || bad=1
	# the root mqprio against the layout avb-shaper.sh sets ("<num_tc>|<map>|<queues>|...")
	awk -v layout="$(cat "$d/layout.txt")" '
		BEGIN {
			split(layout, l, "|"); ntc = l[1]
			nm = split(l[2], m, " "); map = ""; for (i = 1; i <= nm; i++) map = map " " m[i]
			nq = split(l[3], q, " "); queues = ""
			for (i = 1; i <= nq; i++) { split(q[i], co, "@"); queues = queues " (" co[2] ":" co[2] + co[1] - 1 ")" }
			sr["100:8"] = 1
		}
		/^qdisc mqprio / && / root / { root = 1; if ($0 ~ / offloaded/) off = 1
			for (i = 1; i <= NF; i++) {
				if ($i == "tc") n = $(i + 1)
				if ($i == "map") { got = ""; for (j = i + 1; j <= NF; j++) got = got " " $j }
			}
		}
		root && /queues:/ { s = $0; sub(/^[ \t]*queues:/, "", s); gsub(/\(/, " (", s); gsub(/[ \t]+/, " ", s)
			sub(/ $/, "", s); gotq = s }
		/^qdisc cbs / { for (i = 1; i <= NF; i++) if ($i == "parent") p = $(i + 1)
			if (p in sr) { cbs[p] = 1; if ($0 ~ /offload 1/) cbsoff[p] = 1 } else stray = stray " " p }
		END {
			bad = 0
			ok = ntc == 8 && root && off && n == ntc && got == map && gotq == queues
			printf "egress: root mqprio %s, offloaded %s, tc %s (want %s)%s\n", root ? "yes" : "NO", off ? "yes" : "NO", \
				n == "" ? "-" : n, ntc, ok ? "" : " WRONG"
			printf "egress:   map%s (want%s)\negress:   queues%s (want%s)\n", got, map, gotq, queues
			if (!ok) bad = 1
			for (p in sr) {
				printf "egress: cbs on %s (%s) %s, offload %s\n", p, p == "100:8" ? "class A, queue 7" : "class B, queue 2", \
					(p in cbs) ? "yes" : "NO", (p in cbsoff) ? "yes" : "NO"
				if (!(p in cbs) || !(p in cbsoff)) bad = 1
			}
			if (stray != "") { print "egress: cbs on" stray ", not an SR class queue WRONG"; bad = 1 }
			exit bad
		}' "$d/qdisc.txt" || bad=1
	awk '
		/^filter / && / pref / { for (i = 1; i <= NF; i++) if ($i == "pref") p = $(i + 1); seen[p] = 1 }
		/priority/ && /skbedit/ {for(i=1;i<=NF;i++)if($i=="priority") {v=$(i+1);sub(/^:/,"",v);act[p]=v=="none"?0:v}}
		/Sent [0-9]+ bytes [0-9]+ pkt/ && p != "" && !(p in pkt) { for (i = 1; i <= NF; i++) if ($i == "pkt") pkt[p] = $(i - 1) }
		END {
			bad = 0
			n = split("48001=untagged:0 48002=tagged-not-SR:0 48003=gPTP:7 48004=ATDECC/MAAP:6 48005=MRP:4 48006=interactive-IPv4:1 48007=interactive-IPv6:1", w, " ")
			for (i = 1; i <= n; i++) {
				split(w[i], kv, "="); split(kv[2], np, ":")
				printf "egress: avb-prio.sh filter pref %s (%s -> priority %s) %s, %s frames so far\n", kv[1], np[1], np[2], \
					(kv[1] in seen) ? "present" : "MISSING", (kv[1] in pkt) ? pkt[kv[1]] : "-"
				if (!(kv[1] in seen) || !(kv[1] in act) || act[kv[1]] != np[2]) {print "egress: missing/wrong skbedit action WRONG"; bad = 1}
			}
			exit bad
		}' "$d/filters.txt" || bad=1
	# the steering rules: by EtherType and PCP (ethcap 0013), the DSCP map off; else by destination (0008)
	dscp=absent
	[ -r "$d/dscp.txt" ] && dscp=$(cat "$d/dscp.txt")
	awk -v netctl="$NETCTL_RX" -v avdecc="$AVDECC_RX" -v a="$A_RX" -v dscp="$dscp" '
		/^Filter:/ { loc = $2; mac = ""; et = ""; vlan = "" }
		/Dest MAC addr:/ && $6 == "00:00:00:00:00:00" { mac = tolower($4) }
		/^[ \t]*Ethertype:/ && $4 == "0x0" { et = tolower($2) }
		/^[ \t]*VLAN:/ && $4 == "0x1fff" { vlan = "/" $2 }
		/Action: Direct to queue/ {
			if (mac != "") flow[mac] = $NF
			else if (et != "") { ne++; eflow[et vlan] = $NF; eloc[et vlan] = loc }
		}
		END {
			bad = 0
			if (ne) {
				n = split("0x22f0/0x6000=" a "=class-A 0x22f0/0x4000=" 3 "=reserved-B 0x88f7=" netctl "=gPTP 0x22ea=" 6 \
					"=MSRP 0x88f5=" 6 "=MVRP 0x22f0=" avdecc "=ATDECC/MAAP 0x800/0x2000=7=interactive-IP4 0x86dd/0x2000=7=interactive-IP6", w, " ")
				for (i = 1; i <= n; i++) {
					split(w[i], kv, "=")
					ok = (kv[1] in eflow) && eflow[kv[1]] == kv[2]
					printf "ingress: rule EtherType %s (%s) -> RX flow %s (want %s)%s\n", kv[1], kv[3], \
						(kv[1] in eflow) ? eflow[kv[1]] : "-", kv[2], ok ? "" : " WRONG"
					if (!ok) bad = 1
				}
				# a lower location wins: AVTP at PCP 3 and 2 before the rest of AVTP
				for (s = 1; s <= 2; s++) {
					k = s == 1 ? "0x22f0/0x6000" : "0x22f0/0x4000"
					if ((k in eloc) && ("0x22f0" in eloc) && eloc[k] + 0 > eloc["0x22f0"] + 0) {
						printf "ingress: rule %s at %s comes after ATDECC'\''s at %s: the streams land on flow %s WRONG\n", \
							k, eloc[k], eloc["0x22f0"], avdecc
						bad = 1
					}
				}
				ok = dscp == "N"
				printf "ingress: DSCP map %s (want N: IP stays on flow 1 whatever its DSCP)%s\n", dscp, ok ? "" : " WRONG"
				if (!ok) bad = 1
				exit bad
			}
			n = split("01:80:c2:00:00:0e=" netctl " 01:80:c2:00:00:21=" netctl " 91:e0:f0:01:00:00=" avdecc \
				" 91:e0:f0:00:ff:00=" avdecc, w, " ")
			for (i = 1; i <= n; i++) {
				split(w[i], kv, "=")
				ok = (kv[1] in flow) && flow[kv[1]] == kv[2]
				printf "ingress: rule %s -> RX flow %s (want %s)%s\n", kv[1], (kv[1] in flow) ? flow[kv[1]] : "-", kv[2], \
					ok ? "" : " WRONG"
				if (!ok) bad = 1
			}
			print "ingress: Q8 requires EtherType rules WRONG"; bad = 1
			exit bad
		}' "$d/rules.txt" || bad=1
	# the port FIFO each level leaves from: its class's number (avb-shaper.sh)
	awk -v ea="$EXPECT_A" -v ed="$EXPECT_AVDECC" -v ntc="$(cut -d'|' -f1 "$d/layout.txt")" '
		FNR == 1 { f++ }
		{ k = $1; sub(/:$/, "", k) }
		k ~ /^tx_pri[0-7](_drop)?$/ { v[f, k] = $2 + 0 }
		END {
			bad = 0
			name[0] = "bulk"; name[1] = "interactive"; name[2] = "reserved"; name[3] = "ATDECC/MAAP"
			name[4] = "MRP"; name[5] = "gPTP"; name[6] = "spare"; name[7] = "AAF+CRF"; a = 7
			must[5] = 1; must[3] = (ed == "yes"); must[a] = (ea == "yes")
			for (p = 0; p < ntc; p++) {
				dt = v[2, "tx_pri" p] - v[1, "tx_pri" p]
				dd = v[2, "tx_pri" p "_drop"] - v[1, "tx_pri" p "_drop"]
				st = ""
				if (must[p] && dt <= 0) { st = " NOT MOVING"; bad = 1 }
				if (!(1 SUBSEP "tx_pri" p in v) || !(2 SUBSEP "tx_pri" p in v)) {st = st " MISSING"; bad = 1}
				if ((p == 2 || p == 6) && dt != 0) {st = st " SPARE ACTIVE"; bad = 1}
				if (p > 0 && dd > 0) { st = st " DROPS"; bad = 1 }
				printf "egress: port FIFO tx_pri%d (%s) +%d frames, +%d drops%s\n", p, name[p], dt, dd, st
			}
			exit bad
		}' "$d/stats-before.txt" "$d/stats-after.txt" || bad=1
	awk -v ed="$EXPECT_AVDECC" -v netctl="$NETCTL_RX" -v avdecc="$AVDECC_RX" '
		FNR == 1 { f++ }
		$1 ~ /^[0-9]+:$/ && $NF ~ /ethernet-rx[0-9]+$/ {
			q = $NF; sub(/.*-rx/, "", q); n = 0
			for (i = 2; i <= NF && $i ~ /^[0-9]+$/; i++) n += $i
			c[f, q] = n
		}
		END {
			bad = 0
			for (q = 0; q < 8; q++) {
				d = c[2, q] - c[1, q]; st = ""
				if ((q == netctl || (q == avdecc && ed == "yes")) && d <= 0) { st = " NOT MOVING"; bad = 1 }
				printf "ingress: RX flow %d +%d interrupts%s\n", q, d, st
			}
			exit bad
		}' "$d/irq-before.txt" "$d/irq-after.txt" || bad=1
	awk -v gp="$NETCTL_NAPI_PRIO" -v mrp="$MRP_NAPI_PRIO" -v hi="$NAPI_PRIO" -v mid="$AVDECC_NAPI_PRIO" -v lo="$BE_NAPI_PRIO" -v a="$A_RX" -v netctl="$NETCTL_RX" \
	    -v avdecc="$AVDECC_RX" '
		$1 == "rx" { flow = $2; pol = $6; pr = $8
			want = lo; role = "best effort"
			if (flow == a) { want = hi; role = "class A" } else if (flow == netctl) { want = gp; role = "gPTP" }
			else if (flow == 6) { want = mrp; role = "MRP" }
			else if (flow == 7) { want = 2; role = "interactive" }
			else if (flow == avdecc) { want = mid; role = "ATDECC" }
			cpu = flow == a ? 2 : 0
			ok = (pol == 1 && pr == want && $10 == cpu && !(flow in present))
			present[flow] = 1
			printf "CPU: RX flow %s (%s) NAPI pid %s policy %s priority %s (want SCHED_FIFO %d)%s\n", flow, role, $4, pol, \
				pr, want, ok ? "" : " WRONG"
			seen++; if (!ok) bad = 1 }
		END { if (seen != 8) { print "CPU: " seen + 0 " RX flows named, want 8 WRONG"; bad = 1 } exit bad }' "$d/napi.txt" ||
		bad=1
	awk '
		$1 == "tx" {
			q=$2; want=1; cpu=0
			if(q==7){want=68;cpu=1}else if(q==6)want=66
			else if(q==5)want=58;else if(q==4)want=39;else if(q==1)want=2
			ok=($6==1 && $8==want && $10==cpu && !(q in seen))
			seen[q]=1;n++;if(!ok)bad=1
			printf "CPU: TX %d pid %s policy %s prio %s cpu %s%s\n",q,$4,$6,$8,$10,ok?"":" WRONG"
		}
		END {if(n!=8){print "CPU: missing TX NAPI rows WRONG";bad=1}exit bad}
	' "$d/napi.txt" || bad=1
	awk '
		$1=="irq" {
			name=$4; role=name;sub(/^.*ethernet-/,"",role)
			ok=role ~ /^(rx|tx)[0-7]$/ && !(role in seen) && $6 ~ /^[0-9,-]+$/ && $8 ~ /^[0-9,-]+$/ && $10=="none"
			seen[role]=1;n++;if(!ok)bad=1
			printf "IRQ: %s irq %s requested CPUs %s effective CPUs %s threads %s%s\n",name,$2,$6,$8,$10,ok?"":" WRONG"
		}
		END {if(n!=16){print "IRQ: need all 16 DMA affinities WRONG";bad=1}exit bad}
	' "$d/napi.txt" || bad=1
	if [ "$(cat "$d/params.txt" 2>/dev/null)" != "8 4 N Y" ]; then
		echo "kernel: require rx_flows=8 zc_rx_flows=4 dscp_map=N q8_layout=Y WRONG"; bad=1
	fi
	if ! grep -Eq 'p0-rx-ptype-rrobin[[:space:]]*:[[:space:]]*off' "$d/privflags.txt"; then
		echo "kernel: host-port round robin must be off WRONG"; bad=1
	fi
	if ! awk '/Current hardware settings/{c=1} c && /^TX:/{ok=$2==8} END{exit !ok}' "$d/channels.txt"; then
		echo "kernel: TX channels must be 8 WRONG"; bad=1
	fi
	if [ "$bad" -eq 0 ]; then echo "RESULT: PASS"; else echo "RESULT: FAIL"; fi
	return "$bad"
}

self_test() {
	rc=0
	for c in q8-pass:0 q8-fail-layout:1 q8-fail-nocbs:1 q8-fail-drops:1 q8-fail-steer:1 q8-fail-napi:1 q8-fail-affinity:1 q8-fail-dscp:1 q8-fail-registers:1 pass:2 pass-ethertype:2; do
		s=${c%:*}; w=${c#*:}
		AVB_ENV=/dev/null sh "$SELF" --files "$HERE/samples/prio-$s" --expect-class-a --expect-avdecc >/dev/null 2>&1
		r=$?
		if [ "$r" -eq "$w" ]; then echo "check-prio self-test: prio-$s -> exit $r ok"
		else echo "check-prio self-test: prio-$s -> exit $r, want $w WRONG"; rc=1; fi
	done
	exit "$rc"
}

while [ $# -gt 0 ]; do
	case "$1" in
	--dev)            DEV=${2:?}; shift ;;
	--interval)       INTERVAL=${2:?}; shift ;;
	--expect-class-a) EXPECT_A=yes ;;
	--expect-avdecc)  EXPECT_AVDECC=yes ;;
	--files)          FILES=${2:?}; shift ;;
	--self-test)      self_test ;;
	-h|--help)        usage ;;
	*) echo "check-prio: unknown argument $1" >&2; usage ;;
	esac
	shift
done

if [ -n "$FILES" ]; then
	for f in layout.txt qdisc.txt filters.txt rules.txt stats-before.txt stats-after.txt irq-before.txt irq-after.txt \
	    napi.txt params.txt channels.txt privflags.txt registers.txt; do
		[ -r "$FILES/$f" ] || { echo "check-prio: missing $FILES/$f" >&2; exit 2; }
	done
	judge "$FILES"
	exit $?
fi

for t in tc ethtool od milan-napi avb-shaper.sh; do
	command -v "$t" >/dev/null 2>&1 || { echo "check-prio: $t missing" >&2; exit 2; }
done
T=$(mktemp -d "${TMPDIR:-/tmp}/check-prio.XXXXXX") || exit 2
trap 'rm -rf "$T"' EXIT
trap 'exit 1' INT TERM
avb-shaper.sh layout > "$T/layout.txt" || exit 2
tc qdisc show dev "$DEV" > "$T/qdisc.txt"
tc -s filter show dev "$DEV" egress > "$T/filters.txt"
ethtool -n "$DEV" > "$T/rules.txt" 2>&1
cat /sys/module/ti_am65_cpsw_nuss/parameters/dscp_map > "$T/dscp.txt" 2>/dev/null || echo absent > "$T/dscp.txt"
AVB_INTERFACE="$DEV" avb-irq.sh readback > "$T/napi.txt"
params=/sys/module/ti_am65_cpsw_nuss/parameters
echo "$(cat "$params/rx_flows") $(cat "$params/zc_rx_flows") $(cat "$params/dscp_map") $(cat "$params/q8_layout")" > "$T/params.txt"
ethtool -d "$DEV" raw on > "$T/registers.bin" || exit 2
od -An -v -tu4 "$T/registers.bin" > "$T/registers.txt"
ethtool -l "$DEV" > "$T/channels.txt"
ethtool --show-priv-flags "$DEV" > "$T/privflags.txt"
ethtool -S "$DEV" > "$T/stats-before.txt"
cat /proc/interrupts > "$T/irq-before.txt"
sleep "$INTERVAL"
ethtool -S "$DEV" > "$T/stats-after.txt"
cat /proc/interrupts > "$T/irq-after.txt"
judge "$T"
