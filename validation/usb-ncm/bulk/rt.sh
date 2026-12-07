#!/bin/sh
# Fresh guest with the veth/NCM setup from run.sh. Three vCPUs required.
set -eu
dev=$1 out=$2 mode=$3
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# Keep the test coordinator and its receiver runnable while CPU 0 is saturated.
taskset -pc 2 $$ >/dev/null
worker=
for task in /proc/[0-9]*; do
    case "$(cat "$task/comm" 2>/dev/null || true)" in
        napi/"$dev"-*) worker=${task##*/}; break ;;
    esac
done
test -n "$worker"
taskset -pc 0 "$worker" >"$out/rt-setup"
chrt -f -p 20 "$worker"
chrt -p "$worker" >>"$out/rt-setup"
chrt -f 3 taskset -c 0 iperf3 -s -1 -B 192.0.2.1 >"$out/rt-server" 2>&1 &
server=$!
sleep 1
ip netns exec flood taskset -c 1,2 iperf3 -c 192.0.2.1 -R -t 16 -J >"$out/rt-iperf.json" &
client=$!
sleep 2
case "$mode" in
rt-spin) busy=1000000 idle=0 ;;
rt-duty) busy=8000 idle=2000 ;;
*) exit 2 ;;
esac
ip netns exec flood chrt -f 50 taskset -c 2 "$here/rt-probe" recv cv1 15 "$out/latency" >"$out/receiver-ready" &
receiver=$!
for i in $(seq 1 50); do
    [ ! -s "$out/receiver-ready" ] || break
    sleep .1
done
test -s "$out/receiver-ready"
chrt -f 2 "$here/rt-probe" hog 0 "$busy" "$idle" 13 &
hog=$!
chrt -f 40 taskset -c 0 "$here/rt-probe" send "$dev" 02:00:00:12:34:03 1100 10000
wait "$receiver"; wait "$hog"; wait "$client"; wait "$server"
tc -s qdisc show dev "$dev" >"$out/rt-qdisc"
awk '/qdisc pfifo 511:/ {getline; ok=($4==1100 && $7=="0,")} END{exit !ok}' "$out/rt-qdisc"
awk '/^received / {all=($2==1100 && $4==1099)} /p99_us/ {fast=($6<=50000)}
     END {exit !(all && fast)}' "$out/latency"
