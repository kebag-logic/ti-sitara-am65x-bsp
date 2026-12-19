#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install the Bosphorus USB network kit on a Linux computer.
#
# Usage:
#   sudo host/linux/install.sh                        install or update; enrol the boards plugged in
#   sudo host/linux/install.sh --enroll               only enrol the boards plugged in now (NetworkManager)
#   sudo host/linux/install.sh --board NAME SERIAL    also name one board NAME
#   sudo host/linux/install.sh --uninstall            remove what this installs
#   host/linux/install.sh --root DIR [...]            write under DIR, reload nothing; no profile
#                                                     unless --enroll (a package has no board)
#   host/linux/install.sh --print-board-rule NAME SERIAL
#
# What it installs (see docs/linux-hosts.md):
#   /etc/udev/rules.d/70-bosphorus-usb.rules            the name "bosphorus", the property BOSPHORUS_USB=1
#   /etc/udev/rules.d/69-bosphorus-boards.rules         per-board names (--board)
#   with NetworkManager: one profile per board plugged in at install, bound to its MAC,
#     /etc/NetworkManager/system-connections/bosphorus-usb-<MAC>.nmconnection
#   otherwise, with systemd-networkd:
#     /etc/systemd/network/70-bosphorus-usb.network     for every device with BOSPHORUS_USB=1
#   With --root: the networkd file; with --root DIR --enroll, only the profiles.
#
# A board is one USB device with vendor 1d6b, product 0104 and manufacturer
# Kebag-Logic (host/linux/check.sh --list). Profiles are bound to that board,
# never to an interface name. Per-board names: NAME is "bosphorus-" and 1 to 5
# lowercase letters or digits (Linux allows 15 characters); SERIAL is the
# board's USB serial number, as host/linux/check.sh prints it.
#
# It never touches another adapter's settings, and changes no running
# interface: a new name applies the next time the board's USB comes up.
# --uninstall removes only the files it wrote: a profile only when its file
# name and uuid are the ones enrolment gives that MAC.
set -eu

KIT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
ROOT=
STAGED=0
UNINSTALL=0
ENROLL_ONLY=0
BOARDS=
RULES=etc/udev/rules.d/70-bosphorus-usb.rules
BOARD_RULES=etc/udev/rules.d/69-bosphorus-boards.rules
PROFILES=etc/NetworkManager/system-connections
NETWORKD=etc/systemd/network/70-bosphorus-usb.network
# Our gadget, the same three keys as 70-bosphorus-usb.rules.
MATCH='SUBSYSTEM=="net", ACTION=="add", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", ATTRS{manufacturer}=="Kebag-Logic"'

fail() {
    echo "install.sh: $*" >&2
    exit 1
}

# NAME: bosphorus-<1..5 of a-z 0-9>.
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

# The profile's uuid for a MAC: a name-based UUID (version 3 layout), so the
# same board always gets the same profile, and uninstall knows its own.
profile_uuid() {
    printf 'bosphorus-usb %s' "$1" | md5sum |
        sed 's/^\(.\{8\}\)\(.\{4\}\).\(.\{3\}\).\(.\{3\}\)\(.\{12\}\).*/\1-\2-3\3-8\4-\5/'
}

# Whether FILE is a profile enrolment wrote: bosphorus-usb-<12 hex digits>
# and the uuid enrolment gives that MAC. The kit's first, single profile carried a
# fixed uuid. A hand-made profile with a similar name is never ours.
our_profile() {
    base=${1##*/}
    if [ "$base" = bosphorus-usb.nmconnection ]; then
        grep -qx 'uuid=6f1d5a3e-2b7c-4e0a-9c1d-b0b05e0a4b04' "$1"
        return
    fi
    hex=${base#bosphorus-usb-}
    hex=${hex%.nmconnection}
    case "$base" in bosphorus-usb-*.nmconnection) ;; *) return 1 ;; esac
    [ "${#hex}" -eq 12 ] || return 1
    case "$hex" in *[!0-9a-f]*) return 1 ;; esac
    mac=$(printf '%s' "$hex" | sed 's/../&:/g; s/:$//')
    grep -qx "uuid=$(profile_uuid "$mac")" "$1"
}

