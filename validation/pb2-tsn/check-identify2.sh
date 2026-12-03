#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Run on the board after installing the complete image. No locks or service restarts.
# Usage: check-identify2.sh PEER_WRAPPER [TIMEOUT_SECONDS=30]
# PEER_WRAPPER runs identify-control.py on a separate peer interface, forwarding
# arguments unchanged. Keep real identities and transport in that private wrapper.
# The peer needs raw-socket privilege. Keep Hive open and observe physical LED3.
set -eu
PEER=${1:?usage: check-identify2.sh PEER_WRAPPER [TIMEOUT_SECONDS]}
SECONDS_EXPECTED=${2:-30}
case "$SECONDS_EXPECTED" in *[!0-9]*|'') echo "invalid timeout" >&2; exit 2;; esac
[ "$SECONDS_EXPECTED" -ge 1 ] && [ "$SECONDS_EXPECTED" -le 4294 ]
[ -x "$PEER" ]
OUT=$(mktemp -d /tmp/identify2-check.XXXXXX)
echo "Evidence retained: $OUT"
LED=/sys/class/leds/kl:identify
if [ ! -r "$LED/trigger" ]; then
    LED=
    target=$(readlink -f /sys/firmware/devicetree/base/leds/led-3)
    for path in /sys/class/leds/*; do
        node=$(readlink -f "$path/of_node" 2>/dev/null || true)
        if [ -n "$node" ] && [ "$node" = "$target" ]; then LED=$path; break; fi
    done
fi
[ -n "$LED" ] && [ -r "$LED/trigger" ] || { echo "FAIL: LED3 missing" >&2; exit 1; }
trigger() { sed -n 's/.*\[\([^]]*\)\].*/\1/p' "$1/trigger"; }
[ "$("$PEER" get)" = 0 ] || { echo "Start with IDENTIFY off" >&2; exit 1; }
ORIGINAL=$(trigger "$LED")
[ -n "$ORIGINAL" ]
printf '%s\n' "$ORIGINAL" > "$OUT/trigger.before"
case "$ORIGINAL" in
none) cat "$LED/brightness" > "$OUT/brightness.before";;
timer) cat "$LED/delay_on" > "$OUT/delay_on.before"; cat "$LED/delay_off" > "$OUT/delay_off.before";;
heartbeat) cat "$LED/invert" > "$OUT/invert.before";;
esac
for path in /sys/class/leds/*; do
    [ "$path" = "$LED" ] || printf '%s %s\n' "$path" "$(trigger "$path")"
done > "$OUT/other-triggers.before"
# Register, check advertised reset_time, SET255, and wait for unsolicited OFF on
# the peer. The peer sends no SET0; the board never writes sysfs for this test.
"$PEER" --seconds "$SECONDS_EXPECTED" timeout > "$OUT/wire.log" 2>&1 &
observer=$!
trap 'kill "$observer" 2>/dev/null || true' EXIT
trap 'exit 1' HUP INT TERM
count=0
until grep -q '^IDENTIFY_ON$' "$OUT/wire.log"; do
    kill -0 "$observer" 2>/dev/null || { cat "$OUT/wire.log"; exit 1; }
    count=$((count + 1)); [ "$count" -le 100 ] || { echo "FAIL: peer start timed out"; exit 1; }
    sleep .1
done
count=0
until [ "$(trigger "$LED")" = timer ] && [ "$(cat "$LED/delay_on" 2>/dev/null)" = 126 ] &&
      [ "$(cat "$LED/delay_off" 2>/dev/null)" = 126 ]; do
    count=$((count + 1)); [ "$count" -le 20 ] || { echo "FAIL: LED3 timer 126/126 missing"; exit 1; }
    sleep .05
done
printf 'PASS: %s timer 126/126 ms; observe physical LED3 and Hive\n' "$LED"
cat "$LED/trigger" > "$OUT/trigger.on"
cat "$LED/delay_on" > "$OUT/delay_on.on"
cat "$LED/delay_off" > "$OUT/delay_off.on"
# Bound the remote transport too, without removing any evidence.
count=0
while kill -0 "$observer" 2>/dev/null; do
    count=$((count + 1)); [ "$count" -le $((SECONDS_EXPECTED + 15)) ] || { echo "FAIL: peer did not finish"; exit 1; }
    sleep 1
done
wait "$observer" || { cat "$OUT/wire.log"; exit 1; }
trap - EXIT HUP INT TERM
cat "$OUT/wire.log"
grep -q '^PASS: timeout notification' "$OUT/wire.log"
count=0
until [ "$(trigger "$LED")" = "$ORIGINAL" ]; do
    count=$((count + 1)); [ "$count" -le 30 ] || { echo "FAIL: trigger not restored"; exit 1; }
    sleep .1
done
case "$ORIGINAL" in
none) cmp "$LED/brightness" "$OUT/brightness.before";;
timer) cmp "$LED/delay_on" "$OUT/delay_on.before"; cmp "$LED/delay_off" "$OUT/delay_off.before";;
heartbeat) cmp "$LED/invert" "$OUT/invert.before";;
esac
for path in /sys/class/leds/*; do
    [ "$path" = "$LED" ] || printf '%s %s\n' "$path" "$(trigger "$path")"
done > "$OUT/other-triggers.after"
cmp "$OUT/other-triggers.before" "$OUT/other-triggers.after"
[ "$("$PEER" get)" = 0 ]
echo "PASS: timeout OFF on wire, original LED3 settings restored, other triggers unchanged"
echo "Record physical LED3 and Hive observations alongside the evidence directory."
