#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# S99bootgood's env_migrate() on a fake U-Boot environment: the board data's
# UBOOT_ENV_MIGRATE (avb.env) moves a stored variable from a former factory
# value to the board's current one, after the slot is marked good, and nothing
# else. fw_printenv and fw_setenv are faked on a NAME=VALUE file, as the
# image's libubootenv 0.3.7 answers: a variable not stored prints an empty
# line and exits 0.
#
#   - the SK-AM62B-P1 (bootdelay:2:0, as its post-build.sh adds it), a card
#     made before 4.0.4: bootdelay 2 becomes 0, one write, and the
#     bootchooser's BOOT_ORDER, BOOT_A_LEFT and BOOT_B_LEFT stay as they were;
#   - the same board once more: nothing left to write;
#   - a bootdelay set by hand (5): left alone; none stored (an empty value):
#     logged as not set, nothing written;
#   - fw_printenv failing (exit 1), or exiting 0 with "using default" on
#     stderr (the stored environment unreadable, its default 2): logged as
#     not read, nothing written;
#   - the PocketBeagle 2 (no UBOOT_ENV_MIGRATE in its avb.env), bootdelay 2
#     or 0: no write at all;
#   - a BOOT_* variable, a malformed entry (a field missing or empty, a
#     fourth field): refused, nothing written;
#   - fw_setenv failing: logged unconfirmed, the environment as it was;
#   - fw_setenv returning 0 but the value not reading back: logged
#     unconfirmed, never as done;
#   - S99bootgood calls it only after the slot is marked good, in both ways
#     of marking it;
#   - the SK's post-build.sh adds the key, and the PocketBeagle 2's avb.env
#     has none.
#
# usage: test-bootgood-env.sh [path to S99bootgood]
# Exit 0 = pass, 1 = fail.

set -u
HERE=$(cd "$(dirname "$0")" && pwd)
BR=$HERE/../../br2-external/board
S=${1:-$BR/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood}
T=$(mktemp -d) && [ -d "$T" ] || { echo "no temporary directory" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0
check() { # <label> <0|1> <detail>
	if [ "$2" = 0 ]; then echo "PASS $1: $3"; else echo "FAIL $1: $3"; FAILS=$((FAILS + 1)); fi
}

sed -n '/^env_migrate()/,/^}/p' "$S" > "$T/f.sh"
grep -q '^env_migrate()' "$T/f.sh" || { echo "FAIL no env_migrate() in $S" >&2; exit 1; }

# <env file> <UBOOT_ENV_MIGRATE or "-" for none> <setenv: ok|fail|lost> [<read: ok|fail|default>]:
# runs env_migrate, its log on stdout, each write in <env file>.writes
run() {
	ENVF=$1 MIGRATE=$2 SETENV=$3 READ=${4:-ok} sh -c '
		. "$1"
		log() { echo "log: $*"; }
		fw_printenv() {
			[ "$1" = -n ] || return 2
			case $READ in
			fail) echo "Cannot read environment" >&2; return 1 ;;
			default) echo "Cannot read environment, using default" >&2; echo 2; return 0 ;;
			esac
			grep -q "^$2=" "$ENVF" || { echo; return 0; }
			sed -n "s/^$2=//p" "$ENVF"
		}
		fw_setenv() {
			[ "$SETENV" != lost ] || return 0
			[ "$SETENV" = ok ] || return 1
			echo "$1=$2" >> "$ENVF.writes"
			grep -v "^$1=" "$ENVF" > "$ENVF.new"; echo "$1=$2" >> "$ENVF.new"; mv "$ENVF.new" "$ENVF"
		}
		[ "$MIGRATE" = - ] || UBOOT_ENV_MIGRATE=$MIGRATE
		env_migrate' sh "$T/f.sh"
}
# <file> <bootdelay or "-" for none>
store() {
	printf 'BOOT_ORDER=B A\nBOOT_A_LEFT=0\nBOOT_B_LEFT=3\nbootcmd=run findfdt; run envboot; bootflow scan -lb\n' > "$1"
	[ "$2" = - ] || echo "bootdelay=$2" >> "$1"
	rm -f "$1.writes"
}
writes() { cat "$1.writes" 2>/dev/null | tr '\n' ' '; }
chooser() { grep -E '^BOOT_' "$1" | sort | tr '\n' ' '; }

E=$T/env
SK=bootdelay:2:0
store "$E" 2
before=$(chooser "$E")
out=$(run "$E" "$SK" ok)
check "SK, a pre-4.0.4 card: bootdelay 2 -> 0, one write, the bootchooser's variables untouched" \
	"$([ "$(writes "$E")" = "bootdelay=0 " ] && grep -qx bootdelay=0 "$E" && [ "$(chooser "$E")" = "$before" ] &&
		echo "$out" | grep -q 'bootdelay 2 -> 0'; echo $?)" "writes: $(writes "$E")| $(chooser "$E")| $out"
