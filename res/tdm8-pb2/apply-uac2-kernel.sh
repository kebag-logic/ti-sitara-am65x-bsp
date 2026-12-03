#!/bin/sh
# SPDX-License-Identifier: MIT
# Kernel source-tree patch operation; no device access.
# Usage: apply-uac2-kernel.sh KERNEL_SOURCE
# Idempotently applies uac2-patches/ in order (f_uac2's request count for the
# capture endpoint alone) or verifies each is already present. Needs git or
# patch. Runs after apply-ncm-kernel.sh, whose patches its context includes.

# Source-tree operation only. No board, modules or gadget access.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
KSRC=${1:?usage: apply-uac2-kernel.sh KERNEL_SOURCE}
[ -f "$KSRC/Makefile" ] || { echo "not a kernel source tree: $KSRC" >&2; exit 1; }
for PATCH in "$HERE"/uac2-patches/0*.patch; do
    name=$(basename "$PATCH")
    if [ -e "$KSRC/.git" ]; then
        if git -C "$KSRC" apply --reverse --check "$PATCH" >/dev/null 2>&1; then
            echo "$name already applied"
        else
            git -C "$KSRC" apply --check "$PATCH"
            git -C "$KSRC" apply "$PATCH"
        fi
    else
        if patch -d "$KSRC" -p1 -F0 -R -f -s --dry-run < "$PATCH" >/dev/null 2>&1; then
            echo "$name already applied"
        else
            patch -d "$KSRC" -p1 -F0 -f --dry-run < "$PATCH"
            patch -d "$KSRC" -p1 -F0 -f < "$PATCH"
        fi
    fi
done
