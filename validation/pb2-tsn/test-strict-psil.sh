#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# BENCH ONLY: BOARD-CHECK.md B5, the PKTDMA PSI-L round-robin stage (TRM
# SPRUIV7D 11.1.1.4.1.6, no register), measured as the owner ruled on 12-06
# 11:25. One run = one arm, one phase:
#   arm A: the service layout (TX DMA bins 3 2 1 0, bus levels 4 3 2 0, RX 1);
#   arm B: tx-dma-bins-reset on (AVB_DMA_SCHED_BINS=no): every TX channel in
#          bin 0, all else as A: the bins are the only variable;
#   arm L: the bus levels off (AVB_DMA_BUS_LEVELS=no), bins as A: a separate
#          question, not part of the A/B.
#   base:  no flood;
#   flood: every other TX channel flooded at RATE (200M by default):
#     channel 0 (FIFO 4, bulk band): UDP to PEER port 5201, classified by avb-prio.sh
#     channel 1 (FIFO 5, MRP's):     UDP to port 5203, skb priority 4 by a filter here
#     channel 2 (FIFO 6, gPTP's):    UDP to port 5202, skb priority 7 by a filter here
# The filters (egress pref 90 and 91, before avb-prio.sh's) stop classifying
# at their match ("pass"); they are removed on exit.
# The arm is set before the run (avb.env, then S95avb restart) and checked
# here from what the driver reports it sent (ethtool -S) and the private
# flags: a layout that is not the arm's refuses the run, nothing captured.
# The capture stays on PEER, in PEER_DIR (not tmpfs, room for it checked
# first, an existing capture never overwritten): PEER_DIR/<arm>-<phase>.pcap,
# its size and sha256 in capture.txt here. Copy it to the desk and grade
# all arms there with grade-psil.py. It reports, it does not judge.
# Run on the DUT with the four AAF streams and CRF talking, the counting ramp
# playing from the USB host, and "iperf3 -s -p 5201/5202/5203" on PEER. PEER
# must allow noninteractive ssh and tcpdump with hardware timestamps on
# PEER_IF (eth0), gPTP-synced (latency-peer.py). Not run by the desk selftest.
# Usage: test-strict-psil.sh PEER RECEIPT_DIR A|B|L base|flood [seconds >= 30] [RATE]
set -eu
peer=${1:?peer}; out=${2:?receipt directory}; arm=${3:?arm A, B or L}; phase=${4:?base or flood}
duration=${5:-60}; rate=${6:-200M}
peer_if=${PEER_IF:-eth0}; peer_dir=${PEER_DIR:-/var/tmp/strict-psil}
case "$arm" in A|B|L) ;; *) echo "arm is A, B or L" >&2; exit 2 ;; esac
case "$phase" in base|flood) ;; *) echo "phase is base or flood" >&2; exit 2 ;; esac
case "$duration" in *[!0-9]*|'') exit 2 ;; esac
[ "$duration" -ge 30 ] || exit 2
case "$rate" in *[!0-9KMG]*|'') exit 2 ;; esac
case "$peer_if" in *[!a-zA-Z0-9_.:-]*|'') exit 2 ;; esac
case "$peer_dir" in /*) ;; *) exit 2 ;; esac
case "$peer_dir" in *[!a-zA-Z0-9_./-]*) exit 2 ;; esac
IF=${AVB_INTERFACE:-eth0}
o=$out/$arm/$phase
# a run that captured is never overwritten; one refused before is
[ ! -e "$o/capture.log" ] || { echo "$o holds a capture: one receipt directory per arm and phase" >&2; exit 2; }
mkdir -p "$o"
# the arm's layout first: off, nothing is measured
avb-shaper.sh verify > "$o/verify.txt" 2>&1 || { echo "avb-shaper.sh verify failed: $o/verify.txt" >&2; exit 1; }
ethtool --show-priv-flags "$IF" > "$o/privflags.txt"
ethtool -S "$IF" > "$o/stats-before.txt"
case "$arm" in
A) want="bins 1 3 2 1 0 reset off levels 1 1 4 3 2 0" ;;
B) want="bins 1 0 0 0 0 reset on levels 1 1 4 3 2 0" ;;
L) want="bins 1 3 2 1 0 reset off levels 1 0 0 0 0 0" ;;
esac
got=$(awk -F': *' '
	FILENAME ~ /privflags/ { sub(/ *$/, "", $1); if ($1 == "tx-dma-bins-reset") reset = $2; next }
	{ sub(/^ */, "", $1); v[$1] = $2 }
	END {
		printf "bins %s", v["tx_dma_sched_bins_sent"]
		for (q = 0; q < 4; q++) printf " %s", v["tx" q "_dma_sched_bin_sent"]
		printf " reset %s levels %s %s", reset, v["dma_bus_levels_sent"], v["rx_dma_bus_level_sent"]
		for (q = 0; q < 4; q++) printf " %s", v["tx" q "_dma_bus_level_sent"]
		print ""
	}' "$o/privflags.txt" "$o/stats-before.txt")
{
	echo "arm $arm phase $phase"
	echo "want $want"
	echo "got  $got"
	echo "release $(sed -n 's/^VERSION_ID=//p' /etc/os-release 2>/dev/null)"
	echo "kernel $(uname -r)"
	env_file=${AVB_ENV:-/etc/avb/avb.env}
	(if [ -r "$env_file" ]; then . "$env_file"; fi
	 echo "AVB_DMA_SCHED_BINS ${AVB_DMA_SCHED_BINS:-yes} AVB_DMA_BUS_LEVELS ${AVB_DMA_BUS_LEVELS:-yes}")
} > "$o/layout.txt"
[ "$got" = "$want" ] || { echo "not arm $arm: $o/layout.txt" >&2; exit 1; }
echo "$duration" > "$o/duration.txt"
echo "$rate" > "$o/rate.txt"
# the peer's storage: a disk, not RAM, with room for the capture (~10 MB/s)
cap=$peer_dir/$arm-$phase.pcap
need=$(( (duration + 10) * 10 * 1024 ))
ssh -o BatchMode=yes "$peer" "mkdir -p $peer_dir && [ ! -e $cap ] || { echo 'peer: $cap exists' >&2; exit 3; }
	t=\$(stat -f -c %T $peer_dir) && case \$t in tmpfs|ramfs) echo \"peer: $peer_dir is \$t\" >&2; exit 3 ;; esac
	a=\$(df -Pk $peer_dir | awk 'NR == 2 { print \$4 }') && [ \"\$a\" -ge $need ] || { echo \"peer: $peer_dir has \$a KiB, $need wanted\" >&2; exit 3; }
	echo \"$peer_dir \$t \$a KiB free\"" > "$o/peer-storage.txt" 2>&1 ||
	{ echo "peer storage refused: $o/peer-storage.txt" >&2; exit 1; }
# <port> <skb priority> <pref>: a filter giving the port's UDP that priority
steer() {
	code=$(tcpdump -i "$IF" -ddd "udp dst port $1" | tr '\n' ',' | sed 's/,$//')
	tc filter replace dev "$IF" egress pref "$3" protocol all bpf bytecode "$code" \
		action skbedit priority "$(printf '%x' "$2")" pass
}
unsteer() {
	tc filter del dev "$IF" egress pref 90 2>/dev/null || true
	tc filter del dev "$IF" egress pref 91 2>/dev/null || true
}
trap unsteer EXIT INT TERM
# the peer timestamps AVTP (AAF and CRF, class A's VLAN) in hardware, on the
# gPTP time scale, into a file of its own; tcpdump's counts come back here
ssh -o BatchMode=yes "$peer" "timeout $((duration + 6)) tcpdump -Q in -n -j adapter_unsynced --time-stamp-precision=nano -i $peer_if -s 256 -w $cap 'vlan and ether proto 0x22f0'" > "$o/capture.log" 2>&1 &
cpid=$!
sleep 2
date +%s > "$o/start.txt"
cat "/sys/class/net/$IF/speed" > "$o/speed.txt" 2>/dev/null || echo unknown > "$o/speed.txt"
milan-dp > "$o/media-before.txt"
flood=
if [ "$phase" = flood ]; then
	steer 5202 7 90
	steer 5203 4 91
	tc -s filter show dev "$IF" egress > "$o/filters.txt"
	for port in 5201 5202 5203; do
		iperf3 -c "$peer" -u -b "$rate" -l 1472 -t "$duration" -p "$port" -J --get-server-output > "$o/iperf-$port.json" &
		flood="$flood $!"
	done
fi
sleep "$duration"
for p in $flood; do wait "$p" || echo "iperf3 $p exited $?" >> "$o/iperf.log"; done
tc -s qdisc show dev "$IF" > "$o/qdisc.txt"
[ -z "$flood" ] || tc -s filter show dev "$IF" egress > "$o/filters-after.txt"
unsteer
ethtool -S "$IF" > "$o/stats-after.txt"
milan-dp > "$o/media-after.txt"
echo $(( $(date +%s) - $(cat "$o/start.txt") )) > "$o/elapsed.txt"
wait "$cpid" || [ "$?" -eq 124 ]
ssh -o BatchMode=yes "$peer" "ls -l $cap && sha256sum $cap" > "$o/capture.txt" 2>&1 ||
	{ echo "no capture on the peer: $o/capture.txt" >&2; exit 1; }
logread > "$o/logread.txt" 2>/dev/null || true
echo "Captured arm $arm $phase on $peer:$cap. Copy it to the desk as PCAPS/$arm-$phase.pcap; grade with grade-psil.py (BOARD-CHECK.md B5)."
