#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# BENCH ONLY. Run on DUT after binding all four AAF streams in both directions
# and CRF, with an iperf3 server on PEER. Not invoked by desk selftest.
# PEER must allow noninteractive ssh and tcpdump; PEER_IF defaults to eth0.
# Usage: test-q8-stress.sh PEER RECEIPT_DIR [seconds >= 20]
set -eu
peer=${1:?peer}; out=${2:?receipt directory}; duration=${3:-30}
case "$duration" in *[!0-9]*|'') exit 2 ;; esac
[ "$duration" -ge 20 ]
case "${PEER_IF:-eth0}" in *[!a-zA-Z0-9_.:-]*) exit 2 ;; esac
mkdir -p "$out"
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# Peer ingress sees frames AFTER the DUT shaper; DUT tcpdump does not.
ssh -o BatchMode=yes "$peer" "timeout $((duration + 6)) tcpdump -Q in -U -n -i ${PEER_IF:-eth0} -s 256 -w - 'ether proto 0x8100'" > "$out/wire.pcap" 2> "$out/capture.log" &
cap=$!
sleep 2
date +%s > "$out/start.txt"
cat /sys/class/net/eth0/speed > "$out/speed.txt"
tc -s qdisc show dev eth0 > "$out/qdisc.txt"
milan-dp > "$out/media-before.txt"
ethtool -S eth0 > "$out/stats-before.txt"
iperf3 -c "$peer" -P 4 -t "$duration" -J > "$out/iperf.json" &
bulk=$!
ssh -o BatchMode=yes "$peer" "i=0; while [ \$i -lt $duration ]; do echo Q8-SSH-\$i; i=\$((i+1)); sleep 1; done" > "$out/ssh.log" &
interactive=$!
"$here/check-prio.sh" --interval "$duration" --expect-class-a --expect-avdecc > "$out/readback.txt"
wait "$bulk"
wait "$interactive"
milan-dp > "$out/media-after.txt"
echo $(( $(date +%s) - $(cat "$out/start.txt") )) > "$out/duration.txt"
ethtool -S eth0 > "$out/stats-after.txt"
wait "$cap" || [ "$?" -eq 124 ]
logread > "$out/logread.txt"
! grep -q 'CRF shared-flow handoff dropped' "$out/logread.txt"
echo "Captured. Grade on desk: python3 check-q8-stress.py $out"
