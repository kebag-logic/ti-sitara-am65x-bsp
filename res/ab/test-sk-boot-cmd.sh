#!/bin/sh
# Usage: test-sk-boot-cmd.sh [BSP root]
# Inputs: res/ab/pb2-boot.cmd.in and res/ab/sk-boot.sed of the tree.
# Output: PASS/FAIL lines; exit 0 = pass, 1 = fail.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# The SK-AM62B-P1's bootchooser is the PocketBeagle 2's (res/ab/sk-boot.sed):
# check that rendering it changes exactly the board's lines, and nothing of
# the slot choice, the retry, saveenv, the watchdog or booti.
#
#   S1  of the PocketBeagle 2's commands, only its four LED lines, its device
#       tree default and load, and its pb2.boot= tag differ
#   S2  in their place the SK has sk_dtb, k3-am625-sk-usb.dtb and sk.boot=,
#       and no other command
#   S3  the SK script keeps the PocketBeagle 2's @APPEND@ and @BOOTVER@, the
#       environment copies (mmc 1, sectors 0x400/0x600, 0xf8 each), the
#       watchdog (watchdog@e000000, 60 s) and booti
#   S4  its header names the SK and where it comes from
set -u

BSP=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
PB2=$BSP/res/ab/pb2-boot.cmd.in
SED=$BSP/res/ab/sk-boot.sed
T=$(mktemp -d) && [ -d "$T" ] || { echo "no temporary directory" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
fail=0

check() { # <id> <what> <ok: 0 = yes>
	if [ "$3" -eq 0 ]; then
		echo "PASS $1 $2"
	else
		echo "FAIL $1 $2"
		fail=1
	fi
}

sed -f "$SED" "$PB2" > "$T/sk.cmd" || { echo "FAIL render"; exit 1; }
cmds() { sed '/^[[:space:]]*#/d; /^[[:space:]]*$/d' "$1"; }
cmds "$PB2" > "$T/pb2.cmds"
cmds "$T/sk.cmd" > "$T/sk.cmds"

# what only one side has, in order
diff "$T/pb2.cmds" "$T/sk.cmds" | sed -n 's/^< //p' > "$T/pb2.only"
diff "$T/pb2.cmds" "$T/sk.cmds" | sed -n 's/^> //p' > "$T/sk.only"

cat > "$T/pb2.want" << 'EOF'
led led-1 on
led led-2 on
led led-3 on
led led-4 on
test -n "${pb2_dtb}" || setenv pb2_dtb k3-am62-pocketbeagle2-ethcap.dtb
setenv cargs "@APPEND@ panic=5 pb2.boot=@BOOTVER@"
ext4load mmc 1:${rootpart} ${fdt_addr_r} /boot/${pb2_dtb}
EOF
cat > "$T/sk.want" << 'EOF'
test -n "${sk_dtb}" || setenv sk_dtb k3-am625-sk-usb.dtb
setenv cargs "@APPEND@ panic=5 sk.boot=@BOOTVER@"
ext4load mmc 1:${rootpart} ${fdt_addr_r} /boot/${sk_dtb}
EOF

cmp -s "$T/pb2.only" "$T/pb2.want"
check S1 "PocketBeagle 2 lines the SK changes: $(wc -l < "$T/pb2.only") (want 7: four LEDs, device tree x2, pb2.boot=)" $?
cmp -s "$T/sk.only" "$T/sk.want"
check S2 "SK lines in their place: $(wc -l < "$T/sk.only") (want 3: sk_dtb x2, sk.boot=)" $?

ok=0
for want in '@APPEND@' '@BOOTVER@' \
	'if mmc dev 1 && mmc read ${bc_e1} 400 f8 && mmc read ${bc_e2} 600 f8; then' \
	'ext4load mmc 1:${rootpart} ${kernel_addr_r} /boot/Image.gz' \
	'if wdt dev watchdog@e000000; then' 'wdt start 60000' \
	'booti ${kernel_addr_r} - ${fdt_addr_r}'; do
	grep -qF -- "$want" "$T/sk.cmds" || { echo "  missing: $want"; ok=1; }
done
check S3 "the SK keeps the placeholders, the environment copies, the watchdog and booti" "$ok"

head -n 1 "$T/sk.cmd" | grep -q '^# RAUC A/B bootchooser for the TI SK-AM62B-P1'
check S4 "the header names the SK-AM62B-P1" $?

exit "$fail"