# "SERIAL NAME" of each rule in a per-board rules file.
board_fields() {
    sed -n 's/.*ATTRS{serial}=="\([^"]*\)", NAME="\([^"]*\)"$/\1 \2/p' "$1"
}

while [ $# -gt 0 ]; do
    case "$1" in
    --root)
        # An empty DIR would mean the live system: refuse it.
        [ $# -ge 2 ] && [ -n "$2" ] || fail "--root needs a directory, not an empty argument"
        ROOT=$2
        STAGED=1
        shift 2 ;;
    --board)
        [ $# -ge 3 ] || fail "--board needs NAME and SERIAL"
        [ "$ENROLL_ONLY" = 0 ] || fail "--board and --enroll: run them separately"
        board_rule "$2" "$3" > /dev/null
        # One name per serial and one serial per name, in this call.
        printf '%s' "$BOARDS" | while read -r name serial; do
            [ "$name" != "$2" ] && [ "$serial" != "$3" ] ||
                fail "--board $2 $3 conflicts with --board $name $serial"
        done
        BOARDS="$BOARDS$2 $3
"
        shift 3 ;;
    --enroll)
        [ -z "$BOARDS" ] || fail "--board and --enroll: run them separately"
        ENROLL_ONLY=1
        shift ;;
    --uninstall)
        UNINSTALL=1
        shift ;;
    --print-board-rule)
        [ $# -eq 3 ] || fail "--print-board-rule needs NAME and SERIAL only"
        board_rule "$2" "$3"
        exit 0 ;;
    -h | --help)
        sed -n '3,30p' "$0"
        exit 0 ;;
    *) fail "unknown argument \"$1\" (see --help)" ;;
    esac
done

if [ "$STAGED" = 0 ]; then
    [ "$(id -u)" -eq 0 ] || fail "run as root (sudo), or with --root DIR"
    DEST=
else
    [ -d "$ROOT" ] || fail "--root $ROOT: no such directory"
    # The physical directory: a symlink to /, or //, is the live system too.
    DEST=$(CDPATH='' cd -P -- "$ROOT" && pwd -P)
    if [ "$DEST" = / ] || [ "$DEST" -ef / ]; then
        fail "--root $ROOT: that is the live system; run without --root"
    fi
fi
[ "$UNINSTALL" = 0 ] || [ "$ENROLL_ONLY" = 0 ] || fail "--uninstall and --enroll: run them separately"

running() { # a service manager unit name
    [ "$STAGED" = 0 ] && command -v systemctl > /dev/null 2>&1 &&
        systemctl is-active --quiet "$1"
}

reload() { # what to say, then the command
    what=$1
    shift
    [ "$STAGED" = 0 ] || return 0
    "$@" || echo "install.sh: warning: $what failed: $*" >&2
}

# One NetworkManager profile per board plugged in now, bound to its MAC.
enroll() {
    boards=$(sh "$KIT/check.sh" --list) || {
        echo "install.sh: no board plugged in: plug it in, then run install.sh --enroll" >&2
        return 0
    }
    printf '%s\n' "$boards" | while read -r ifname mac serial; do
        case "$mac" in
        [0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]) ;;
        *) fail "board on $ifname: unexpected MAC \"$mac\"" ;;
        esac
        hex=$(printf '%s' "$mac" | tr -d :)
        uuid=$(profile_uuid "$mac")
        # 0: the MAC the board gave. Another value: set on this computer
        # (cloned, random); the profile follows that MAC, not the board's.
        assign=$(cat "${BOSPHORUS_SYSFS:-/sys}/class/net/$ifname/addr_assign_type" 2>/dev/null || echo 0)
        [ "$assign" = 0 ] ||
            echo "install.sh: warning: $ifname's MAC $mac was set on this computer (addr_assign_type $assign), not given by the board; the profile follows it" >&2
        tmp=$(mktemp)
        sed "/^#/!{s/@MACHEX@/$hex/g; s/@MAC@/$mac/g; s/@UUID@/$uuid/g;}" \
            "$KIT/bosphorus-usb.nmconnection.in" > "$tmp"
        install -D -m 0600 "$tmp" "$DEST/$PROFILES/bosphorus-usb-$hex.nmconnection"
        rm -f "$tmp"
        echo "enrolled board $serial ($ifname, MAC $mac): /$PROFILES/bosphorus-usb-$hex.nmconnection"
    done
}

