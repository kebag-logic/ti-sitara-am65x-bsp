#!/bin/sh
# SPDX-License-Identifier: MIT
# Usage: selftest.sh PATCHED_KERNEL NEW_OUTPUT_DIRECTORY
# BSP_ROOT optionally selects the BSP checkout; needs a C compiler and Python.
# Checks serializer, fake configfs and descriptor mutations without devices.
# Writes retained fixtures and a test executable; exits nonzero on failure.

# No root, devices, network or mounts. Keeps scratch output for review.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
KERNEL=${1:?usage: selftest.sh PATCHED_KERNEL NEW_OUTPUT_DIRECTORY}
OUT=${2:?usage: selftest.sh PATCHED_KERNEL NEW_OUTPUT_DIRECTORY}
BSP_ROOT=${BSP_ROOT:-$(CDPATH= cd -- "$HERE/../.." && pwd)}
export BSP_ROOT PYTHONDONTWRITEBYTECODE=1
mkdir "$OUT"
for band in control data; do
    prog=$(printf '%s' "$band" | tr '[:lower:]' '[:upper:]')
    installed="$BSP_ROOT/br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/usb-net-$band.bpf"
    python3 "$BSP_ROOT/validation/pb2-tsn/prio_bpf.py" "USB_$prog" > "$OUT/$band.bpf"
    cmp "$OUT/$band.bpf" "$installed"
done
python3 "$HERE/test-ntb.py" "$KERNEL" "$OUT"
python3 "$HERE/test-paced-functions.py" "$KERNEL"
sh "$HERE/test-bcd-device.sh" "$OUT/bcd-device"
python3 "$HERE/test-gadget.py" --out "$OUT/gadget"
python3 "$HERE/test-net-function.py" --out "$OUT/net-function"
cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined \
    -I"$KERNEL/drivers/usb/gadget" "$HERE/test-ms-os-20.c" -o "$OUT/test-ms-os-20"
"$OUT/test-ms-os-20" > "$OUT/kernel-descriptors.json"
python3 - "$OUT" <<'PYMERGE'
import json
from pathlib import Path
import sys
p = Path(sys.argv[1])
d = json.loads((p / "gadget/configfs.json").read_text())
d.update(json.loads((p / "kernel-descriptors.json").read_text()))
(p / "descriptors.json").write_text(json.dumps(d, indent=2) + "\n")
PYMERGE
python3 "$HERE/check-descriptors.py" "$OUT/descriptors.json"
python3 "$HERE/mutations.py" "$OUT/descriptors.json"
sh -n "$BSP_ROOT/br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh"
sh -n "$BSP_ROOT/res/tdm8-pb2/apply-ncm-kernel.sh"
sh -n "$BSP_ROOT/res/tdm8-pb2/apply-uac2-kernel.sh"
# The stored pre-change builder dump must continue to fail this contract.
if python3 "$HERE/check-descriptors.py" "$HERE/fixtures/pre-ncm.json"; then
    echo "FAIL: pre-NCM fixture was accepted" >&2
    exit 1
fi
echo "PASS: pre-change ECM fixture rejected"
