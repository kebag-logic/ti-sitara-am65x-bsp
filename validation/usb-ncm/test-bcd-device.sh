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
check invalid 0x0000 'VERSION_ID="3.96.28-beta1"'
check invalid-rc 0x0000 'VERSION_ID="4.0.2-rc01"'
check 4.0.2-rc0 0x4002 'VERSION_ID="4.0.2-rc0"'
check 4.0.2-rc1 0x4002 'VERSION_ID="4.0.2-rc1"'
check 4.0.2-rc3 0x4002 'VERSION_ID="4.0.2-rc3"'
check 4.0.2-rc4 0x4002 'VERSION_ID="4.0.2-rc4"'
check 4.0.2-rc5 0x4002 'VERSION_ID="4.0.2-rc5"'
check 4.0.2-rc6 0x4002 'VERSION_ID="4.0.2-rc6"'
check 4.0.2-rc7 0x4002 'VERSION_ID="4.0.2-rc7"'
check 4.0.2-rc8 0x4002 'VERSION_ID="4.0.2-rc8"'
check 4.0.2-rc9 0x4002 'VERSION_ID="4.0.2-rc9"'
check 4.0.2-rc10 0x4002 'VERSION_ID="4.0.2-rc10"'
check 4.0.2-rc11 0x4002 'VERSION_ID="4.0.2-rc11"'
check 4.0.2-rc12 0x4002 'VERSION_ID="4.0.2-rc12"'
check 4.0.2-rc13 0x4002 'VERSION_ID="4.0.2-rc13"'
check 4.0.2-rc14 0x4002 'VERSION_ID="4.0.2-rc14"'
check 4.0.2-rc15 0x4002 'VERSION_ID="4.0.2-rc15"'
check 4.0.2-rc16 0x4002 'VERSION_ID="4.0.2-rc16"'
check 4.0.2-rc17 0x4002 'VERSION_ID="4.0.2-rc17"'
check 4.0.2-rc18 0x4002 'VERSION_ID="4.0.2-rc18"'
check duplicate 0x0000 'VERSION_ID=3.96.28
VERSION_ID=3.96.29'
check 4.0.0 0x4000 'VERSION_ID="4.0.0"'
check 4.0.1 0x4001 'VERSION_ID=4.0.1'
check 4.1.0 0x4100 'VERSION_ID=4.1.0'
check 4.9.99 0x4999 'VERSION_ID=4.9.99'
check 5.2.7 0x5207 'VERSION_ID=5.2.7'
check 4-minor-overflow 0x0000 'VERSION_ID=4.10.0'
check 4-patch-overflow 0x0000 'VERSION_ID=4.0.100'
check major-overflow 0x0000 'VERSION_ID=10.0.0'
check 4-zero-padded 0x0000 'VERSION_ID=4.00.00'
check missing-field 0x0000 'BUILD_ID=3.96.28+123'
check missing-file 0x0000
