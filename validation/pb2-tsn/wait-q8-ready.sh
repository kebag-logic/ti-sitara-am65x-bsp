#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Wait for active class-A reservation + matching CBS (class A's queue 3,
# 100:4, strict priority) + hardware CIR, not a
# fixed post-flap delay. No traffic is started here. Timeout is a failure.
# Usage: wait-q8-ready.sh DEV RECEIPT_DIR [deadline_seconds=30]
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DEV=${1:?device}; OUT=${2:?receipt directory}; LIMIT=${3:-30}
SYS=${AVB_SYSFS:-/sys}
case "$LIMIT" in ''|*[!0-9]*) exit 2 ;; esac
mkdir -p "$OUT"
now() { awk '{print int($1*1000)}' /proc/uptime; }
start=$(now)
while :; do
    elapsed=$(($(now) - start))
    milan-dp > "$OUT/datapath.txt" 2>&1 || true
    tc -s qdisc show dev "$DEV" > "$OUT/qdisc.txt" 2>&1 || true
    slope=$(awk -F= '$1=="idle_slope_bps" {print $2}' "$OUT/datapath.txt")
    ready=no
    if [ "$(cat "$SYS/class/net/$DEV/carrier" 2>/dev/null)" = 1 ] &&
       awk -F= '$1=="link_up" {l=$2} $1=="maap_valid" {m=$2}
           END {exit !(l==1 && m==1)}' "$OUT/datapath.txt" &&
       awk -v want="$slope" '
           /^qdisc cbs / && /parent 100:4 / {
               for(i=1;i<=NF;i++) {if($i=="idleslope") slope=$(i+1); if($i=="offload") off=$(i+1)}
               ok=want>0 && slope==int((want+999)/1000) && off==1
           } END {exit !ok}' "$OUT/qdisc.txt" &&
       ethtool -d "$DEV" raw on > "$OUT/registers.bin" &&
       od -An -v -tu4 "$OUT/registers.bin" > "$OUT/registers.txt" &&
       awk -f "$HERE/check-q8-regs.awk" "$OUT/registers.txt" > "$OUT/register-check.txt"; then
        ready=yes
    fi
    printf 'elapsed_ms=%s idle_slope_bps=%s ready=%s\n' "$elapsed" "${slope:-missing}" "$ready" >> "$OUT/readiness.txt"
    [ "$ready" != yes ] || exit 0
    [ "$elapsed" -lt "$((LIMIT * 1000))" ] || { echo 'Q8 readiness timeout' >&2; exit 1; }
    # Poll the predicate; elapsed time alone can never declare readiness.
    sleep 0.1
done
