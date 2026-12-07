#!/bin/sh
# Usage: test-bcd-device.sh NEW_OUTPUT_DIR. Retains the release files and diagnostics.
set -eu
out=$1
mkdir "$out"
helper=$(dirname "$0")/../../br2-external/board/common/rootfs-overlay/usr/sbin/usb-bcd-device
check() {
    label=$1 expected=$2
    if [ "$#" -eq 3 ]; then printf '%s\n' "$3" > "$out/$label"; fi
    actual=$("$helper" "$out/$label" 2>"$out/$label.stderr")
    [ "$actual" = "$expected" ]
    if [ "$expected" = 0x0000 ]; then
        grep -q 'using 0x0000' "$out/$label.stderr"
    else
        [ ! -s "$out/$label.stderr" ]
    fi
    printf '%s -> %s\n' "$label" "$actual"
}
check 3.96.28 0x9628 'VERSION_ID="3.96.28"'
check 3.96.5 0x9605 "VERSION_ID='3.96.5'"
check 3.100.1 0x0000 'VERSION_ID=3.100.1'
check 3.9.8 0x0908 'VERSION_ID=3.9.8'
check patch-overflow 0x0000 'VERSION_ID=3.1.100'
check invalid 0x0000 'VERSION_ID="3.96.28-rc1"'
check duplicate 0x0000 'VERSION_ID=3.96.28
VERSION_ID=3.96.29'
check missing-field 0x0000 'BUILD_ID=3.96.28+123'
check missing-file 0x0000
