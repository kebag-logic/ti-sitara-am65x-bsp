#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# The gadget's network receive kept off the media plane's CPUs (check F5.6).
#
# usb0 receives through the USB controller's interrupt, on the playout's CPU.
# On PREEMPT_RT a frame it queues goes up the network stack in the backlog_napi
# thread of the CPU that queued it, under that CPU's softirq lock, which the
# controller's interrupt threads also take (avb.env AVB_USB_NET_CPU). So:
#
#   - every RX queue of the interface steers to the housekeeping CPU: its
#     rps_cpus is that CPU's mask alone
#   - the interface's NAPI poll (u_ether, ncm-patches/0003), which unwraps
#     and delivers what the USB completions hand it, runs in a thread of its
#     own (napi/<dev>-<id>), and every such thread is allowed on that CPU alone
#   - over --interval seconds of traffic into the interface, no other CPU's
#     backlog_napi thread is woken (its context switches stay put), and the
#     poll's thread is (it carries the traffic), while the interface's
#     rx_packets moves by at least --min-packets. --ping ADDR makes that
#     traffic (the replies come in on the interface); ssh logins from the host
#     during the interval do too.
#
# usage: check-usbnet.sh [--dev usb0] [--cpu 0] [--interval 10] [--ping ADDR]
#                        [--min-packets 20] [--files DIR]
#        check-usbnet.sh --self-test
#
#   --files DIR judges saved readings instead of the live board: DIR holds
#   rps.txt ("<queue> <rps_cpus>" lines), napi.txt ("napi/<dev>-<id>
#   <Cpus_allowed_list>" lines, none without the poll's thread), before.txt
#   and after.txt (the snapshots: "rx_packets N", "backlog_napi/<cpu>
#   <context switches>" and "napi/<dev>-<id> <context switches>" lines,
#   --interval apart).
#
# Exit 0 = pass, 1 = fail, 2 = usage error.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
SELF=$HERE/$(basename "$0")
DEV=usb0
CPU=0
INTERVAL=10
PING=
MIN_PACKETS=20
FILES=

