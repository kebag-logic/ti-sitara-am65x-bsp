#!/bin/sh
# SPDX-License-Identifier: MIT
# Usage: check-linux-host.sh HOST_NETDEV DEVICE_CONTROL_IP [NCM_NAME]
# Checks cdc_ncm binding, carrier, the NCM interface string (when NCM_NAME is
# given), route and connectivity. Reads sysfs, sends five pings, fails nonzero.

# Read-only host acceptance, except five ICMP echo requests; never rebind USB.
set -eu
DEV=${1:?usage: check-linux-host.sh HOST_NETDEV DEVICE_CONTROL_IP [NCM_NAME]}
PEER=${2:?usage: check-linux-host.sh HOST_NETDEV DEVICE_CONTROL_IP [NCM_NAME]}
NAME=${3:-}
case "$DEV" in *[!a-zA-Z0-9_.:-]*|"") exit 2;; esac
DRIVER=$(basename "$(readlink -f "/sys/class/net/$DEV/device/driver")")
[ "$DRIVER" = cdc_ncm ] || { echo "FAIL: $DEV uses $DRIVER, expected cdc_ncm" >&2; exit 1; }
[ "$(cat "/sys/class/net/$DEV/carrier")" = 1 ] || { echo "FAIL: no carrier" >&2; exit 1; }
if [ -n "$NAME" ]; then
    # the netdev's device is the NCM control interface; its iInterface string
    GOT=$(cat "/sys/class/net/$DEV/device/interface" 2>/dev/null || echo "<none>")
    [ "$GOT" = "$NAME" ] || { echo "FAIL: NCM interface string \"$GOT\", expected \"$NAME\"" >&2; exit 1; }
    echo "NCM interface string: $GOT"
fi
ip -details link show dev "$DEV"
ip address show dev "$DEV"
ip route get "$PEER" oif "$DEV"
ping -I "$DEV" -c 5 -W 2 "$PEER"
echo "PASS: cdc_ncm, carrier${NAME:+, interface string} and ping; AVDECC/audio require separate acceptance"