rm -f "$E.writes"
out=$(run "$E" "$SK" ok)
check "SK, the next boot: nothing left to write" "$([ -z "$(writes "$E")" ] && [ -z "$out" ]; echo $?)" \
	"writes: '$(writes "$E")' log: '$out'"

store "$E" 5
out=$(run "$E" "$SK" ok)
check "SK, bootdelay 5 set by hand: left alone" "$([ -z "$(writes "$E")" ] && grep -qx bootdelay=5 "$E"; echo $?)" \
	"writes: '$(writes "$E")'"
store "$E" -
out=$(run "$E" "$SK" ok)
check "SK, no bootdelay stored (an empty value): logged as not set, nothing written" \
	"$([ -z "$(writes "$E")" ] && echo "$out" | grep -qx 'log: U-Boot environment: bootdelay not set; not changed'; echo $?)" \
	"writes: '$(writes "$E")' log: $out"
store "$E" 2
out=$(run "$E" "$SK" ok fail)
check "SK, fw_printenv failing: logged as not read, nothing written" \
	"$([ -z "$(writes "$E")" ] && echo "$out" | grep -q 'bootdelay not read (fw_printenv exit 1: Cannot read environment); not changed'; echo $?)" \
	"writes: '$(writes "$E")' log: $out"
out=$(run "$E" "$SK" ok default)
check "SK, the stored environment unreadable, its default 2 read: logged as not read, nothing written" \
	"$([ -z "$(writes "$E")" ] && echo "$out" | grep -q 'bootdelay not read (fw_printenv exit 0: Cannot read environment, using default); not changed'; echo $?)" \
	"writes: '$(writes "$E")' log: $out"

for d in 2 0; do
	store "$E" "$d"
	out=$(run "$E" - ok)
	check "PocketBeagle 2 (no UBOOT_ENV_MIGRATE), bootdelay $d: no write" \
		"$([ -z "$(writes "$E")" ] && [ -z "$out" ] && grep -qx "bootdelay=$d" "$E"; echo $?)" "writes: '$(writes "$E")'"
done

store "$E" 2
out=$(run "$E" "BOOT_A_LEFT:0:3 bootdelay:2 bootdelay bad-name:2:0 bootdelay:2: bootdelay::0 bootdelay:2:0:bad" ok)
check "a BOOT_* variable and malformed entries: refused, nothing written" \
	"$([ -z "$(writes "$E")" ] && grep -qx bootdelay=2 "$E" && [ "$(echo "$out" | grep -c 'refused\|is not NAME:FROM:TO')" = 7 ]; echo $?)" \
	"writes: '$(writes "$E")' log: $(echo "$out" | tr '\n' '|')"

store "$E" 2
out=$(run "$E" "$SK" fail)
check "fw_setenv failing: logged unconfirmed, the environment as it was" \
	"$(grep -qx bootdelay=2 "$E" && echo "$out" | grep -q 'bootdelay 2 -> 0 unconfirmed (fw_setenv exit 1, reads back 2)'; echo $?)" "$out"
store "$E" 2
out=$(run "$E" "$SK" lost)
check "fw_setenv returning 0, the value not reading back: unconfirmed, not logged as done" \
	"$(echo "$out" | grep -q 'unconfirmed (fw_setenv exit 0, reads back 2)' && ! echo "$out" | grep -q "factory value"; echo $?)" "$out"

# called only once the slot is marked good, in both ways of marking it
calls=$(sed -n '/^commit()/,/^}/p' "$S" | grep -c '^[[:space:]]*env_migrate$')
order=$(sed -n '/^commit()/,/^}/p' "$S" | grep -E 'marked good|BOOT_\$\{slot\}_LEFT=3 set directly|env_migrate$|return 0' |
	sed 's/^[[:space:]]*//' | tr '\n' '|')
check "S99bootgood: env_migrate after each good mark, and nowhere else" \
	"$([ "$calls" = 2 ] && [ "$(grep -c '^[[:space:]]*env_migrate$' "$S")" = 2 ] &&
		echo "$order" | grep -q 'marked good"|env_migrate|return 0|.*set directly"|env_migrate|return 0|'; echo $?)" \
	"$calls calls: $order"

check "the SK's post-build.sh adds UBOOT_ENV_MIGRATE=bootdelay:2:0; the PocketBeagle 2's avb.env has none" \
	"$(grep -qx 'add_key etc/avb/avb.env UBOOT_ENV_MIGRATE bootdelay:2:0' "$BR/ti-sk-am62b/post-build.sh" &&
		! grep -q UBOOT_ENV_MIGRATE "$BR/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env"; echo $?)" \
	"$(grep -n UBOOT_ENV_MIGRATE "$BR/ti-sk-am62b/post-build.sh" | tail -1)"

[ "$FAILS" = 0 ] && echo "test-bootgood-env: PASS" || echo "test-bootgood-env: FAIL ($FAILS)"
[ "$FAILS" = 0 ]
