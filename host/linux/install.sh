#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install the Bosphorus USB network kit on a Linux computer.
#
# Usage:
#   sudo host/linux/install.sh                        install, or update
#   sudo host/linux/install.sh --board NAME SERIAL    also name one board NAME
#   sudo host/linux/install.sh --uninstall            remove what this installs
#   host/linux/install.sh --root DIR [...]            write under DIR, reload nothing
#   host/linux/install.sh --print-board-rule NAME SERIAL
#
# What it installs (see docs/linux-hosts.md):
#   /etc/udev/rules.d/70-bosphorus-usb.rules            the name "bosphorus"
#   /etc/udev/rules.d/69-bosphorus-boards.rules         per-board names (--board)
#   /etc/NetworkManager/system-connections/bosphorus-usb.nmconnection
#                                                      when NetworkManager runs
#   /etc/systemd/network/70-bosphorus-usb.network       when systemd-networkd runs
#
# Per-board names: NAME is "bosphorus-" and 1 to 5 lowercase letters or digits
# (Linux allows 15 characters); SERIAL is the board's USB serial number, as
# host/linux/check.sh prints it. Several --board options may be given.
#
# It never touches another adapter's settings, and changes no running
# interface: the new name applies the next time the board's USB comes up.
set -eu

KIT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
ROOT=
UNINSTALL=0
BOARDS=
RULES=etc/udev/rules.d/70-bosphorus-usb.rules
BOARD_RULES=etc/udev/rules.d/69-bosphorus-boards.rules
KEYFILE=etc/NetworkManager/system-connections/bosphorus-usb.nmconnection
NETWORKD=etc/systemd/network/70-bosphorus-usb.network
# Our gadget, the same three keys as 70-bosphorus-usb.rules.
MATCH='SUBSYSTEM=="net", ACTION=="add", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", ATTRS{manufacturer}=="Kebag-Logic"'

fail() {
    echo "install.sh: $*" >&2
    exit 1
}

# NAME: bosphorus-<1..5 of a-z 0-9>, so the profiles' "bosphorus*" covers it.
valid_name() {
    case "$1" in
    bosphorus-*) ;;
    *) return 1 ;;
    esac
    suffix=${1#bosphorus-}
    [ -n "$suffix" ] && [ "${#suffix}" -le 5 ] || return 1
    case "$suffix" in
    *[!a-z0-9]*) return 1 ;;
    esac
}

# SERIAL: letters, digits, "." "_" "-" only. Nothing udev reads as a pattern
# (* ? [ |) or as the end of a value (").
valid_serial() {
    [ -n "$1" ] && [ "${#1}" -le 64 ] || return 1
    case "$1" in
    *[!A-Za-z0-9._-]*) return 1 ;;
    esac
}

board_rule() { # NAME SERIAL
    valid_name "$1" || fail "board name \"$1\": use bosphorus- and 1 to 5 of a-z 0-9"
    valid_serial "$2" || fail "board serial \"$2\": letters, digits, . _ - only"
    printf '%s, ATTRS{serial}=="%s", NAME="%s"\n' "$MATCH" "$2" "$1"
}

while [ $# -gt 0 ]; do
    case "$1" in
    --root)
        [ $# -ge 2 ] || fail "--root needs a directory"
        ROOT=$2
        shift 2 ;;
    --board)
        [ $# -ge 3 ] || fail "--board needs NAME and SERIAL"
        board_rule "$2" "$3" > /dev/null
        BOARDS="$BOARDS$2 $3
"
        shift 3 ;;
    --uninstall)
        UNINSTALL=1
        shift ;;
    --print-board-rule)
        [ $# -eq 3 ] || fail "--print-board-rule needs NAME and SERIAL only"
        board_rule "$2" "$3"
        exit 0 ;;
    -h | --help)
        sed -n '3,25p' "$0"
        exit 0 ;;
    *) fail "unknown argument \"$1\" (see --help)" ;;
    esac
done

if [ -z "$ROOT" ]; then
    [ "$(id -u)" -eq 0 ] || fail "run as root (sudo), or with --root DIR"
    DEST=
else
    [ -d "$ROOT" ] || fail "--root $ROOT: no such directory"
    DEST=$(CDPATH='' cd -- "$ROOT" && pwd)
fi

running() { # a service manager unit name
    [ -z "$ROOT" ] && command -v systemctl > /dev/null 2>&1 &&
        systemctl is-active --quiet "$1"
}

reload() { # what to say, then the command
    what=$1
    shift
    [ -z "$ROOT" ] || return 0
    "$@" || echo "install.sh: warning: $what failed: $*" >&2
}

if [ "$UNINSTALL" = 1 ]; then
    for f in "$RULES" "$BOARD_RULES" "$KEYFILE" "$NETWORKD"; do
        [ ! -e "$DEST/$f" ] || { rm -f "$DEST/$f" && echo "removed /$f"; }
    done
    reload "udev reload" udevadm control --reload
    if running NetworkManager; then reload "NetworkManager reload" nmcli connection reload; fi
    if running systemd-networkd; then reload "networkd reload" networkctl reload; fi
    echo "Uninstalled. The board's interface gets the computer's default name and handling the next time it comes up."
    exit 0
fi

for f in 70-bosphorus-usb.rules bosphorus-usb.nmconnection 70-bosphorus-usb.network; do
    [ -r "$KIT/$f" ] || fail "missing $KIT/$f"
done

install -D -m 0644 "$KIT/70-bosphorus-usb.rules" "$DEST/$RULES"
echo "installed /$RULES"

if [ -n "$BOARDS" ]; then
    # Keep the boards named before, except those named again or given again.
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' EXIT
    {
        echo "# Per-board names for the Bosphorus USB network interface; written by"
        echo "# host/linux/install.sh --board. Runs before 70-bosphorus-usb.rules."
        if [ -r "$DEST/$BOARD_RULES" ]; then
            grep -v '^#' "$DEST/$BOARD_RULES" | while IFS= read -r line; do
                keep=1
                for word in $BOARDS; do
                    case "$line" in
                    *"\"$word\""*) keep=0 ;;
                    esac
                done
                [ "$keep" = 0 ] || [ -z "$line" ] || printf '%s\n' "$line"
            done
        fi
        printf '%s' "$BOARDS" | while read -r name serial; do
            board_rule "$name" "$serial"
        done
    } > "$tmp"
    install -D -m 0644 "$tmp" "$DEST/$BOARD_RULES"
    echo "installed /$BOARD_RULES"
fi
reload "udev reload" udevadm control --reload

# Install a profile for each manager that runs; with --root, for both.
installed=0
if [ -n "$ROOT" ] || running NetworkManager; then
    install -D -m 0600 "$KIT/bosphorus-usb.nmconnection" "$DEST/$KEYFILE"
    echo "installed /$KEYFILE"
    reload "NetworkManager reload" nmcli connection reload
    installed=1
fi
if [ -n "$ROOT" ] || running systemd-networkd; then
    install -D -m 0644 "$KIT/70-bosphorus-usb.network" "$DEST/$NETWORKD"
    echo "installed /$NETWORKD"
    reload "networkd reload" networkctl reload
    installed=1
fi
[ "$installed" = 1 ] ||
    echo "install.sh: neither NetworkManager nor systemd-networkd runs; the udev rule alone names the interface" >&2

echo "Next: unplug the board's USB cable and plug it back in (or reboot the board)."
echo "Then run host/linux/check.sh: it prints the interface and the board's address."
