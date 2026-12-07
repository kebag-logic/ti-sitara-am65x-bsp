#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
if [ "$1" != --inside ]; then exec unshare -rn "$0" --inside "$(realpath "$1")"; fi
ip link add veth0 address 02:1a:2b:3c:4d:5e type veth peer name veth1
ip link add usb0 type veth peer name host0
for iface in lo veth0 veth1 usb0 host0; do ip link set "$iface" up; done
"$2"
