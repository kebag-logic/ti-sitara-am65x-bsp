#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Resolve every br2-external defconfig against the Buildroot release fetch.sh pins; fail when Kconfig drops a line.
#
# usage: tools/check_defconfigs.sh WORK_DIR
#   BUILDROOT=DIR  resolve against this Buildroot tree instead of cloning the pinned release into WORK_DIR
#
# `make <name>_defconfig` exits 0 even when a symbol is unknown, renamed, or has unmet dependencies: Kconfig
# drops the line and writes a .config without it. This script resolves each defconfig in its own output
# directory under WORK_DIR and lists every line the resolved .config lost. It builds only Kconfig, so it
# needs make and a host C compiler, plus git and network access for the clone; it never builds an image.
set -euo pipefail

work=${1:?usage: tools/check_defconfigs.sh WORK_DIR}
repo=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
external=$repo/br2-external
mkdir -p "$work"
work=$(cd "$work" && pwd)

if [ -z "${BUILDROOT:-}" ]; then
    # fetch.sh is the one place the Buildroot release is pinned: read it instead of repeating the version here.
    url=$(sed -n 's/^BUILDROOT_REPO=\([^[:space:]]*\).*/\1/p' "$repo/fetch.sh")
    version=$(sed -n 's/^git clone -b \([^[:space:]]*\) \$BUILDROOT_REPO .*/\1/p' "$repo/fetch.sh")
    if [ -z "$url" ] || [ -z "$version" ]; then
        echo "defconfigs: cannot read the Buildroot repository and release from fetch.sh" >&2
        exit 2
    fi
    BUILDROOT=$work/buildroot-$version
    if [ ! -d "$BUILDROOT/.git" ]; then
        echo "defconfigs: cloning Buildroot $version"
        git clone -q --depth 1 -b "$version" "$url" "$BUILDROOT"
    fi
fi
echo "defconfigs: Buildroot $(git -C "$BUILDROOT" describe --tags --always 2>/dev/null || echo "at $BUILDROOT")"

failed=0
checked=0
for defconfig in "$external"/configs/*_defconfig; do
    name=$(basename "$defconfig")
    out=$work/out/$name
    log=$work/$name.log
    checked=$((checked + 1))
    if ! make -s -C "$BUILDROOT" O="$out" BR2_EXTERNAL="$external" "$name" >"$log" 2>&1; then
        echo "$name: make failed; the end of $log:"
        tail -n 20 "$log"
        failed=$((failed + 1))
        continue
    fi
    dropped=()
    lines=0
    while IFS= read -r line || [ -n "$line" ]; do
        case $line in
            '' | '#') continue ;;
            '# '*' is not set')
                symbol=${line#\# }
                symbol=${symbol%% *}
                grep -q "^$symbol=" "$out/.config" && dropped+=("$line")
                ;;
            '#'*) continue ;;
            *) grep -qxF -- "$line" "$out/.config" || dropped+=("$line") ;;
        esac
        lines=$((lines + 1))
    done <"$defconfig"
    if [ "${#dropped[@]}" -eq 0 ]; then
        echo "$name: OK ($lines lines resolved)"
    else
        echo "$name: FAIL (${#dropped[@]} of $lines lines are not in the resolved .config)"
        printf '  dropped: %s\n' "${dropped[@]}"
        failed=$((failed + 1))
    fi
done

if [ "$checked" -eq 0 ]; then
    echo "defconfigs: FAIL (no br2-external/configs/*_defconfig)"
    exit 1
fi
echo "defconfigs: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) ($checked defconfigs, $failed failed)"
[ "$failed" -eq 0 ]
