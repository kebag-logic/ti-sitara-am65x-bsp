#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Resolve every br2-external defconfig against the Buildroot release fetch.sh pins; fail when Kconfig drops a line.
#
# usage: tools/check_defconfigs.sh WORK_DIR
#   BUILDROOT=DIR  resolve against this Buildroot tree instead of cloning the pinned release into WORK_DIR;
#                  fetch.sh is then not read, and the report says so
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
# for the clone. A clone already in WORK_DIR is reused only when it is at the pinned release's tag.
#
# Exits 0 when every defconfig resolves. Exits 1 when one does not, none exists, a defconfig is not a readable
# regular file, or a grep that reads a resolved .config fails (one line, naming the file). Exits 2, with one
# "defconfigs:" line saying why, on a usage error, a repository git cannot find, a fetch.sh that cannot be
# read or pins nothing, a failed clone, a reused clone at another release, a BUILDROOT that is not a
# Buildroot tree, or a WORK_DIR it cannot make or write. Any other command that fails stops the run with
# exit 2 and a "defconfigs:" line naming that command, after the command's own message: no failure reads as
# a pass.
#
# Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
set -euo pipefail
# A backstop for a top-level command whose failure nothing below decides; each function decides its own.
trap 'echo "defconfigs: cannot continue: \"$BASH_COMMAND\" failed (exit status $?, line $LINENO)" >&2; exit 2' ERR

if [ $# -ne 1 ] || [ -z "$1" ]; then
    echo "usage: tools/check_defconfigs.sh WORK_DIR" >&2
    exit 2
fi
# The top directory's name ends at git's own newline: $(...) would also strip newlines that belong to it.
repo=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel && echo .) ||
    { echo "defconfigs: git cannot find the repository" >&2; exit 2; }
repo=${repo%$'\n.'}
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

# The first line of a command's error output, or its exit status when it printed none.
reason() { # <status> <output>
    local first=${2%%$'\n'*}
    echo "${first:-exit status $1}"
}

error=$(mkdir -p -- "$1" 2>&1) && work=$(cd -- "$1" 2>&1 && pwd -P && echo .) ||
    { echo "defconfigs: cannot use WORK_DIR $1: $(reason $? "${error:-$work}")" >&2; exit 2; }
work=${work%$'\n.'}

# Copy a file the run made, or a defconfig already found readable; a failure is the environment's, exit 2.
copy() { # <from> <to>
    local error
    error=$(cp -- "$1" "$2" 2>&1) ||
        { echo "defconfigs: cannot copy $1 to $2: $(reason $? "$error")" >&2; exit 2; }
}

# fetch.sh is the one place the Buildroot release is pinned: read it instead of repeating the version here.
# sed's status is kept apart from what it printed: output from a read that failed is not a pin.
pinned() { # <sed script>
    local value status=0
    value=$(sed -n "$1" "$repo/fetch.sh" 2>"$work/fetch.sh.err") || status=$?
    if [ "$status" -ne 0 ]; then
        echo "defconfigs: cannot read fetch.sh: $(reason "$status" "$(cat -- "$work/fetch.sh.err")")" >&2
        exit 2
    fi
    echo "$value"
}
if [ -n "${BUILDROOT:-}" ]; then
    pin="not read: BUILDROOT is given"
else
    url=$(pinned 's/^BUILDROOT_REPO=\([^[:space:]]*\).*/\1/p') || exit 2
    version=$(pinned 's/^git clone -b \([^[:space:]]*\) \$BUILDROOT_REPO .*/\1/p') || exit 2
    pin="pins $version"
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
echo "defconfigs: Buildroot $release; fetch.sh $pin"

# Whether a resolved .config holds a line: grep -q's status 0 is yes and 1 is no. Status 2 is grep's error:
# an unreadable file, or a pattern it cannot compile. Every pattern here is a fixed string or a symbol checked
# to be [A-Za-z0-9_]+, so it is the file, which must not read as "no": the run stops there, failing, with one
# line.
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

error=$(mkdir -p -- "$work/out" 2>&1) ||
    { echo "defconfigs: cannot use WORK_DIR $work: $(reason $? "$error")" >&2; exit 2; }
failed=0
for defconfig in "${defconfigs[@]}"; do
    name=${defconfig##*/}
    out=$work/out/$name
    log=$work/$name.log
    # Kconfig resolves a directory, or a file it cannot read, as a default configuration: that is this
    # defconfig's failure. The lines are then read from a copy cp made whole, as read alone cannot tell a read
    # error from the end of the file; a copy that fails is the environment's.
    why=
    if [ ! -f "$defconfig" ]; then
        why="not a regular file"
    elif [ ! -r "$defconfig" ]; then
        why="not readable"
    fi
    if [ -n "$why" ]; then
        echo "$name: FAIL (cannot read it: $why)"
        failed=$((failed + 1))
        continue
    fi
    lines_from=$work/out/$name.lines
    copy "$defconfig" "$lines_from"
    if ! make -s -C "$BUILDROOT" O="$out" BR2_EXTERNAL="$external" "$name" >"$log" 2>&1; then
        echo "$name: make failed; the end of $log:"
        tail -n 20 -- "$log" || echo "  (the log cannot be shown)"
        failed=$((failed + 1))
        continue
    fi
    resolved=$work/out/$name.config
    copy "$out/.config" "$resolved"
    findings=()
    unset_options=()
    lines=0
    while IFS= read -r line || [ -n "$line" ]; do
        case $line in
            '' | '#') continue ;;
            '# '*' is not set')
                symbol=${line#\# }
                symbol=${symbol%% *}
                if [[ ! $symbol =~ ^[A-Za-z0-9_]+$ ]]; then
                    findings+=("malformed: $line ($symbol is not a Kconfig symbol)")
                    lines=$((lines + 1))
                    continue
                fi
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
    done <"$lines_from"
    if has -x 'BR2_LEGACY=y' "$resolved"; then
        findings+=("legacy: the resolved .config sets BR2_LEGACY: a line enables a removed or renamed option")
    fi
    for symbol in "${unset_options[@]}"; do
        copy "$resolved" "$out/.config"
        echo "$symbol=y" >>"$out/.config" || { echo "defconfigs: cannot write $out/.config" >&2; exit 2; }
        if ! make -s -C "$BUILDROOT" O="$out" BR2_EXTERNAL="$external" olddefconfig >>"$log" 2>&1; then
            findings+=("probe: make olddefconfig failed with $symbol=y; see $log")
        elif has -x 'BR2_LEGACY=y' "$out/.config"; then
            findings+=("legacy: # $symbol is not set ($symbol is a removed or renamed option: it selects BR2_LEGACY)")
        fi
    done
    copy "$resolved" "$out/.config"
    if [ "${#findings[@]}" -eq 0 ]; then
        echo "$name: OK ($lines lines resolved)"
    else
        echo "$name: FAIL ($lines lines; findings: ${#findings[@]})"
        printf '  %s\n' "${findings[@]}"
        failed=$((failed + 1))
    fi
done

if [ "$failed" -eq 0 ]; then
    echo "defconfigs: OK (${#defconfigs[@]} defconfigs, 0 failed)"
    exit 0
fi
echo "defconfigs: FAIL (${#defconfigs[@]} defconfigs, $failed failed)"
exit 1
