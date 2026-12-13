#!/bin/sh
# Check boards/*.conf: plain assignments, every key the build scripts read, and
# no board fact written a second time in a script that reads the confs.
# Usage: tools/check-board-confs.sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

set -eu
cd "$(dirname "$0")/.."
KEYS="UBOOT_TREE UBOOT_OUT UBOOT_R5_CONFIG UBOOT_R5_DFU_CONFIG UBOOT_A53_CONFIG LOADER_TREES
UBOOT_VARIANT STAGE_DIR DTB_DIR BOOT_DIR SSH_HOST KERNEL_DTBS"
# Every shell script; the device tree names only in the top-level build
# scripts, as the kernel patch scripts and boot tests name the kernel's files.
READERS=$(git ls-files '*.sh' | grep -v '^linux/\|^milan-linux/\|^tools/check-board-confs.sh$')
DTB_READERS=$(git ls-files '*.sh' | grep -v / )
status=0

fail() {
	echo "$*" >&2
	status=1
}

# Sourcing runs no command: comments, blank lines and NAME=VALUE only.
check_syntax() {
	n=0
	while IFS= read -r line || [ -n "$line" ]; do
		n=$((n + 1))
		case "$line" in '' | '#'*) continue ;; esac
		case "${line%%#*}" in
		*'$('* | *'`'* | *';'* | *'&'* | *'|'*) fail "$1:$n: runs a command: $line" ;;
		[A-Z]*=*) ;;
		*) fail "$1:$n: not NAME=VALUE: $line" ;;
		esac
	done <"$1"
}

# CONF KEY: KEY's value, from a shell that sources nothing but CONF.
value() {
	env -i sh -c '. "./$1" && eval "printf %s \"\${$2-}\""' _ "$1" "$2"
}

check_keys() {
	for key in $KEYS; do
		env -i sh -c '. "./$1" && eval "[ \"\${$2+set}\" ]"' _ "$1" "$key" ||
			fail "$1: no $key"
	done
	case "$(value "$1" UBOOT_TREE)" in
	u-boot-pb | u-boot-official) ;;
	*) fail "$1: UBOOT_TREE is neither u-boot-pb nor u-boot-official" ;;
	esac
}

# FILE...: the code lines of FILE (comments dropped), each as FILE:LINE: TEXT.
code_lines() {
	for f in "$@"; do
		sed -n 's/[[:space:]]#.*$//; /^[[:space:]]*#/d; /^[[:space:]]*$/d; =; p' "$f" |
			sed "N; s|\n| |; s|^|$f:|"
	done
}

# CONF FACT FILE...: FACT in a code line of FILE is a second copy of it.
find_copies() {
	conf=$1 fact=$2
	shift 2
	pattern="(^|[^-A-Za-z0-9_])$(printf %s "$fact" | sed 's/[.]/[.]/g')([^-A-Za-z0-9_]|$)"
	code_lines "$@" | grep -E -- "$pattern" | sed "s|^|$conf: $fact also in |" | grep . >&2 && status=1
	return 0
}

check_copies() {
	for fact in "out_$(value "$1" UBOOT_OUT)" $(value "$1" STAGE_DIR) $(value "$1" BOOT_DIR) \
		$(value "$1" UBOOT_R5_CONFIG) $(value "$1" UBOOT_A53_CONFIG); do
		find_copies "$1" "$fact" $READERS
	done
	for fact in $(value "$1" KERNEL_DTBS); do
		find_copies "$1" "$fact" $DTB_READERS
	done
}

confs=$(ls boards/*.conf)
for conf in $confs; do
	check_syntax "$conf"
	check_keys "$conf"
	check_copies "$conf"
done
[ "$status" = 0 ] && echo "board confs: OK ($(echo $confs | wc -w) boards)"
exit "$status"
