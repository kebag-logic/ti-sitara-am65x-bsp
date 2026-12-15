#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
#
# The autoboot of both boards' U-Boot, on U-Boot's sandbox (a host build of
# the same tree), with each board's factory environment
# (res/sdcard/factory-env.txt, res/sdcard/sk-factory-env.txt) as its
# environment and the board's autoboot options:
#
#   sk    am62x_evm_a53_defconfig sets none: U-Boot's plain "Hit any key to
#         stop autoboot". With bootdelay 0 it boots at once and still reads
#         the console once first: a key already waiting there (held, or sent
#         repeatedly, from reset) stops it at the prompt.
#   pb2   am6232_pocketbeagle2_a53_defconfig: AUTOBOOT_KEYED, stopped by a
#         SPACE, or "d", waiting on the console; any other key boots.
#
# Each board's bootcmd is replaced by a marker (the sandbox has no card), the
# rest of its environment is the file's. Graded, per board:
#   1. no key: the countdown starts at 0 and bootcmd runs (no wait);
#   2. the board's stop key waiting at reset: bootcmd does not run, and the
#      prompt takes commands (the recovery path);
#   3. pb2: another key waiting: bootcmd runs (a stray character does not
#      stop it);
#   4. sk, with the environment's bootdelay at its former 2: the countdown
#      runs 2, 1, 0 before bootcmd (what bootdelay 0 removes). The sandbox's
#      console timing depends on the host's stdin, so the seconds are shown,
#      not graded: the board's 2.0 s is measured on the board.
#
# The A/B bootchooser (boot.scr) and the watchdog it starts are not U-Boot's
# autoboot: res/ab/test-pb2-bootchooser.sh and test-sk-boot-cmd.sh test them.
#
# usage: test-autoboot-sandbox.sh <U-Boot tree at res/uboot/loaders.pin's UBOOT_PB_REV> [<work dir>]
#   Builds the sandbox in <work dir> (a new temporary directory by default);
#   needs the host's U-Boot build tools (gcc, bison, flex, swig, openssl,
#   xxd). Applies res/uboot/fix-pylibfdt-swig.sh to the tree, as ./build.sh
#   SK does: a host tool's fix, no change to any board's binary.
# Exit 0 = pass, 1 = fail, 2 = usage.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
BSP=$(cd "$HERE/../.." && pwd)
UB=${1:?usage: test-autoboot-sandbox.sh <U-Boot tree> [<work dir>]}
[ -f "$UB/common/autoboot.c" ] || { echo "not a U-Boot tree: $UB" >&2; exit 2; }
UB=$(cd "$UB" && pwd)
W=${2:-$(mktemp -d)}
mkdir -p "$W"
W=$(cd "$W" && pwd)
JOBS=${JOBS:-$(nproc)}
# the host build's fix ./build.sh SK applies too (idempotent): its pylibfdt on SWIG >= 4.3
sh "$HERE/fix-pylibfdt-swig.sh" "$UB" > "$W/fix-pylibfdt-swig.log" 2>&1 ||
	{ echo "fix-pylibfdt-swig.sh failed: $W/fix-pylibfdt-swig.log" >&2; exit 2; }
FAILS=0
check() { # <label> <0|1> <detail>
	if [ "$2" = 0 ]; then echo "PASS $1: $3"; else echo "FAIL $1: $3"; FAILS=$((FAILS + 1)); fi
}

# <name> <env file> <bootdelay or ""> -> $W/<name>-env.txt: the file with the
# marker for bootcmd, and bootdelay replaced if given; without the board's
# console devices (stdin, stdout, stderr: its UART), which the sandbox has not
env_file() {
	out=$W/$1-env.txt
	grep -v -e '^bootcmd=' -e '^bootdelay=' -e '^std\(in\|out\|err\)=' "$2" > "$out"
	echo "bootcmd=echo AUTOBOOT-RAN; poweroff" >> "$out"
	bd=${3:-$(sed -n 's/^bootdelay=//p' "$2")}
	echo "bootdelay=$bd" >> "$out"
}