if [ "$UNINSTALL" = 1 ]; then
    for f in "$RULES" "$BOARD_RULES" "$NETWORKD"; do
        [ ! -e "$DEST/$f" ] || { rm -f "$DEST/$f" && echo "removed /$f"; }
    done
    for f in "$DEST/$PROFILES"/bosphorus-usb*.nmconnection; do
        [ -e "$f" ] || continue
        if our_profile "$f"; then
            rm -f "$f" && echo "removed /${f#"$DEST/"}"
        else
            echo "install.sh: kept /${f#"$DEST/"}: not a profile this kit wrote" >&2
        fi
    done
    reload "udev reload" udevadm control --reload
    if running NetworkManager; then reload "NetworkManager reload" nmcli connection reload; fi
    if running systemd-networkd; then reload "networkd reload" networkctl reload; fi
    echo "Uninstalled. The board's interface gets the computer's default name and handling the next time it comes up."
    exit 0
fi

for f in 70-bosphorus-usb.rules bosphorus-usb.nmconnection.in 70-bosphorus-usb.network check.sh; do
    [ -r "$KIT/$f" ] || fail "missing $KIT/$f"
done

if [ "$ENROLL_ONLY" = 1 ]; then
    [ "$STAGED" = 1 ] || running NetworkManager || fail "--enroll is for NetworkManager, which does not run"
    enroll
    reload "NetworkManager reload" nmcli connection reload
    exit 0
fi

install -D -m 0644 "$KIT/70-bosphorus-usb.rules" "$DEST/$RULES"
echo "installed /$RULES"

if [ -n "$BOARDS" ]; then
    # Keep the boards named before, except a serial or a name given again:
    # compared field by field, never as text anywhere in the rule.
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' EXIT
    {
        echo "# Per-board names for the Bosphorus USB network interface; written by"
        echo "# host/linux/install.sh --board. Runs before 70-bosphorus-usb.rules."
        if [ -r "$DEST/$BOARD_RULES" ]; then
            board_fields "$DEST/$BOARD_RULES" | while read -r old_serial old_name; do
                keep=1
                while read -r name serial; do
                    [ "$serial" != "$old_serial" ] && [ "$name" != "$old_name" ] || keep=0
                done <<EOF
$BOARDS
EOF
                [ "$keep" = 0 ] || board_rule "$old_name" "$old_serial"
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

# One manager owns the board's interface: NetworkManager when it runs,
# otherwise systemd-networkd. With --root, both files, for a package.
installed=0
if [ "$STAGED" = 1 ]; then
    echo "staged: no NetworkManager profile (a package has no board); install.sh --root DIR --enroll adds them"
elif running NetworkManager; then
    enroll
    reload "NetworkManager reload" nmcli connection reload
    installed=1
fi
if [ "$STAGED" = 1 ] || { [ "$installed" = 0 ] && running systemd-networkd; }; then
    install -D -m 0644 "$KIT/70-bosphorus-usb.network" "$DEST/$NETWORKD"
    echo "installed /$NETWORKD"
    reload "networkd reload" networkctl reload
    installed=1
fi
[ "$installed" = 1 ] ||
    echo "install.sh: neither NetworkManager nor systemd-networkd runs; the udev rule alone names the interface" >&2

echo "Next: unplug the board's USB cable and plug it back in (or reboot the board)."
echo "Then run host/linux/check.sh: it prints the interface and the board's address."