usage() { sed -n '/^# usage:/,/^# Exit/p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

judge() { # <rps> <napi> <before> <after>
	bad=0
	want=$(printf '%x' $((1 << CPU)))
	awk -v want="$want" -v cpu="$CPU" '
		{ v = $2; gsub(/,/, "", v); sub(/^0+/, "", v); if (v == "") v = "0"
		  st = v == want ? "" : " WRONG"; if (st != "") bad = 1
		  printf "%s rps_cpus %s (want %s: CPU %s alone)%s\n", $1, $2, want, cpu, st; n++ }
		END { if (!n) { print "no RX queue read"; bad = 1 }; exit bad }' "$1" || bad=1
	awk -v cpu="$CPU" '
		{ st = $2 == cpu ? "" : " WRONG"; if (st != "") bad = 1
		  printf "%s on CPUs %s (want CPU %s alone)%s\n", $1, $2, cpu, st; n++ }
		END { if (!n) { print "no NAPI poll thread: the network work stays in the USB controller'"'"'s interrupt thread (u_ether without ncm-patches/0003, or threaded NAPI off)"; bad = 1 }
		      exit bad }' "$2" || bad=1
	awk -v cpu="$CPU" -v minp="$MIN_PACKETS" '
		FNR == 1 { f++ }
		{ v[f, $1] = $2 + 0; k[$1] = 1 }
		END {
			bad = 0
			d = v[2, "rx_packets"] - v[1, "rx_packets"]
			st = d >= minp ? "" : " TOO FEW: nothing to judge by"
			if (st != "") bad = 1
			printf "rx_packets +%d (want at least %d)%s\n", d, minp, st
			for (t in k) {
				if (t !~ /^backlog_napi\//) continue
				c = t; sub(/^backlog_napi\//, "", c)
				w = v[2, t] - v[1, t]
				st = ""
				if (c != cpu && w != 0) { st = " WOKEN: the interface received on CPU " c; bad = 1 }
				printf "%s +%d context switches%s%s\n", t, w, c == cpu ? " (the steering CPU)" : "", st
			}
			for (t in k) {
				if (t !~ /^napi\//) continue
				w = v[2, t] - v[1, t]
				st = w > 0 ? "" : " IDLE: the poll did not carry the traffic"
				if (st != "") bad = 1
				printf "%s +%d context switches (the poll)%s\n", t, w, st
			}
			exit bad
		}' "$3" "$4" || bad=1
	if [ "$bad" -eq 0 ]; then echo "RESULT: PASS"; else echo "RESULT: FAIL"; fi
	return "$bad"
}

self_test() {
	rc=0
	for c in pass:0 fail-unsteered:1 fail-woken:1 fail-rps:1 fail-notraffic:1 \
		fail-nopoll:1 fail-napicpu:1 fail-napiidle:1; do
		d=${c%:*}; w=${c#*:}
		sh "$SELF" --files "$HERE/samples/usbnet-$d" >/dev/null 2>&1; r=$?
		if [ "$r" -eq "$w" ]; then echo "check-usbnet self-test: usbnet-$d -> exit $r ok"; else echo "check-usbnet self-test: usbnet-$d -> exit $r, want $w WRONG"; rc=1; fi
	done
	exit "$rc"
}

# rx_packets of the interface, then each backlog_napi thread's and the
# interface's NAPI threads' context switches
snapshot() {
	echo "rx_packets $(cat "/sys/class/net/$DEV/statistics/rx_packets")"
	for p in /proc/[0-9]*; do
		n=$(cat "$p/comm" 2>/dev/null) || continue
		case "$n" in
		backlog_napi/*|napi/"$DEV"-*)
			awk -v n="$n" '/^(voluntary|nonvoluntary)_ctxt_switches:/ { s += $2 } END { print n, s + 0 }' "$p/status"
			;;
		esac
	done
}

# the interface's NAPI threads and the CPUs each may run on
napi_threads() {
	for p in /proc/[0-9]*; do
		n=$(cat "$p/comm" 2>/dev/null) || continue
		case "$n" in
		napi/"$DEV"-*)
			echo "$n $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$p/status")"
			;;
		esac
	done
}

while [ $# -gt 0 ]; do
	case "$1" in
	--dev)         DEV=${2:?}; shift ;;
	--cpu)         CPU=${2:?}; shift ;;
	--interval)    INTERVAL=${2:?}; shift ;;
	--ping)        PING=${2:?}; shift ;;
	--min-packets) MIN_PACKETS=${2:?}; shift ;;
	--files)       FILES=${2:?}; shift ;;
	--self-test)   self_test ;;
	-h|--help)     usage ;;
	*) echo "check-usbnet: unknown argument $1" >&2; usage ;;
	esac
	shift
done

if [ -n "$FILES" ]; then
	for f in rps.txt napi.txt before.txt after.txt; do
		[ -r "$FILES/$f" ] || { echo "check-usbnet: missing $FILES/$f" >&2; exit 2; }
	done
	judge "$FILES/rps.txt" "$FILES/napi.txt" "$FILES/before.txt" "$FILES/after.txt"
	exit $?
fi

[ -d "/sys/class/net/$DEV/queues" ] || { echo "check-usbnet: no $DEV" >&2; exit 2; }
T=${TMPDIR:-/tmp}/check-usbnet.$$
mkdir -p "$T"
trap 'rm -rf "$T"' EXIT INT TERM
for q in "/sys/class/net/$DEV/queues"/rx-*; do
	echo "${q##*/} $(cat "$q/rps_cpus")"
done > "$T/rps.txt"
napi_threads > "$T/napi.txt"
snapshot > "$T/before.txt"
if [ -n "$PING" ]; then
	# five echo replies a second come in on the interface
	ping -q -c $((INTERVAL * 5)) -i 0.2 "$PING" > /dev/null 2>&1 &
	PP=$!
fi
sleep "$INTERVAL"
snapshot > "$T/after.txt"
[ -n "$PING" ] && kill "$PP" 2>/dev/null
judge "$T/rps.txt" "$T/napi.txt" "$T/before.txt" "$T/after.txt"
