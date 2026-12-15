#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Show each Bosphorus board seen over USB by this Linux computer: the
# interface, the board's IPv6 link-local address and how the computer handles
# the interface. Read-only: it changes no setting. --ping sends one ICMPv6
# echo request to each board.
#
# Usage: host/linux/check.sh [--ping | --list]
#   --list prints one line per board, "INTERFACE MAC SERIAL", for install.sh.
# Exit status: 0 when at least one board is found (found, not reachable:
# --ping reports the reply), 1 otherwise.
# BOSPHORUS_SYSFS replaces /sys (for tests); with it, only sysfs is read.
set -eu

SYS=${BOSPHORUS_SYSFS:-/sys}
PING=0
LIST=0
case "${1:-}" in
"") ;;
--ping) PING=1 ;;
--list) LIST=1 ;;
*) echo "usage: $0 [--ping | --list]" >&2; exit 2 ;;
esac
LIVE=1
[ "$SYS" = /sys ] || LIVE=0

have() { [ "$LIVE" = 1 ] && command -v "$1" > /dev/null 2>&1; }

read_attr() { # file: its first line, or nothing
    IFS= read -r value 2>/dev/null < "$1" || value=
    printf '%s' "$value"
}

# The USB device of a network interface: the nearest parent with an idVendor
# (the interface's own directory is the USB interface, its parent the device).
usb_device() {
    d=$(readlink -f "$SYS/class/net/$1/device" 2>/dev/null) || return 1
    for _ in 1 2 3; do
        [ -n "$d" ] && [ "$d" != / ] || return 1
        [ ! -r "$d/idVendor" ] || { printf '%s' "$d"; return 0; }
        d=${d%/*}
    done
    return 1
}

# Our gadget: vendor 1d6b, product 0104 and manufacturer Kebag-Logic on one
# USB device, exactly as host/linux/70-bosphorus-usb.rules matches it.
is_bosphorus() {
    [ "$(read_attr "$1/idVendor")" = 1d6b ] &&
        [ "$(read_attr "$1/idProduct")" = 0104 ] &&
        [ "$(read_attr "$1/manufacturer")" = Kebag-Logic ]
}

# The modified EUI-64 link-local address of a MAC (RFC 4291 appendix A).
link_local() {
    old=$IFS
    IFS=:
    # shellcheck disable=SC2086 # split the MAC on ":"
    set -- $1
    IFS=$old
    printf 'fe80::%x:%x:%x:%x\n' $(((0x$1 ^ 2) << 8 | 0x$2)) $((0x$3 << 8 | 0xff)) \
        $((0xfe << 8 | 0x$4)) $((0x$5 << 8 | 0x$6))
}

found=0
for path in "$SYS"/class/net/*; do
    [ -e "$path" ] || continue
    ifname=${path##*/}
    usb=$(usb_device "$ifname") || continue
    is_bosphorus "$usb" || continue
    found=$((found + 1))
    host_mac=$(read_attr "$path/address")
    if [ "$LIST" = 1 ]; then
        echo "$ifname $host_mac $(read_attr "$usb/serial")"
        continue
    fi
    driver=$(readlink -f "$path/device/driver" 2>/dev/null) || driver=none
    echo "Board $found"
    echo "  interface:        $ifname (driver ${driver##*/}, carrier $(read_attr "$path/carrier"))"
    echo "  product:          $(read_attr "$usb/product")"
    echo "  USB serial:       $(read_attr "$usb/serial")"
    echo "  computer's MAC:   $host_mac"
    case "$ifname" in
    bosphorus*) ;;
    *) echo "  note: not named bosphorus*: install the kit (install.sh), then replug the board" ;;
    esac
    # By default the board's MAC is the computer's with the last octet 00
    # (bridge-provision.sh). An owner can set both MACs apart, so this is an
    # inference: the neighbour entry or the board's own "ip -6 addr show dev
    # usb0" confirms it.
    case "$host_mac" in
    *:01)
        board_ll=$(link_local "${host_mac%:01}:00")
        echo "  board's address:  $board_ll%$ifname   (inferred from the default MAC pair)" ;;
    *)
        board_ll=
        echo "  board's address:  unknown: the computer's MAC does not end in :01 (owner-set MACs);" \
            "read it on the board: ip -6 addr show dev usb0" ;;
    esac
    if have ip; then
        mine=$(ip -6 -o addr show dev "$ifname" scope link 2>/dev/null | awk '{print $4}' | tr '\n' ' ')
        echo "  computer's link-local: ${mine:-NONE (ping cannot work: see cause 1 in docs/linux-hosts.md)}"
        if [ -n "$board_ll" ] && ip -6 neigh show dev "$ifname" 2>/dev/null | grep -q "^$board_ll "; then
            echo "  neighbour entry:  $(ip -6 neigh show dev "$ifname" | grep "^$board_ll ")   (confirms the address)"
        elif [ -n "$board_ll" ]; then
            echo "  neighbour entry:  none yet; after a ping, ip -6 neigh show dev $ifname confirms the address"
        fi
    fi
    if have nmcli; then
        echo "  NetworkManager:   $(nmcli -t -f GENERAL.STATE,GENERAL.CONNECTION device show "$ifname" 2>/dev/null |
            sed 's/^GENERAL\.//' | tr '\n' ' ')"
    fi
    if have networkctl && have systemctl && systemctl is-active --quiet systemd-networkd; then
        echo "  systemd-networkd: $(networkctl list --no-legend "$ifname" 2>/dev/null | awk '{print $4, $5}')"
    fi
    if [ "$PING" = 1 ] && [ -n "$board_ll" ] && have ping; then
        if ping -6 -c 1 -W 2 "$board_ll%$ifname" > /dev/null 2>&1; then
            echo "  ping:             reply"
        else
            echo "  ping:             no reply"
        fi
    fi
    echo "  When ping fails, these three show why (docs/linux-hosts.md, troubleshooting):"
    echo "    ip -6 addr show dev $ifname"
    echo "    nmcli device status"
    echo "    journalctl -u NetworkManager -b | grep -E '$ifname|ip-config-unavailable'"
done

if [ "$found" = 0 ]; then
    [ "$LIST" = 0 ] || exit 1
    echo "No Bosphorus board found over USB (vendor 1d6b, product 0104, manufacturer Kebag-Logic)."
    exit 1
fi
