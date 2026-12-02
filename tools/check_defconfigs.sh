#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Resolve every br2-external defconfig against the Buildroot release fetch.sh pins; fail when Kconfig drops a line.
#
# usage: tools/check_defconfigs.sh WORK_DIR
#   BUILDROOT=DIR  resolve against this Buildroot tree instead of cloning the pinned release into WORK_DIR
#
# `make <name>_defconfig` exits 0 even when a symbol is unknown, renamed, or has unmet dependencies: Kconfig
# drops the line and writes a .config without it. This script resolves each defconfig in its own output
# directory under WORK_DIR and lists every line the resolved .config lost, with the reason.
#
# Needs bash, make, a host C compiler (it builds Kconfig only, never an image), and git with network access
# for the clone. Exits 0 when every defconfig resolves, 1 when one does not or none exists, and 2 on a usage
# error, an unreadable pin in fetch.sh, or a BUILDROOT that is not a Buildroot tree.
#
# Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
set -euo pipefail

if [ $# -ne 1 ] || [ -z "$1" ]; then
    echo "usage: tools/check_defconfigs.sh WORK_DIR" >&2
    exit 2
fi
repo=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
external=$repo/br2-external

# Fail before any clone when there is nothing to check. nullglob makes an empty match an empty list, not the
# pattern itself.
shopt -s nullglob
defconfigs=("$external"/configs/*_defconfig)
shopt -u nullglob
if [ "${#defconfigs[@]}" -eq 0 ]; then
    echo "defconfigs: FAIL (no br2-external/configs/*_defconfig)"
    exit 1
fi

mkdir -p "$1"
work=$(cd "$1" && pwd)

# fetch.sh is the one place the Buildroot release is pinned: read it instead of repeating the version here.
pinned() { sed -n "$1" "$repo/fetch.sh" 2>/dev/null || true; }
url=$(pinned 's/^BUILDROOT_REPO=\([^[:space:]]*\).*/\1/p')
version=$(pinned 's/^git clone -b \([^[:space:]]*\) \$BUILDROOT_REPO .*/\1/p')
if [ -z "${BUILDROOT:-}" ]; then
    if [ -z "$url" ] || [ -z "$version" ]; then
        echo "defconfigs: cannot read the Buildroot repository and release from fetch.sh" >&2
        exit 2
    fi
    BUILDROOT=$work/buildroot-$version
    if [ ! -d "$BUILDROOT/.git" ]; then
        echo "defconfigs: cloning Buildroot $version"
        git -c advice.detachedHead=false clone -q --depth 1 -b "$version" "$url" "$BUILDROOT"
    fi
fi
if [ ! -f "$BUILDROOT/Makefile" ] || [ ! -f "$BUILDROOT/Config.in" ]; then
    echo "defconfigs: $BUILDROOT is not a Buildroot tree (no Makefile and Config.in)" >&2
    exit 2
fi
tree=$(git -C "$BUILDROOT" describe --tags --always 2>/dev/null || echo "without git metadata")
echo "defconfigs: Buildroot $tree; fetch.sh pins ${version:-no readable release}"

# Every symbol a Kconfig file defines, except the options in Config.in.legacy's "Legacy config options" menu.
# Those are renamed or removed options, kept only so that enabling one stops the build, so an unset line naming
# one disables nothing. The two real options before that menu still count.
symbols=$work/kconfig-symbols
{
    grep -rhoE '^[[:space:]]*(menu)?config[[:space:]]+[A-Za-z0-9_]+' --include='Config*.in*' \
        --exclude='Config.in.legacy' "$BUILDROOT" "$external" || true
    awk '/^menu "Legacy config options"/ { exit } $1 == "config" || $1 == "menuconfig"' \
        "$BUILDROOT/Config.in.legacy" 2>/dev/null || true
} | awk '{ print $2 }' | sort -u >"$symbols"

failed=0
for defconfig in "${defconfigs[@]}"; do
    name=$(basename "$defconfig")
    out=$work/out/$name
    log=$work/$name.log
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
                # Kconfig writes no line at all for a symbol an unmet dependency hides, so an unset request
                # is met when the symbol has no value in .config, and only if Kconfig knows the name.
                symbol=${line#\# }
                symbol=${symbol%% *}
                if grep -q "^$symbol=" "$out/.config"; then
                    dropped+=("$line ($symbol is set: a select or a default overrides it)")
                elif ! grep -qxF -- "$symbol" "$symbols"; then
                    dropped+=("$line ($symbol is not a current Kconfig option)")
                fi
                ;;
            '#'*) continue ;;
            *)
                # Kconfig writes a value it keeps exactly as a defconfig states it, so a value line is met
                # only by the same line in .config.
                grep -qxF -- "$line" "$out/.config" || dropped+=("$line (not in the resolved .config)")
                ;;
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

echo "defconfigs: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) (${#defconfigs[@]} defconfigs, $failed failed)"
[ "$failed" -eq 0 ]
