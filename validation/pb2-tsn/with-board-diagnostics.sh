#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Run with exclusive access to the board. The command runs on the host.
set -eu
host=${1:?usage: with-board-diagnostics.sh HOST COMMAND [ARG ...]}
shift
[ "$#" -gt 0 ] || exit 2
remote() { ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "$@"; }

boot_mode() {
    previous=$(remote cat /proc/sys/kernel/random/boot_id) || return 1
    remote avb-diag "$1" || return 1
    remote 'sync && reboot' || :
    attempts=0
    while [ "$attempts" -lt 90 ]; do
        current=$(remote 'test "$(cat /run/bootgood)" = good && cat /proc/sys/kernel/random/boot_id' 2>/dev/null) &&
            [ "$previous" != "$current" ] && return 0
        attempts=$((attempts + 1))
        sleep 2
    done
    echo "Board did not complete a new healthy boot" >&2
    return 1
}

restore() {
    result=$?
    trap - 0 HUP INT TERM
    if ! boot_mode off || ! remote '! avb-diag enabled && ! pidof cyclictest && ! test -e /run/milan-obs/found'; then
        echo "Failed to verify diagnostics off after qualification" >&2
        exit 1
    fi
    exit "$result"
}
remote 'command -v avb-diag >/dev/null' || exit 1
trap restore 0
trap 'exit 1' HUP INT TERM
boot_mode on
remote 'avb-diag enabled && test -s /run/avb-trace/avb-trace.pid && kill -0 "$(cat /run/avb-trace/avb-trace.pid)" && test -e /run/milan-obs/found && milan-dp | grep -q "^MEDIA_DIAG "'
"$@"