# <board> <dir>: sandbox_defconfig with the board's autoboot and the environment
# file $W/<dir>-env.txt
build() {
	O=$W/$2
	mkdir -p "$O"
	make -s -C "$UB" O="$O" NO_SDL=1 sandbox_defconfig > "$O/config.log" 2>&1 || return 1
	C="$UB/scripts/config --file $O/.config"
	# the environment is the factory file's, and nothing else's
	$C -d ENV_IS_IN_EXT4 -d ENV_IMPORT_FDT -e ENV_IS_NOWHERE -e USE_DEFAULT_ENV_FILE \
		--set-str DEFAULT_ENV_FILE "$W/$2-env.txt" -e CMD_POWEROFF -d VIDEO_SANDBOX_SDL
	# what the autoboot does not need and whose build needs more host tools
	# (gnutls, efitools, an EFI objcopy): EFI, its capsules, UPL and their tests
	$C -d TOOLS_MKEFICAPSULE -d EFI_LOADER -d EFI_CAPSULE_ON_DISK -d EFI_CAPSULE_AUTHENTICATE -d UNIT_TEST -d CMD_UPL -d UPL
	# the sandbox's own alarm watchdog, which a countdown of seconds outlasts (the
	# boards' RTI0 starts later, in boot.scr)
	$C -d WATCHDOG_AUTOSTART -d WDT_ALARM_SANDBOX
	# sandbox_defconfig's password autoboot off; then the board's own
	$C -d AUTOBOOT_ENCRYPTION -d AUTOBOOT_SHA256_FALLBACK -d AUTOBOOT_NEVER_TIMEOUT -d AUTOBOOT_STOP_STR_ENABLE
	if [ "$1" = pb2 ]; then
		D=$UB/configs/$(sh "$BSP/tools/board-conf.sh" pb2 UBOOT_A53_CONFIG)
		[ -f "$D" ] || D=$UB/configs/am6232_pocketbeagle2_a53_defconfig
		grep -qx CONFIG_AUTOBOOT_KEYED=y "$D" || { echo "no AUTOBOOT_KEYED in $D" >&2; return 1; }
		$C -e AUTOBOOT_KEYED \
			--set-str AUTOBOOT_PROMPT "$(sed -n 's/^CONFIG_AUTOBOOT_PROMPT="\(.*\)"$/\1/p' "$D" | sed 's/\\/\\\\/g')" \
			--set-str AUTOBOOT_DELAY_STR "$(sed -n 's/^CONFIG_AUTOBOOT_DELAY_STR="\(.*\)"$/\1/p' "$D")" \
			--set-str AUTOBOOT_STOP_STR "$(sed -n 's/^CONFIG_AUTOBOOT_STOP_STR="\(.*\)"$/\1/p' "$D")"
	else
		D=$UB/configs/$(sh "$BSP/tools/board-conf.sh" sk UBOOT_A53_CONFIG)
		[ -f "$D" ] || { echo "no $D" >&2; return 1; }
		! grep -q '^CONFIG_AUTOBOOT' "$D" || { echo "$D sets autoboot options: not U-Boot's plain one" >&2; return 1; }
		$C -d AUTOBOOT_KEYED
	fi
	make -s -C "$UB" O="$O" NO_SDL=1 olddefconfig > "$O/olddefconfig.log" 2>&1 || return 1
	# OPENSSL_ENGINE_STUBS: mkimage's signing code links on an OpenSSL without
	# the ENGINE API (4.0); this test signs nothing
	make -C "$UB" O="$O" NO_SDL=1 HOSTCFLAGS=-DOPENSSL_ENGINE_STUBS -j"$JOBS" u-boot u-boot.dtb > "$O/build.log" 2>&1 || { tail -20 "$O/build.log" >&2; return 1; }
}

