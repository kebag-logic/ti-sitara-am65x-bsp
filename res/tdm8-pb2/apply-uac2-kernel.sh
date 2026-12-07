#!/bin/sh
# SPDX-License-Identifier: MIT
# Apply the missing suffix of the UAC2 series after apply-ncm-kernel.sh.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
KSRC=${1:?usage: apply-uac2-kernel.sh KERNEL_SOURCE}
[ -f "$KSRC/Makefile" ] || { echo "not a kernel source tree: $KSRC" >&2; exit 1; }
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
set -- "$HERE"/uac2-patches/0*.patch
# Later patches change earlier context. Verify already installed patches by
# peeling them off a private copy in reverse order. Never reverse the source.
for path in $(sed -n 's|^+++ b/||p' "$@" | sort -u); do
    if [ -f "$KSRC/$path" ]; then
        mkdir -p "$scratch/$(dirname "$path")"
        cp "$KSRC/$path" "$scratch/$path"
    fi
done
installed=0
for file in $(printf '%s\n' "$@" | sort -r); do
    if patch -d "$scratch" -p1 -F0 -R -f -s --dry-run < "$file" >/dev/null 2>&1; then
        patch -d "$scratch" -p1 -F0 -R -f -s < "$file"
        installed=$((installed + 1))
    elif [ "$installed" -ne 0 ]; then
        echo "inconsistent UAC2 patch prefix at $(basename "$file")" >&2
        exit 1
    fi
done
for file do
    if [ "$installed" -gt 0 ]; then
        echo "$(basename "$file") already applied"
        installed=$((installed - 1))
    else
        patch -d "$KSRC" -p1 -F0 -f --dry-run < "$file"
        patch -d "$KSRC" -p1 -F0 -f < "$file"
    fi
done
