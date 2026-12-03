#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Device-side acceptance snapshots and offline comparison.
# Usage: verify-board.sh {begin|finish|compare} RECEIPT_DIR
# begin/finish need root on the configured device and write snapshots.
# compare reads existing snapshots offline and returns nonzero on failure.

# Device-side checks. No link/gadget lifecycle or audio configuration changes.
# begin DIR; run the USB-host flood; finish DIR. Keep DIR outside the repo.
set -eu
[ "$#" = 2 ] || { echo "usage: $0 {begin|finish|compare} RECEIPT_DIR" >&2; exit 2; }
action=$1
out=$2
check_layout() {
    for dev in eth0 usb0; do
        [ ! -e "/sys/class/net/$dev/master" ] || return 1
    done
    for dev in usb0 cr-eth cr-usb cr-e cr-u; do
        [ "$(sed "s/,//g; s/^0*//" "/sys/class/net/$dev/queues/rx-0/rps_cpus")" = 1 ] || return 1
    done
    [ "$(cat /sys/class/net/eth0/brport/state 2>/dev/null || echo absent)" = absent ]
    nft list table bridge control_relay >/dev/null
    tc filter show dev eth0 egress pref 49151 | grep -q "queue_mapping 0"
    # This proves the class A TX NAPI by wakes vs IRQs, not its ambiguous name.
    avb-irq.sh check
}
snapshot() {
    d=$1
    mkdir "$d"
    milan-dp > "$d/dp.txt"
    tc qdisc show dev eth0 > "$d/qdisc.txt"
    ip -d link show eth0 > "$d/eth0.txt"
    ip -d link show usb0 > "$d/usb0.txt"
    avb-irq.sh status > "$d/placement.txt"
    check_layout > "$d/layout-check.txt"
    cat /proc/interrupts > "$d/interrupts.txt"
    for pid in $(pidof milan-ctrld milan-mediad flexptpd); do
        awk '{ print $1, $22 }' "/proc/$pid/stat"
    done | sort > "$d/processes.txt"
    ethtool -S eth0 > "$d/mac.txt"
    control-relay.sh status > "$d/relay.txt"
}
case "$action" in
begin)
    mkdir "$out"
    snapshot "$out/before"
    awk -F= '
        /^n_talkers=/ { nt=$2 }
        /^n_listeners=/ { nl=$2 }
        /^(talker|listener)[0-9]*_active=/ { if ($2 != 1) bad=1; active++ }
        /^(talker|listener)[0-9]*_transport=/ { if ($2 != 2) bad=1; zc++ }
        END { if (bad || nt<1 || nl<1 || active!=nt+nl || zc!=nt+nl) exit 1 }
    ' "$out/before/dp.txt" || { echo "SETUP: run all AAF streams in zero-copy mode first"; exit 1; }
    echo "READY: run the USB-host flood; finish uses the same streams"
    ;;
finish|compare)
    [ -s "$out/before/dp.txt" ] || exit 1
    [ "$action" = compare ] || snapshot "$out/after"
    cmp "$out/before/processes.txt" "$out/after/processes.txt"
    cmp "$out/before/qdisc.txt" "$out/after/qdisc.txt"
    cmp "$out/before/eth0.txt" "$out/after/eth0.txt"
    cmp "$out/before/usb0.txt" "$out/after/usb0.txt"
    # Frames MUST advance. Defect, reset, stream state and transport counters
    # MUST NOT change. Comparing only a generic error total hides lost audio.
    awk -F= '
        BEGIN {
            # State transitions and transport selection must remain unchanged.
            state = "active|locked|transport|huge|starts|stops"
            # Audio delivery and wire-format defects must not increase.
            delivery = "underruns|overruns|late|send_errors|seq_mismatch"
            timing = "late_timestamp|early_timestamp|unsupported_format"
            clock = "media_locked|media_unlocked|jumps|stream_interrupted"
            reset = "timestamp_uncertain|media_restarts|xsk_drops|grid_breaks"
            unchanged_suffix = "_(" state "|" delivery "|" timing "|" clock "|" reset ")$"
        }
        NR==FNR { before[$1]=$2; next }
        { seen[$1]=1 }
        /^n_talkers=/ || /^n_listeners=/ { if ($2 != before[$1]) bad=1 }
        /^(talker|listener)[0-9]*_frames_(tx|rx)=/ || /^(crf|crftx)_pdus=/ || /^playout_frames=/ {
            if (!($1 in before) || $2+0 <= before[$1]+0) { print "FAIL no progress", $1; bad=1 }
            progress++; next
        }
        /^(talker|listener)[0-9]*_/ || /^(playout|crf|crftx)_/ || /^clock_restarts=/ {
            if ($1 ~ unchanged_suffix || $1 == "clock_restarts") {
                checked++
                if (!($1 in before) || $2 != before[$1]) { print "FAIL changed", $1, before[$1], "->", $2; bad=1 }
            }
        }
        END {
            for (key in before) if (!(key in seen)) { print "FAIL missing", key; bad=1 }
            if (progress<5 || checked<20) { print "SETUP missing media counters"; bad=1 }
            if (!bad) print "PASS media progress and unchanged defect/state counters"
            exit bad
        }
    ' "$out/before/dp.txt" "$out/after/dp.txt" > "$out/counters.txt"
    cat "$out/counters.txt"
    echo "Board counters passed; require host inventory/control and bit-exact/USB-hour receipts too."
    ;;
*) exit 2;;
esac
