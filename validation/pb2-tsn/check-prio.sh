#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Strict-priority live/saved check (docs/traffic-priority.md; ethcap
# 0024-0034 with the device tree's strict layout, q8_layout=Y). Requires eight
# RX flows and four TX channels, the private flags p0-rx-ptype-rrobin off,
# tx-dma-strict-bins on, dma-bus-levels on and tx-dma-bins-reset off; each TX channel alone in a
# PKTDMA scheduling bin and each DMA channel alone on a bus priority level,
# sent in a channel configuration the firmware accepted (ethtool -S, not a
# readback: tx_dma_sched_bins_sent 1, tx0..tx3 in bins 3 2 1 0;
# dma_bus_levels_sent 1, RX at 1, tx0..tx3 at 4 3 2 0), zc_rx_flows=4,
# dscp_map=N, the strict registers (check-q8-regs.awk; FIFO 7's CIR the class
# A cbs idle slope's, its EIR 0), hardware mqprio, one
# CBS on 100:4 (class A) and no other shaper, the shared queue's prio qdisc
# and byte limit, the protocol filters and steering rules (no rule but the
# layout's eight that any owner class's frame can meet, whatever it matches
# on, and the rule each class's frame meets first), FIFO 7/6/4
# activity and FIFOs 0-3 idle, no FIFO drops, every RX/TX NAPI thread at its
# strict and distinct priority and CPU (the best effort, every RX flow no role
# has, at SCHED_OTHER nice AVB_NAPI_BE_NICE when AVB_NAPI_BE_PRIO is 0, the
# default; all at SCHED_FIFO AVB_NAPI_BE_PRIO otherwise, as avb-irq.sh puts
# them), no RPS on the port, and the security accelerator's module not loaded
# (no other PKTDMA channel).
# usage: check-prio.sh [--dev eth0] [--interval 10] [--expect-class-a]
#                      [--expect-avdecc] [--files DIR] [--self-test]
# --files uses layout/qdisc/filters/rules/napi/params/channels/privflags.txt,
# registers.txt (od -An -v -tu4 of ethtool raw dump), cppi_hz.txt if there
# (CPPI_ICLK in Hz, for FIFO 7's CIR; else AVB_CPSW_CPPI_HZ or 250 MHz), dscp.txt, bql.txt (the
# shared queue's limit_max), rps.txt (each RX queue's rps_cpus), modules.txt
# (/proc/modules), stats-before/after.txt and irq-before/after.txt. napi rows:
#   rx|tx QUEUE pid PID policy POLICY prio PRIORITY cpu CPU [nice NICE], nice required at policy 0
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
# the strict layout's NAPI priorities and roles, as the shipped avb.env sets
# them for avb-irq.sh (whose own defaults are Q8's)
NAPI_PRIO=${AVB_NAPI_PRIO:-68}
# class A's TX thread: AVB_NAPI_PRIO when empty (shipped), else alone at it
A_TX_PRIO=${AVB_NAPI_A_TX_PRIO:-$NAPI_PRIO}
NETCTL_NAPI_PRIO=${AVB_NAPI_NETCTL_PRIO:-66}
MRP_NAPI_PRIO=${AVB_NAPI_MRP_PRIO:-58}
AVDECC_NAPI_PRIO=${AVB_NAPI_AVDECC_PRIO:-39}
INTERACTIVE_PRIO=${AVB_NAPI_INTERACTIVE_PRIO:-2}
BE_NAPI_PRIO=${AVB_NAPI_BE_PRIO:-0}
BE_NICE=${AVB_NAPI_BE_NICE:-19}
NETCTL_TX_PRIO=${AVB_NAPI_NETCTL_TX_PRIO:-64}
MRP_TX_PRIO=${AVB_NAPI_MRP_TX_PRIO:-57}
AVDECC_TX_PRIO=${AVB_NAPI_AVDECC_TX_PRIO:-38}
A_RX=${AVB_NAPI_RX_FLOW:-2}
NETCTL_RX=${AVB_NETCTL_RX_FLOW:-5}
MRP_RX=${AVB_MRP_RX_FLOW:-6}
AVDECC_RX=${AVB_AVDECC_RX_FLOW:-4}
INTERACTIVE_RX=${AVB_INTERACTIVE_RX_FLOW:-7}
BE_RX=1  # bulk: untagged IP and every unmatched frame (avb-prio.sh)
BE_BQL_BYTES=${AVB_BE_BQL_BYTES:-3028}
BE_PRIOMAP="2 1 2 2 2 2 0 2 2 2 2 2 2 2 2 2"

