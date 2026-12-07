#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Board qualification runner, invoked locally by the board lane after boot.
# Usage: check-q8-lifecycle.sh EVENT_SCRIPTS NEW_RECEIPT_DIR [eth0]
# EVENT_SCRIPTS contains executable scripts named ifdown-up, link-flap,
# mqprio, cbs, firstboot-bounce. Each returns after its action completes.
# This runner waits for the reservation/qdisc/CIR readiness predicate.
# The board lane supplies its own event actions;
# this runner never guesses a peer, SSH address or reboot command.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
EVENTS=${1:?provide the board lane event scripts}
OUT=${2:?provide a new receipt directory}
DEV=${3:-eth0}
for event in ifdown-up link-flap mqprio cbs firstboot-bounce; do
    [ -x "$EVENTS/$event" ] || { echo "missing executable event: $EVENTS/$event" >&2; exit 2; }
done
mkdir "$OUT"
failed=0
for event in boot ifdown-up link-flap mqprio cbs firstboot-bounce; do
    mkdir "$OUT/$event"
    if [ "$event" != boot ]; then
        if ! "$EVENTS/$event" "$DEV" > "$OUT/$event/event.txt" 2>&1; then
            echo "$event: event failed" | tee "$OUT/$event/result.txt"
            failed=1
            continue
        fi
    fi
    if ! sh "$HERE/wait-q8-ready.sh" "$DEV" "$OUT/$event/readiness"; then
        echo "$event: readiness failed" | tee "$OUT/$event/result.txt"
        failed=1
        continue
    fi
    # Keep both the raw dump and its decoded words. Do not mask an ethtool
    # error with a successful final stage of a shell pipeline.
    if ethtool -d "$DEV" raw on > "$OUT/$event/registers.bin" &&
       od -An -v -tu4 "$OUT/$event/registers.bin" > "$OUT/$event/registers.txt" &&
       awk -f "$HERE/check-q8-regs.awk" "$OUT/$event/registers.txt" > "$OUT/$event/register-check.txt" &&
       sh "$HERE/check-prio.sh" --dev "$DEV" --interval 1 > "$OUT/$event/priority.txt" 2>&1; then
        echo "$event: PASS" | tee "$OUT/$event/result.txt"
    else
        echo "$event: FAIL" | tee "$OUT/$event/result.txt"
        failed=1
    fi
done
exit "$failed"
