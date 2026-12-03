#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Resolve every br2-external defconfig against the Buildroot release fetch.sh pins; fail when Kconfig drops a line.
#
# usage: tools/check_defconfigs.sh WORK_DIR
#   BUILDROOT=DIR  resolve against this Buildroot tree instead of cloning the pinned release into WORK_DIR
#
# `make <name>_defconfig` exits 0 even when a symbol is unknown, renamed, or has unmet dependencies: Kconfig
# drops the line and writes a .config without it. This script resolves each defconfig with Buildroot's own
# Kconfig, in its own output directory under WORK_DIR, and requires each of its lines, "# X is not set" lines
# included, verbatim in the resolved .config. It lists every line that is not, with the reason. Kconfig is the
# only parser: nothing here reads a Kconfig file.
#
# Buildroot keeps each removed or renamed option in its legacy menu, where Kconfig still writes it, and each
# one selects BR2_LEGACY. So the resolved .config must not set BR2_LEGACY, and each unset line is probed: with
# its option set, `make olddefconfig` must not set BR2_LEGACY either.
#
# Needs bash, make, a host C compiler (it builds Kconfig only, never an image), and git with network access
# for the clone. A clone already in WORK_DIR is reused only when it is at the pinned release's tag. Exits 0
# when every defconfig resolves; 1 when one does not, none exists, or a grep that reads a resolved .config
# fails (one line, naming the file); and 2, with one line saying why, on a usage error, a repository git
# cannot find, an unreadable pin in fetch.sh, a failed clone, a reused clone at another release, or a
# BUILDROOT that is not a Buildroot tree.
#
# Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
set -euo pipefail

if [ $# -ne 1 ] || [ -z "$1" ]; then
    echo "usage: tools/check_defconfigs.sh WORK_DIR" >&2
    exit 2
fi
repo=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel) ||
    { echo "defconfigs: git cannot find the repository" >&2; exit 2; }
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
        if ! git -c advice.detachedHead=false clone -q --depth 1 -b "$version" "$url" "$BUILDROOT" \
            2>"$work/clone.log"; then
            echo "defconfigs: cannot clone Buildroot $version from $url: $(head -n 1 "$work/clone.log")" >&2
            exit 2
        fi
    fi
    # A clone left by an earlier run, or by an interrupted one, must still be the pinned release.
    cloned=$(git -C "$BUILDROOT" describe --tags --exact-match 2>/dev/null) || cloned="no release tag"
    if [ "$cloned" != "$version" ]; then
        echo "defconfigs: $BUILDROOT is at $cloned, but fetch.sh pins $version: remove it to clone again" >&2
        exit 2
    fi
fi
if [ ! -f "$BUILDROOT/Makefile" ] || [ ! -f "$BUILDROOT/Config.in" ]; then
    echo "defconfigs: $BUILDROOT is not a Buildroot tree (no Makefile and Config.in)" >&2
    exit 2
fi
release=$(git -C "$BUILDROOT" describe --tags --always 2>/dev/null || echo "without git metadata")
echo "defconfigs: Buildroot $release; fetch.sh pins ${version:-no readable release}"

# Whether a resolved .config holds a line: grep -q's status 0 is yes and 1 is no. Any other status is a grep
# that could not read the file, which must not read as "no": the run stops there, failing, with one line.
has() { # <grep arguments, the file last>
    local status=0 error
    error=$(grep -q "$@" 2>&1) || status=$?
    if [ "$status" -gt 1 ]; then
        error=${error%%$'\n'*}
        echo "defconfigs: FAIL (cannot inspect ${*: -1}: ${error:-grep exit status $status})"
        exit 1
    fi
    return "$status"
}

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
    resolved=$work/out/$name.config
    cp "$out/.config" "$resolved"
    findings=()
    unset_options=()
    lines=0
    while IFS= read -r line || [ -n "$line" ]; do
        case $line in
            '' | '#') continue ;;
            '# '*' is not set')
                symbol=${line#\# }
                symbol=${symbol%% *}
                # Kconfig writes "# X is not set" for every option it knows and shows that has no value. It writes
                # nothing for an unknown option, one an unmet dependency hides, or one without a prompt (such as
                # Buildroot's BR2_SKIP_LEGACY, set from the environment), and "X=y" for one a select forces.
                if has -xF -- "$line" "$resolved"; then
                    unset_options+=("$symbol")
                elif has "^$symbol=" "$resolved"; then
                    findings+=("dropped: $line ($symbol is set: a select or a default overrides it)")
                else
                    findings+=("dropped: $line (no line for $symbol: unknown, hidden by a dependency, or no prompt)")
                fi
                ;;
            '#'*) continue ;;
            *)
                has -xF -- "$line" "$resolved" || findings+=("dropped: $line (not in the resolved .config)")
                ;;
        esac
        lines=$((lines + 1))
    done <"$defconfig"
    if has -x 'BR2_LEGACY=y' "$resolved"; then
        findings+=("legacy: the resolved .config sets BR2_LEGACY: a line enables a removed or renamed option")
    fi
    for symbol in "${unset_options[@]}"; do
        { cat "$resolved"; echo "$symbol=y"; } >"$out/.config"
        if ! make -s -C "$BUILDROOT" O="$out" BR2_EXTERNAL="$external" olddefconfig >>"$log" 2>&1; then
            findings+=("probe: make olddefconfig failed with $symbol=y; see $log")
        elif has -x 'BR2_LEGACY=y' "$out/.config"; then
            findings+=("legacy: # $symbol is not set ($symbol is a removed or renamed option: it selects BR2_LEGACY)")
        fi
    done
    cp "$resolved" "$out/.config"
    if [ "${#findings[@]}" -eq 0 ]; then
        echo "$name: OK ($lines lines resolved)"
    else
        echo "$name: FAIL ($lines lines; findings: ${#findings[@]})"
        printf '  %s\n' "${findings[@]}"
        failed=$((failed + 1))
    fi
done

echo "defconfigs: $([ "$failed" -eq 0 ] && echo OK || echo FAIL) (${#defconfigs[@]} defconfigs, $failed failed)"
[ "$failed" -eq 0 ]