usage() { sed -n '/^# usage:/,/^# Exit/p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

judge() { # <dir>
	d=$1
	bad=0
	# FIFO 7's CIR is class A's cbs: its idle slope (kbit/s), at CPPI_ICLK
	idle=$(awk '$1 == "qdisc" && $2 == "cbs" { a = 0; for (i = 3; i < NF; i++) if ($i == "parent" && $(i + 1) == "100:4") a = 1
		if (a) for (i = 3; i < NF; i++) if ($i == "idleslope") { print $(i + 1); exit } }' "$d/qdisc.txt")
	hz=${AVB_CPSW_CPPI_HZ:-250000000}
	[ -r "$d/cppi_hz.txt" ] && hz=$(cat "$d/cppi_hz.txt")
	awk -v idle="$idle" -v hz="$hz" -f "$HERE/check-q8-regs.awk" "$d/registers.txt" || bad=1
	# the root mqprio against the layout avb-shaper.sh sets ("<num_tc>|<map>|<queues>|...")
	awk -v layout="$(cat "$d/layout.txt")" '
		BEGIN {
			split(layout, l, "|"); ntc = l[1]
			nm = split(l[2], m, " "); map = ""; for (i = 1; i <= nm; i++) map = map " " m[i]
			nq = split(l[3], q, " "); queues = ""
			for (i = 1; i <= nq; i++) { split(q[i], co, "@"); queues = queues " (" co[2] ":" co[2] + co[1] - 1 ")" }
			sr["100:4"] = 1
		}
		/^qdisc / { inroot = 0 }
		/^qdisc mqprio / && / root / { root = inroot = 1; if ($0 ~ / offloaded/) off = 1
			for (i = 1; i <= NF; i++) {
				if ($i == "tc") n = $(i + 1)
				if ($i == "map") { got = ""; for (j = i + 1; j <= NF; j++) got = got " " $j }
			}
		}
		# sch_mqprio accepts channel mode only with hw=1. iproute2 7.1
		# omits qopt.hw; sch_mqprio does not set TCQ_F_OFFLOADED.
		inroot && /mode:channel/ { off = 1 }
		root && /queues:/ { s = $0; sub(/^[ \t]*queues:/, "", s); gsub(/\(/, " (", s); gsub(/[ \t]+/, " ", s)
			sub(/ $/, "", s); gotq = s }
		/^qdisc cbs / { for (i = 1; i <= NF; i++) if ($i == "parent") p = $(i + 1)
			if (p in sr) { cbs[p] = 1; if ($0 ~ /offload 1/) cbsoff[p] = 1 } else stray = stray " " p }
		# no other shaper anywhere (owner 12-06: only class A is shaped)
		/^qdisc (tbf|htb|hfsc|cbq|taprio|etf|fq|fq_codel|netem) / { for (i = 1; i <= NF; i++) if ($i == "parent") p = $(i + 1)
			shaper = shaper " " $2 "@" p }
		# the shared queue: prio, three bands, ATDECC/MAAP > interactive > bulk
		/^qdisc prio 10: / && / parent 100:1 / { pr = 1; s = $0; sub(/.*priomap /, "", s); gsub(/[ \t]+/, " ", s)
			sub(/ $/, "", s); prmap = s; if ($0 ~ / bands 3 /) prb = 1 }
		END {
			bad = 0
			ok = ntc == 4 && root && off && n == ntc && got == map && gotq == queues
			printf "egress: root mqprio %s, offloaded %s, tc %s (want %s)%s\n", root ? "yes" : "NO", off ? "yes" : "NO", \
				n == "" ? "-" : n, ntc, ok ? "" : " WRONG"
			printf "egress:   map%s (want%s)\negress:   queues%s (want%s)\n", got, map, gotq, queues
			if (!ok) bad = 1
			ok = pr && prb && prmap == bemap
			printf "egress: shared queue prio 10: on 100:1 %s, 3 bands %s, priomap %s (want %s)%s\n", pr ? "yes" : "NO", \
				prb ? "yes" : "NO", prmap == "" ? "-" : prmap, bemap, ok ? "" : " WRONG"
			if (!ok) bad = 1
			if (shaper != "") { print "egress: other shapers" shaper ": only class A may be shaped WRONG"; bad = 1 }
			for (p in sr) {
				printf "egress: cbs on %s (%s) %s, offload %s\n", p, p == "100:4" ? "class A, queue 3" : "?", \
					(p in cbs) ? "yes" : "NO", (p in cbsoff) ? "yes" : "NO"
				if (!(p in cbs) || !(p in cbsoff)) bad = 1
			}
			if (stray != "") { print "egress: cbs on" stray ", not an SR class queue WRONG"; bad = 1 }
			exit bad
		}' bemap="$BE_PRIOMAP" "$d/qdisc.txt" || bad=1
	b=$(cat "$d/bql.txt" 2>/dev/null)
	if [ "$b" = "$BE_BQL_BYTES" ]; then echo "egress: shared queue tx-0 byte limit $b"
	else echo "egress: shared queue tx-0 byte limit ${b:--} (want $BE_BQL_BYTES) WRONG"; bad=1; fi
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
				n = split("0x22f0/0x6000=" a "=class-A 0x88f7=" netctl "=gPTP 0x22ea=" 6 \
					"=MSRP 0x88f5=" 6 "=MVRP 0x88f6=" 6 "=MMRP 0x22f0=" avdecc "=ATDECC/MAAP 0x800/0x2000=7=interactive-IP4 0x86dd/0x2000=7=interactive-IP6", w, " ")
				for (i = 1; i <= n; i++) {
					split(w[i], kv, "=")
					ok = (kv[1] in eflow) && eflow[kv[1]] == kv[2]
					printf "ingress: rule EtherType %s (%s) -> RX flow %s (want %s)%s\n", kv[1], kv[3], \
						(kv[1] in eflow) ? eflow[kv[1]] : "-", kv[2], ok ? "" : " WRONG"
					if (!ok) bad = 1
				}
				# a lower location wins: class A AVTP (PCP 3) before the rest of AVTP
				k = "0x22f0/0x6000"
				if ((k in eloc) && ("0x22f0" in eloc) && eloc[k] + 0 > eloc["0x22f0"] + 0) {
					printf "ingress: rule %s at %s comes after ATDECC'\''s at %s: the streams land on flow %s WRONG\n", \
						k, eloc[k], eloc["0x22f0"], avdecc
					bad = 1
				}
				# no rule by PCP 2: the port gives untagged non-IP frames priority 2
				# (ethcap 0031), and it would take untagged ATDECC off its flow
				for (k in eflow)
					if (k ~ /\/0x4000$/) {
						printf "ingress: rule %s by PCP 2 would take untagged ATDECC (port priority 2) WRONG\n", k
						bad = 1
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
	# Every rule an owner class's frame can meet: the classifier takes the
	# lowest location whose every key matches, whatever key it is by
	# (destination or source MAC, EtherType, VLAN TCI), and a class's frames
	# have many addresses (streams on any MAAP address, any talker, any VID).
	# A rule is right only if it is one of the strict layout's eight, keys and
	# action alike, or if its exact EtherType (mask 0) is none an owner class
	# or IP has (0x22f0, 0x88f7, 0x22ea, 0x88f5, 0x88f6, 0x0800, 0x86dd), so
	# that it meets none of their frames (ARP, LLDP). Any other rule can take
	# some class's frames off their flow: WRONG, wherever it sits. Then each
	# class's frame is graded on the rule it meets first. An untagged frame
	# meets the VLAN key with its receive priority (ethcap 0031: the port's 2
	# for non-IP, 0 for IP through the all-zero DSCP map). A rule with a key
	# not understood here cannot be graded: WRONG.
	awk -v netctl="$NETCTL_RX" -v avdecc="$AVDECC_RX" -v a="$A_RX" -v mrp="$MRP_RX" -v inter="$INTERACTIVE_RX" '
		function hex(s,   v, i, c) {
			s = tolower(s); sub(/^0x/, "", s); v = 0
			for (i = 1; i <= length(s); i++) { c = index("0123456789abcdef", substr(s, i, 1)); if (!c) return -1; v = v * 16 + c - 1 }
			return v
		}
		# equal on every bit the mask does not set (ethtool: a set mask bit is
		# ignored); b doubles, as BusyBox awk on the board has no "^"
		function eq(p, v, m, bits,   i, b) {
			b = 1
			for (i = 0; i < bits; i++) {
				if (int(m / b) % 2 == 0 && int(p / b) % 2 != int(v / b) % 2) return 0
				b = b * 2
			}
			return 1
		}
		function maceq(p, v, m,   pp, vv, mm, i) {
			split(p, pp, ":"); split(v, vv, ":"); split(m, mm, ":")
			for (i = 1; i <= 6; i++) if (!eq(hex(pp[i]), hex(vv[i]), hex(mm[i]), 8)) return 0
			return 1
		}
		/^Filter:/ { r = ++nr; loc[r] = $2 + 0; next }
		r == "" { next }
		/^[ \t]*Flow Type:/ { next }
		/^[ \t]*Dest MAC addr:/ { dm[r] = $4; dmm[r] = $6; next }
		/^[ \t]*Src MAC addr:/ { sm[r] = $4; smm[r] = $6; next }
		/^[ \t]*Ethertype:/ { et[r] = hex($2); etm[r] = hex($4); next }
		/^[ \t]*VLAN EtherType:/ { if (hex($5) != 65535) { odd[r] = odd[r] " VLAN EtherType" } next }
		/^[ \t]*VLAN:/ { tci[r] = hex($2); tcim[r] = hex($4); next }
		/^[ \t]*User-defined:/ { if (tolower($4) != "0xffffffffffffffff") odd[r] = odd[r] " user-defined"; next }
		/^[ \t]*Action: Direct to queue/ { act[r] = $NF; next }
		/^[ \t]*Action:/ { act[r] = "drop"; next }
		/^[ \t]*[A-Za-z]/ { line = $0; sub(/^[ \t]*/, "", line); odd[r] = odd[r] " " line }
		# <name> <dst> <EtherType> <TCI> <want flow>: the frame the class sends
		function probe(name, dst, ety, t, want,   i, w, ok) {
			w = 0
			for (i = 1; i <= nr; i++) {
				if ((i in dm) && !maceq(dst, dm[i], dmm[i])) continue
				if ((i in sm) && !maceq("02:00:00:00:00:02", sm[i], smm[i])) continue
				if ((i in et) && !eq(ety, et[i], etm[i], 16)) continue
				if ((i in tci) && !eq(t, tci[i], tcim[i], 16)) continue
				if (!w || loc[i] < loc[w]) w = i
			}
			ok = w && act[w] == want
			printf "ingress: %s (to %s, EtherType 0x%04x, TCI 0x%04x) meets %s -> RX flow %s (want %s)%s\n", name, dst, ety, t, \
				w ? "rule " loc[w] : "no rule", w ? act[w] : "by its priority", want, ok ? "" : " WRONG"
			if (!ok) bad = 1
		}
		END {
			bad = 0
			for (i = 1; i <= nr; i++)
				if (odd[i] != "") { printf "ingress: rule %s matches on%s: not graded here WRONG\n", loc[i], odd[i]; bad = 1 }
			# the eight: "<EtherType>/<PCP, - for none>" -> flow
			n = split("22f0/3=" a " 88f7/-=" netctl " 22ea/-=" mrp " 88f5/-=" mrp " 88f6/-=" mrp " 22f0/-=" avdecc \
				" 800/1=" inter " 86dd/1=" inter, x, " ")
			for (k = 1; k <= n; k++) { split(x[k], kv, "="); layout_flow[kv[1]] = kv[2] }
			n = split("22f0 88f7 22ea 88f5 88f6 800 86dd", x, " ")
			for (k = 1; k <= n; k++) owned[x[k]] = 1
			for (i = 1; i <= nr; i++) {
				if (odd[i] != "") continue
				hd = (i in dm) && tolower(dmm[i]) != "ff:ff:ff:ff:ff:ff"
				hs = (i in sm) && tolower(smm[i]) != "ff:ff:ff:ff:ff:ff"
				ht = (i in tci) && tcim[i] != 65535
				exact = (i in et) && etm[i] == 0
				e = exact ? sprintf("%x", et[i]) : ""
				key = ""
				if (exact && !hd && !hs) {
					if (!ht) key = e "/-"
					else if (tcim[i] == 8191) key = e "/" int(tci[i] / 8192)
				}
				if (key != "" && (key in layout_flow) && act[i] == layout_flow[key]) continue
				if (exact && !(e in owned)) continue
				d = ""
				if (hd) d = d " to " dm[i] "/" dmm[i]
				if (hs) d = d " from " sm[i] "/" smm[i]
				if (i in et && etm[i] != 65535) d = d sprintf(" EtherType 0x%x/0x%x", et[i], etm[i])
				if (ht) d = d sprintf(" TCI 0x%04x/0x%04x", tci[i], tcim[i])
				printf "ingress: rule %s (%s, -> %s) is not one of the strict layout'\''s and can meet %s frames WRONG\n", \
					loc[i], d == "" ? " any frame" : substr(d, 2), (i in act) ? act[i] : "?", \
					exact ? "EtherType 0x" e : "owner classes'\''"
				bad = 1
			}
			probe("class A AVTP stream", "91:e0:f0:00:fe:00", 8944, 24578, a)
			probe("gPTP", "01:80:c2:00:00:0e", 35063, 16384, netctl)
			probe("MSRP", "01:80:c2:00:00:0e", 8938, 16384, mrp)
			probe("MVRP", "01:80:c2:00:00:21", 35061, 16384, mrp)
			probe("MMRP", "01:80:c2:00:00:20", 35062, 16384, mrp)
			probe("ATDECC ADP/ACMP", "91:e0:f0:01:00:00", 8944, 16384, avdecc)
			probe("MAAP", "91:e0:f0:00:ff:00", 8944, 16384, avdecc)
			probe("unicast AECP", "02:00:00:00:00:01", 8944, 16384, avdecc)
			probe("interactive IPv4 at PCP 1", "02:00:00:00:00:01", 2048, 8194, inter)
			probe("interactive IPv6 at PCP 1", "33:33:00:00:00:01", 34525, 8194, inter)
			exit bad
		}' "$d/rules.txt" || bad=1
	# the port FIFO each level leaves from: its class's number + 4 (avb-shaper.sh, ethcap 0025)
	awk -v ea="$EXPECT_A" -v ed="$EXPECT_AVDECC" '
		FNR == 1 { f++ }
		{ k = $1; sub(/:$/, "", k) }
		k ~ /^tx_pri[0-7](_drop)?$/ { v[f, k] = $2 + 0 }
		END {
			bad = 0
			for (p = 0; p < 4; p++) name[p] = "unused"
			name[4] = "ATDECC/MAAP, interactive, bulk"; name[5] = "MRP"; name[6] = "gPTP"; name[7] = "AAF+CRF"; a = 7
			must[6] = 1; must[4] = (ed == "yes"); must[a] = (ea == "yes")
			for (p = 0; p < 8; p++) {
				dt = v[2, "tx_pri" p] - v[1, "tx_pri" p]
				dd = v[2, "tx_pri" p "_drop"] - v[1, "tx_pri" p "_drop"]
				st = ""
				if (must[p] && dt <= 0) { st = " NOT MOVING"; bad = 1 }
				if (!(1 SUBSEP "tx_pri" p in v) || !(2 SUBSEP "tx_pri" p in v)) {st = st " MISSING"; bad = 1}
				if (p < 4 && dt != 0) {st = st " UNUSED FIFO ACTIVE"; bad = 1}
				if (dd > 0) { st = st " DROPS"; bad = 1 }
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
	# every NAPI thread at its role's SCHED_FIFO priority, and no two roles on
	# one CPU at the same priority: strict, never round robin or first come.
	# The best effort (bulk on BE_RX, the rest unused) under every SCHED_FIFO
	# thread: with AVB_NAPI_BE_PRIO 0 time-shared at nice BE_NICE, as
	# avb-irq.sh puts it
	awk -v a="$A_RX" -v hi="$NAPI_PRIO" -v netctl="$NETCTL_RX" -v gp="$NETCTL_NAPI_PRIO" -v mrpf="$MRP_RX" \
	    -v mrp="$MRP_NAPI_PRIO" -v avdecc="$AVDECC_RX" -v mid="$AVDECC_NAPI_PRIO" -v inter="$INTERACTIVE_RX" \
	    -v ip="$INTERACTIVE_PRIO" -v be="$BE_RX" -v lo="$BE_NAPI_PRIO" -v gptx="$NETCTL_TX_PRIO" \
	    -v mrptx="$MRP_TX_PRIO" -v avtx="$AVDECC_TX_PRIO" -v benice="$BE_NICE" -v atx="$A_TX_PRIO" '
		$1 == "rx" { flow = $2
			want = lo; role = "best effort, unused"; cpu = 0
			if (flow == a) { want = hi; role = "class A"; cpu = 2 }
			else if (flow == netctl) { want = gp; role = "gPTP" }
			else if (flow == mrpf) { want = mrp; role = "MRP" }
			else if (flow == avdecc) { want = mid; role = "ATDECC" }
			else if (flow == inter) { want = ip; role = "interactive" }
			else if (flow == be) role = "best effort, bulk"
		}
		$1 == "tx" { flow = $2
			want = -1; role = "unused"; cpu = 0
			if (flow == 3) { want = atx; role = "class A"; cpu = 1 }
			else if (flow == 2) { want = gptx; role = "gPTP" }
			else if (flow == 1) { want = mrptx; role = "MRP" }
			else if (flow == 0) { want = avtx; role = "ATDECC/MAAP and best effort" }
		}
		$1 == "rx" || $1 == "tx" {
			if (want > 0) { ok = $6 == 1 && $8 == want; w = "SCHED_FIFO " want }
			else { ok = $6 == 0 && $11 == "nice" && $12 == benice; w = "SCHED_OTHER nice " benice }
			ok = ok && $10 == cpu && flow ~ ($1 == "rx" ? "^[0-7]$" : "^[0-3]$") && !(($1, flow) in present)
			present[$1, flow] = 1; n[$1]++
			if ($6 == 1 && !(lo > 0 && want == lo)) {  # best effort shares its one tier
				if (($10, $8) in tier) {
					printf "CPU: %s %s shares SCHED_FIFO %s on CPU %s with %s WRONG\n", $1, flow, $8, $10, tier[$10, $8]; bad = 1 }
				tier[$10, $8] = $1 " " flow }
			printf "CPU: %s %s (%s) NAPI pid %s policy %s priority %s%s cpu %s (want %s cpu %d)%s\n", toupper($1), \
				flow, role, $4, $6, $8, $11 == "nice" ? " nice " $12 : "", $10, w, cpu, ok ? "" : " WRONG"
			if (!ok) bad = 1 }
		# the readback'"'"'s own verdict: a row it could not pair
		$1 == "unresolved:" || $3 == "unresolved" { print "CPU: readback " $0 " WRONG"; bad = 1 }
		END {
			if (n["rx"] != 8 || n["tx"] != 4) { printf "CPU: %d RX, %d TX NAPI rows, want 8 and 4 WRONG\n", n["rx"], n["tx"]; bad = 1 }
			# exactly RX flows 0 .. 7 and TX channels 0 .. 3, each once
			for (f = 0; f < 8; f++) if (!(("rx", f "") in present)) { print "CPU: RX flow " f " missing WRONG"; bad = 1 }
			for (f = 0; f < 4; f++) if (!(("tx", f "") in present)) { print "CPU: TX " f " missing WRONG"; bad = 1 }
			exit bad }' "$d/napi.txt" || bad=1
	awk '
		$1=="irq" {
			name=$4; role=name;sub(/^.*ethernet-/,"",role)
			# INTA child events have no effective mask or IRQ thread.
			# NAPI rows independently verify scheduled work placement.
			aff=($8 ~ /^[0-9,-]+$/) || ($8=="unavailable" && $12 ~ /^(MSI-)?INTA$/)
			ok=role ~ /^(rx[0-7]|tx[0-3])$/ && !(role in seen) && $6 ~ /^[0-9,-]+$/ && aff && $10=="none"
			seen[role]=1;n++;if(!ok)bad=1
			printf "IRQ: %s irq %s requested CPUs %s effective CPUs %s threads %s%s\n",name,$2,$6,$8,$10,ok?"":" WRONG"
		}
		END {if(n!=12){print "IRQ: need all 12 DMA affinities (8 RX, 4 TX) WRONG";bad=1}exit bad}
	' "$d/napi.txt" || bad=1
	if [ "$(cat "$d/params.txt" 2>/dev/null)" != "8 4 N Y" ]; then
		echo "kernel: require rx_flows=8 zc_rx_flows=4 dscp_map=N q8_layout=Y," \
			"got $(cat "$d/params.txt" 2>/dev/null) WRONG"; bad=1
	fi
	if ! grep -Eq '^p0-rx-ptype-rrobin[[:space:]]*:[[:space:]]*off$' "$d/privflags.txt"; then
		echo "kernel: host-port round robin must be off (p0-rx-ptype-rrobin) WRONG"; bad=1
	fi
	if ! grep -Eq '^tx-dma-strict-bins[[:space:]]*:[[:space:]]*on$' "$d/privflags.txt"; then
		echo "kernel: tx-dma-strict-bins must be on (ethcap 0026, the device tree) WRONG"; bad=1
	fi
	if ! grep -Eq '^dma-bus-levels[[:space:]]*:[[:space:]]*on$' "$d/privflags.txt"; then
		echo "kernel: dma-bus-levels must be on (ethcap 0030, the device tree) WRONG"; bad=1
	fi
	# every bin at reset is BOARD-CHECK B5's bench arm, never the service
	if ! grep -Eq '^tx-dma-bins-reset[[:space:]]*:[[:space:]]*off$' "$d/privflags.txt"; then
		echo "kernel: tx-dma-bins-reset must be off (ethcap 0034; on only for BOARD-CHECK B5's A/B) WRONG"; bad=1
	fi
	# the bins sent in configurations the firmware accepted at channel
	# request (ethtool -S; what the driver sent, not a register readback)
	bins=$(awk -F: '{ k = $1; v = $2; gsub(/[ \t]/, "", k); gsub(/[ \t]/, "", v) }
		k == "tx_dma_sched_bins_sent" { printf "sent %s", v }
		k ~ /^tx[0-9]+_dma_sched_bin_sent$/ { sub(/_dma_sched_bin_sent$/, "", k); printf " %s=%s", k, v }' "$d/stats-after.txt")
	if [ "$bins" != "sent 1 tx0=3 tx1=2 tx2=1 tx3=0" ]; then
		echo "kernel: DMA scheduling bins '${bins:-none}', want 'sent 1 tx0=3 tx1=2 tx2=1 tx3=0' WRONG"; bad=1
	else
		echo "kernel: strict priority, TX channels 3 2 1 0 in PKTDMA bins 0 1 2 3 (sent, firmware accepted the configuration), no other CPSW channel"
	fi
	# the bus priority levels, alike: each DMA channel on a level of its own
	levels=$(awk -F: '{ k = $1; v = $2; gsub(/[ \t]/, "", k); gsub(/[ \t]/, "", v) }
		k == "dma_bus_levels_sent" { printf "sent %s", v }
		k == "rx_dma_bus_level_sent" { printf " rx=%s", v }
		k ~ /^tx[0-9]+_dma_bus_level_sent$/ { sub(/_dma_bus_level_sent$/, "", k); printf " %s=%s", k, v }' "$d/stats-after.txt")
	if [ "$levels" != "sent 1 rx=1 tx0=4 tx1=3 tx2=2 tx3=0" ]; then
		echo "kernel: DMA bus levels '${levels:-none}', want 'sent 1 rx=1 tx0=4 tx1=3 tx2=2 tx3=0' WRONG"; bad=1
	else
		echo "kernel: DMA bus levels: TX 3 at 0, RX at 1, TX 2, 1, 0 at 2, 3, 4 (sent, firmware accepted the configuration)"
	fi
	if ! awk '/Current hardware settings/{c=1} c && /^TX:/{ok=$2==4} END{exit !ok}' "$d/channels.txt"; then
		echo "kernel: TX channels must be 4 WRONG"; bad=1
	fi
	# RPS would hand eth0's frames to a backlog shared by every tier
	if awk '{ v = $0; gsub(/[0,]/, "", v); if (v != "") nz = 1 } END { exit !(nz || NR != 8) }' "$d/rps.txt"; then
		echo "kernel: eth0 RPS on, or not 8 RX queues ($(tr '\n' ' ' < "$d/rps.txt")) WRONG"; bad=1
	fi
	if grep -q '^sa2ul ' "$d/modules.txt"; then
		echo "kernel: sa2ul loaded: a PKTDMA channel in class A's scheduling bin WRONG"; bad=1
	fi
	if [ "$bad" -eq 0 ]; then echo "RESULT: PASS"; else echo "RESULT: FAIL"; fi
	return "$bad"
}

self_test() {
	rc=0
	for c in q8-pass:0 q8-fail-be-fifo:1 q8-fail-be-nonice:1 q8-fail-layout:1 q8-fail-nocbs:1 q8-fail-drops:1 q8-fail-steer:1 q8-fail-napi:1 q8-fail-affinity:1 q8-fail-dscp:1 q8-fail-registers:1 q8-fail-keys:1 \
	    q8-pass-extra-rule:0 q8-fail-rule-dstmac:1 q8-fail-rule-etmask:1 q8-fail-rule-pcp3:1 q8-fail-rule-srcmac:1 \
	    q8-fail-rule-drop:1 q8-fail-rule-unknown:1 q8-fail-bins:1 q8-fail-bins-reset:1 q8-fail-bins-wrong:1 q8-fail-strict-off:1 q8-fail-p0map:1 q8-fail-shared:1 q8-fail-tbf:1 q8-fail-tie:1 q8-fail-sa2ul:1 q8-fail-unused-fifo:1 \
	    q8-fail-levels-off:1 q8-fail-levels-shared:1 q8-fail-s3-portpri:1 q8-fail-s3-dscp:1 q8-fail-s3-pcp2-rule:1 \
	    q8-fail-eir7:1 q8-fail-eir7-missing:1 q8-fail-cir7-one:1 q8-fail-cir7-other:1 \
	    q8-fail-rule-classa-maap-dst:1 q8-fail-rule-classa-dst2:1 q8-fail-rule-classa-pool-dst:1 q8-fail-rule-talker-src:1 \
	    q8-fail-rule-gm-src-drop:1 q8-fail-rule-classa-vid:1 q8-fail-rule-aecp-unicast:1 q8-fail-rule-interactive-vid:1 \
	    q8-pass-extra-arp-dst:0 pass:2 pass-ethertype:2; do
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
	    napi.txt params.txt channels.txt privflags.txt registers.txt bql.txt rps.txt modules.txt; do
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
tc -s qdisc show dev "$DEV" > "$T/qdisc.txt"
tc -s filter show dev "$DEV" egress > "$T/filters.txt"
ethtool -n "$DEV" > "$T/rules.txt" 2>&1
cat /sys/module/ti_am65_cpsw_nuss/parameters/dscp_map > "$T/dscp.txt" 2>/dev/null || echo absent > "$T/dscp.txt"
AVB_INTERFACE="$DEV" avb-irq.sh readback > "$T/napi.txt"
params=/sys/module/ti_am65_cpsw_nuss/parameters
echo "$(cat "$params/rx_flows") $(cat "$params/zc_rx_flows") $(cat "$params/dscp_map") $(cat "$params/q8_layout")" \
	> "$T/params.txt"
cat "/sys/class/net/$DEV/queues/tx-0/byte_queue_limits/limit_max" > "$T/bql.txt" 2>/dev/null
cat "/sys/class/net/$DEV"/queues/rx-*/rps_cpus > "$T/rps.txt" 2>/dev/null
cat /proc/modules > "$T/modules.txt"
# CPPI_ICLK, the unit of FIFO 7's CIR: the CPSW's fck (k3-am62-main.dtsi:
# k3_clks 13 0), when debugfs is mounted
cat /sys/kernel/debug/clk/clk:13:0/clk_rate > "$T/cppi_hz.txt" 2>/dev/null || rm -f "$T/cppi_hz.txt"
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
