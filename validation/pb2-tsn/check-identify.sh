#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# Usage: check-identify.sh /path/to/peer-get-control-wrapper
# Run on the device with its operator present and root access.
# The callback must print the current Identify value (0 or 255).
# Prompts guide button/LED checks; stdout records PASS/FAIL diagnostics.

# Run ON the device, by its operator at the board.
# $1 is an executable callback that performs wire GET_CONTROL from a peer
# controller and prints only 0 or 255 (tools/identify-control.py ... get).
# The callback's transport/addresses belong to the private board overlay.
# This check changes state ONLY through the operator's physical button.
set -eu
GET=${1:?usage: check-identify.sh /path/to/peer-get-control-wrapper}
[ -x "$GET" ] || { echo "GET_CONTROL wrapper is not executable" >&2; exit 1; }
LED=/sys/class/leds/kl:identify
if [ ! -r "$LED/trigger" ]; then
    LED=
    target=$(readlink -f /sys/firmware/devicetree/base/leds/led-3)
    for d in /sys/class/leds/*; do
        node=$(readlink -f "$d/of_node" 2>/dev/null || true)
        if [ -n "$node" ] && [ "$node" = "$target" ]; then LED=$d; break; fi
    done
fi
[ -n "$LED" ] || { echo "missing LED3 device-tree mapping" >&2; exit 1; }
trigger() { sed -n 's/.*\[\([^]]*\)\].*/\1/p' "$1/trigger"; }
others() {
    for d in /sys/class/leds/*; do
        [ "$d" = "$LED" ] || echo "$d $(trigger "$d")"
    done
}
old=$(trigger "$LED")
old_brightness=$(cat "$LED/brightness")
baseline=$(others)
[ "$("$GET")" = 0 ] || { echo "Set Identify OFF in the controller before this check" >&2; exit 1; }
found=no
for task in /proc/[0-9]*/task/[0-9]*; do
    [ "$(cat "$task/comm" 2>/dev/null || true)" = milan-identify ] || continue
    found=yes
    [ "$(awk '/Cpus_allowed_list:/{print $2}' "$task/status")" = 0 ] || { echo "worker is not CPU 0"; exit 1; }
    # /proc task stat fields 40/41: rt_priority and policy; comm contains no spaces.
    [ "$(awk '{print $40, $41}' "$task/stat")" = '0 0' ] || { echo "worker is not SCHED_OTHER"; exit 1; }
done
[ "$found" = yes ] || { echo "identify worker missing"; exit 1; }
echo "Baseline: LED3=$LED trigger=$old. Other LED triggers recorded."
echo "Start the controller and tools/identify-control.py ... watch on the controller."
echo "Press and release USER once; then press Enter here."
read -r answer
[ "$("$GET")" = 255 ] || { echo "FAIL: GET_CONTROL is not 255"; exit 1; }
[ "$(trigger "$LED")" = timer ]
[ "$(cat "$LED/delay_on")" = 126 ] && [ "$(cat "$LED/delay_off")" = 126 ]
[ "$(others)" = "$baseline" ] || { echo "FAIL: another LED trigger changed"; exit 1; }
echo "Observe only LED3 flashing ~4 Hz; heartbeat keeps its original pattern."
echo "Confirm the controller highlights Identify and watcher reports one value=255 notice."
echo "Hold USER for >3 seconds: it toggles OFF once on press; release, then Enter."
read -r answer
[ "$("$GET")" = 0 ] || { echo "FAIL: long press did more than one toggle"; exit 1; }
[ "$(trigger "$LED")" = "$old" ]
if [ "$old" = none ]; then [ "$(cat "$LED/brightness")" = "$old_brightness" ]; fi
[ "$(others)" = "$baseline" ]
echo "Confirm the controller clears Identify and watcher reports one value=0 notice."
echo "Set Identify ON in the controller, then Enter."
read -r answer
[ "$("$GET")" = 255 ] && [ "$(trigger "$LED")" = timer ]
echo "Set Identify OFF in the controller, then Enter."
read -r answer
[ "$("$GET")" = 0 ] && [ "$(trigger "$LED")" = "$old" ]
[ "$(others)" = "$baseline" ]
echo "PASS: wire GET, worker placement, LED period/restoration; retain the controller visual evidence separately."