# <dir> <input> <delay s before the input ends> -> the console output on stdout;
# the input arrives before U-Boot starts, so it waits on the console at reset.
# --autoboot_keyed: the sandbox's own switch for a keyed build's keyed autoboot
run() {
	{ printf '%b' "$2"; sleep "$3"; } | timeout 20 "$W/$1/u-boot" -D --autoboot_keyed 2>&1 |
		sed -u -e 's/\r//g' -e 's/\x08//g' -e 's/\x1b\[[0-9;?]*[A-Za-z]//g' | awk '{ "date +%s.%N" | getline t; close("date +%s.%N"); printf "%.3f %s\n", t, $0 }'
}
# <output>: seconds from U-Boot's first line to the marker, "none" without it
# (the countdown's line ends only once it has: it cannot time the wait)
gap() {
	a=$(echo "$1" | head -1 | cut -d' ' -f1)
	b=$(echo "$1" | grep -m1 ' AUTOBOOT-RAN$' | cut -d' ' -f1)
	[ -n "$a" ] && [ -n "$b" ] && awk -v a="$a" -v b="$b" 'BEGIN { printf "%.2f", b - a }' || echo none
}
# <output> <seconds>: the countdown's line, from <seconds> down to 0, and the marker
counted() {
	echo "$1" | grep -E -q "(to stop autoboot: +$2 |to abort autoboot in $2 seconds)" &&
		echo "$1" | grep -q ' AUTOBOOT-RAN$'
}

for board in sk pb2; do
	if [ "$board" = sk ]; then f=$BSP/res/sdcard/sk-factory-env.txt; else f=$BSP/res/sdcard/factory-env.txt; fi
	bd=$(sed -n 's/^bootdelay=//p' "$f")
	check "$board: the factory environment's bootdelay is 0" "$([ "$bd" = 0 ]; echo $?)" "bootdelay=$bd ($f)"
	env_file "$board" "$f" ""
	build "$board" "$board" || { check "$board: sandbox build" 1 "see $W/$board/*.log"; continue; }

	out=$(run "$board" "" 2)
	g0=$(gap "$out")
	check "$board: no key: no countdown, bootcmd runs" "$(counted "$out" 0; echo $?)" \
		"$(echo "$out" | grep -E 'autoboot|AUTOBOOT-RAN' | cut -d' ' -f2- | tr '\n' '|') $g0 s from U-Boot's first line"

	if [ "$board" = sk ]; then key=x; else key=' '; fi
	out=$(run "$board" "${key}echo PROMPT-TAKES-COMMANDS\npoweroff\n" 2)
	check "$board: '$key' waiting at reset stops autoboot, the prompt takes commands" \
		"$(! echo "$out" | grep -q ' AUTOBOOT-RAN$' && echo "$out" | grep -q ' PROMPT-TAKES-COMMANDS$'; echo $?)" \
		"$(echo "$out" | grep -E 'autoboot|PROMPT-TAKES|AUTOBOOT-RAN' | cut -d' ' -f2- | tr '\n' '|')"

	if [ "$board" = pb2 ]; then
		out=$(run "$board" "x" 2)
		check "pb2: another key waiting at reset does not stop it" "$([ "$(gap "$out")" != none ]; echo $?)" \
			"$(gap "$out") s to bootcmd"
	else
		env_file sk2 "$f" 2
		build sk sk2 || { check "sk: sandbox build, bootdelay 2" 1 "see $W/sk2/*.log"; continue; }
		out=$(run sk2 "" 6)
		check "sk: the former bootdelay 2 counts down 2, 1, 0 before bootcmd: what bootdelay 0 removes" \
			"$(counted "$out" 2 && echo "$out" | grep -E -q 'to stop autoboot: +2 +1 +0'; echo $?)" \
			"$(echo "$out" | grep -E 'autoboot|AUTOBOOT-RAN' | cut -d' ' -f2- | tr '\n' '|') ($(gap "$out") s against $g0 s on the sandbox)"
	fi
done
echo "test-autoboot-sandbox: $([ "$FAILS" = 0 ] && echo PASS || echo "FAIL ($FAILS)") (work dir $W)"
[ "$FAILS" = 0 ]
