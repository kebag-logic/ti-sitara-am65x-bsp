#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of what a fail-closed S95avb leads to on an A/B card, boot after
# boot: the tree's own S95avb, S99bootgood and S04watchdog (their paths moved
# under a temporary root) and U-Boot's slot chooser (res/ab/pb2-boot.cmd.in,
# its shell-compatible part, with setenv, setexpr, saveenv and reset as
# functions over a file that stands in for the U-Boot environment).
#
#   - slot A whose avb-irq.sh napi fails, slot B healthy, 3 attempts each:
#     A boots three times; each time S95avb exits 1 before gPTP and the Milan
#     daemons, S99bootgood never marks the slot good, S04watchdog's deadline
#     (150 s, the scripts' defaults) reboots; then the chooser takes B, which
#     is marked good and not rebooted;
#   - slot A failing with slot B's attempts used up: A boots, is not marked
#     good, and the deadline leaves it up (no reboot);
#   - avb-irq.sh pin failing (the control relay not placed): the same as napi;
#   - a healthy boot of A: S95avb starts the stack, the slot is marked good
#     (its attempts back to 3), no reboot;
#   - a boot without rauc.slot= (not an A/B card): no deadline.
#
# The stand-ins: avb-irq.sh (napi and pin exit as the case says; pin records
# the control relay placed or refused, as the tree's records it for
# S99bootgood), the other
# avb-*.sh and milan-bridge.sh record their calls; pidof finds what was
# started; rauc status mark-good resets the slot's attempts to 3 (RAUC's
# U-Boot backend, boot-attempts not set); fw_printenv reads the environment
# file; sleep records its argument and returns at once, so S04watchdog, run
# last, decides as it would 150 s into the boot. Nothing reboots.
#
# usage: test-boot-chain.sh [BSP root]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=${1:-$(cd "$HERE/../.." && pwd)}
OVL=$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay
CMD=$BSP/res/ab/pb2-boot.cmd.in
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0
ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

for f in "$OVL/etc/init.d/S95avb" "$OVL/etc/init.d/S99bootgood" "$OVL/etc/init.d/S04watchdog" "$CMD"; do
	[ -f "$f" ] || { bad "no $f"; exit 1; }
done

mkdir -p "$T/sbin" "$T/bin" "$T/run" "$T/cpu" "$T/net/eth0" "$T/wd"
echo 1 > "$T/net/eth0/avb_open_id"
echo 0-3 > "$T/cpu/online"
echo 0-3 > "$T/cpu/possible"
for s in avb-cgroup.sh avb-shaper.sh avb-prio.sh avb-link.sh; do
	printf '#!/bin/sh\necho "%s $*" >> "%s/log"\n' "$s" "$T" > "$T/sbin/$s"
done
printf '#!/bin/sh\necho "avb-gptp.sh $*" >> "%s/log"\n[ "$1" != start ] || echo flexptpd >> "%s/running"\n' \
	"$T" "$T" > "$T/sbin/avb-gptp.sh"
printf '#!/bin/sh\necho "milan-bridge.sh $*" >> "%s/log"\n[ "$1" != start ] || printf "milan-ctrld\\nmilan-mediad\\n" >> "%s/running"\n' \
	"$T" "$T" > "$T/sbin/milan-bridge.sh"
cat > "$T/sbin/avb-irq.sh" << EOF
#!/bin/sh
echo "avb-irq.sh \$*" >> "$T/log"
case "\$1" in napi|pin) rc=\$(cat "$T/\$1-rc") ;; *) exit 0 ;; esac
if [ "\$1" = pin ]; then
	mkdir -p "$T/run/avb"
	if [ "\$rc" = 0 ]; then echo placed; else echo refused; fi > "$T/run/avb/relay"
fi
exit "\$rc"
EOF
printf '#!/bin/sh\ngrep -qx "$1" "%s/running" 2>/dev/null\n' "$T" > "$T/bin/pidof"
printf '#!/bin/sh\necho "sleep $*" >> "%s/log"\n' "$T" > "$T/bin/sleep"
printf '#!/bin/sh\necho REBOOT >> "%s/log"\n' "$T" > "$T/bin/reboot"
# rauc status mark-good: the booted slot's attempts back to 3
cat > "$T/bin/rauc" << EOF
#!/bin/sh
echo "rauc \$*" >> "$T/log"
[ "\$*" = "status mark-good" ] || exit 0
s=\$(sed -n 's/.*rauc\.slot=\([AB]\).*/\1/p' "$T/cmdline")
[ -n "\$s" ] || exit 1
. "$T/uboot.env"
eval "BOOT_\${s}_LEFT=3"
printf 'BOOT_ORDER="%s"\nBOOT_A_LEFT=%s\nBOOT_B_LEFT=%s\n' "\$BOOT_ORDER" "\$BOOT_A_LEFT" "\$BOOT_B_LEFT" > "$T/uboot.env"
EOF
printf '#!/bin/sh\n[ "$1" != -n ] || shift\n. "%s/uboot.env"\neval "echo \\${$1:-}"\n' "$T" > "$T/bin/fw_printenv"
for s in usleep modprobe logger start-stop-daemon fw_setenv ip; do printf '#!/bin/sh\nexit 0\n' > "$T/bin/$s"; done
chmod +x "$T/sbin"/* "$T/bin"/*
printf '%s\n' AVB_INTERFACE=eth0 AVB_STACK=native AVB_ALLMULTI=no AVB_PRIO=yes > "$T/env"
# the deadline the board has: avb.env's, or the scripts' defaults
grep -E '^(BOOTGOOD_WAIT_S|BOOT_DEADLINE_S)=' "$OVL/etc/avb/avb.env" >> "$T/env"
WAIT_S=$(. "$T/env"; echo "${BOOTGOOD_WAIT_S:-90}")
DEADLINE_S=$(. "$T/env"; echo "${BOOT_DEADLINE_S:-$((WAIT_S + 60))}")

moved() { # <script>: its paths under $T
	sed -e "s|/usr/sbin/|$T/sbin/|g" -e "s|^ENV_FILE=/etc/avb/avb.env|ENV_FILE=$T/env|" \
		-e "s|/sys/devices/system/cpu/|$T/cpu/|g" -e "s|/sys/class/net/|$T/net/|g" -e "s|/proc/cmdline|$T/cmdline|g" \
		-e "s|/run/|$T/run/|g" -e "s|/\\.bootgood-probe|$T/probe|g" -e "s|/sys/class/watchdog/|$T/wd/|g" "$1"
}
moved "$OVL/etc/init.d/S95avb" > "$T/S95avb"
moved "$OVL/etc/init.d/S99bootgood" > "$T/S99bootgood"
moved "$OVL/etc/init.d/S04watchdog" > "$T/S04watchdog"
# the chooser: from the attempt defaults to its "BOOTCHOOSER: slot" line (every boot here has a stored BOOT_ORDER; test-pb2-bootchooser.sh runs the retry)
sed -n '/^test -n "\${BOOT_A_LEFT}"/,/^echo "BOOTCHOOSER: slot/p' "$CMD" > "$T/chooser"
grep -q 'setexpr BOOT_A_LEFT' "$T/chooser" || { bad "no slot chooser in $CMD"; exit 1; }

setenv() { eval "$1=\"\${2:-}\""; }
setexpr() { eval "$1=\$(($2 $3 $4))"; }
saveenv() { printf 'BOOT_ORDER="%s"\nBOOT_A_LEFT=%s\nBOOT_B_LEFT=%s\n' "$BOOT_ORDER" "$BOOT_A_LEFT" "$BOOT_B_LEFT" > "$T/uboot.env"; }
reset() { echo RESET >> "$T/log"; }

# one boot: the chooser picks a slot, then S95avb, S99bootgood and, as 150 s
# later, S04watchdog's deadline. <napi rc of A> <pin rc of A> [noab]; slot B
# is healthy. Sets slot, s95, verdict, marks, sleeps, reboots, said.
boot() {
	: > "$T/log"
	: > "$T/running"
	rm -f "$T/run/avb.boot" "$T/run/bootgood" "$T/run/bootdeadline.pid" "$T/run/avb/relay"
	. "$T/uboot.env"
	pb2_dtb= cargs= bootslot= rootpart= bc_retry=
	. "$T/chooser" > "$T/chooser.out"
	slot=$bootslot
	if [ "${3:-}" = noab ]; then echo "console=ttyS2 root=/dev/mmcblk1p2" > "$T/cmdline"
	else echo "console=ttyS2 rauc.slot=$slot root=/dev/mmcblk1p$rootpart" > "$T/cmdline"; fi
	if [ "$slot" = A ]; then echo "$1" > "$T/napi-rc"; echo "$2" > "$T/pin-rc"
	else echo 0 > "$T/napi-rc"; echo 0 > "$T/pin-rc"; fi
	echo $$ > "$T/run/watchdog.pid"
	AVB_ENV="$T/env" PATH="$T/bin:$PATH" sh "$T/S95avb" start > "$T/s95.out" 2>&1
	s95=$?
	AVB_ENV="$T/env" PATH="$T/bin:$PATH" sh "$T/S99bootgood" start > "$T/bg.out" 2>&1
	i=0
	while [ ! -s "$T/run/bootgood" ] && [ "$i" -lt 100 ]; do /bin/sleep 0.1; i=$((i + 1)); done
	AVB_ENV="$T/env" PATH="$T/bin:$PATH" sh "$T/S04watchdog" start > "$T/wd.out" 2>&1
	i=0
	while [ -s "$T/run/bootdeadline.pid" ] && kill -0 "$(cat "$T/run/bootdeadline.pid")" 2>/dev/null && [ "$i" -lt 100 ]; do
		/bin/sleep 0.1
		i=$((i + 1))
	done
	/bin/sleep 0.2
	verdict=$(cat "$T/run/bootgood" 2>/dev/null)
	marks=$(grep -c '^rauc status mark-good' "$T/log")
	sleeps=$(grep '^sleep [0-9]*$' "$T/log" | grep -v '^sleep 5$' | sed 's/^sleep //' | tr '\n' ' ' | sed 's/ $//')
	reboots=$(grep -c '^REBOOT' "$T/log")
	gptp=$(grep -c '^avb-gptp.sh start' "$T/log")
	said=$(cat "$T/s95.out" "$T/wd.out" | tr '\n' ' ')
	. "$T/uboot.env"
	echo "    boot of $slot: S95avb $s95, gPTP started $gptp, verdict '${verdict}', mark-good $marks, deadline sleep '$sleeps'," \
		"reboot $reboots; A_LEFT=$BOOT_A_LEFT B_LEFT=$BOOT_B_LEFT"
}
fresh() { # <A left> <B left>
	printf 'BOOT_ORDER="A B"\nBOOT_A_LEFT=%s\nBOOT_B_LEFT=%s\n' "$1" "$2" > "$T/uboot.env"
}
failed_boot() { # <what failed>: this boot of A failed closed and was rebooted
	[ "$slot" = A ] && [ "$s95" = 1 ] && [ "$gptp" = 0 ] && [ "$verdict" = unhealthy ] && [ "$marks" = 0 ] &&
		[ "$sleeps" = "$DEADLINE_S" ] && [ "$reboots" = 1 ] && echo "$said" | grep -q "$1" &&
		echo "$said" | grep -q "slot A not healthy $DEADLINE_S s into the boot (unhealthy): rebooting, slot B has"
}

echo "  info  deadline $DEADLINE_S s (S99bootgood waits $WAIT_S s), from S04watchdog's start on an A/B boot"
fresh 3 3
seen=
n=0
for want in A A A B; do
	n=$((n + 1))
	boot 1 0
	seen="$seen$slot"
	if [ "$want" = A ]; then
		if failed_boot "NAPI threads not placed: no AVB stack" && [ "$BOOT_A_LEFT" = $((3 - n)) ]; then
			ok "boot $n, slot A, napi fails: S95avb exit 1 before gPTP, not marked good, rebooted at $DEADLINE_S s, A has $BOOT_A_LEFT left"
		else
			bad "boot $n of slot A, napi failing: slot $slot, S95avb $s95, gPTP $gptp, verdict '$verdict', mark-good $marks," \
				"deadline '$sleeps', reboot $reboots, A_LEFT $BOOT_A_LEFT; said: $said"
		fi
	elif [ "$slot" = B ] && [ "$s95" = 0 ] && [ "$gptp" = 1 ] && [ "$verdict" = good ] && [ "$marks" = 1 ] && [ "$reboots" = 0 ] &&
		[ "$BOOT_A_LEFT" = 0 ] && [ "$BOOT_B_LEFT" = 3 ]; then
		ok "boot 4: A used up, the chooser takes B, healthy: marked good (B back to 3), no reboot"
	else
		bad "boot 4, want B healthy: slot $slot, S95avb $s95, verdict '$verdict', mark-good $marks, reboot $reboots," \
			"A_LEFT $BOOT_A_LEFT B_LEFT $BOOT_B_LEFT; said: $said"
	fi
done
[ "$seen" = AAAB ] || bad "slots booted: $seen, want AAAB"

fresh 3 0
boot 1 0
if [ "$slot" = A ] && [ "$s95" = 1 ] && [ "$verdict" = unhealthy ] && [ "$marks" = 0 ] && [ "$reboots" = 0 ] &&
	echo "$said" | grep -q "slot A not healthy $DEADLINE_S s into the boot (unhealthy), and slot B has no attempts left: staying up"; then
	ok "slot A failing, slot B's attempts used up: not marked good, stays up (no reboot), said"
else
	bad "slot A failing with B exhausted: slot $slot, S95avb $s95, verdict '$verdict', mark-good $marks, reboot $reboots; said: $said"
fi

fresh 3 3
boot 0 1
if failed_boot "usb0's control relay not placed (avb-irq.sh pin): no AVB stack"; then
	ok "slot A whose pin fails (the control relay not placed): S95avb exit 1 before gPTP, not marked good, rebooted"
else
	bad "slot A, pin failing: slot $slot, S95avb $s95, gPTP $gptp, verdict '$verdict', mark-good $marks, reboot $reboots; said: $said"
fi

fresh 2 3
boot 0 0
if [ "$slot" = A ] && [ "$s95" = 0 ] && [ "$gptp" = 1 ] && [ "$verdict" = good ] && [ "$marks" = 1 ] && [ "$reboots" = 0 ] &&
	[ "$BOOT_A_LEFT" = 3 ]; then
	ok "a healthy boot of slot A: the stack started, marked good (A back to 3), not rebooted"
else
	bad "a healthy boot of A: S95avb $s95, gPTP $gptp, verdict '$verdict', mark-good $marks, reboot $reboots, A_LEFT $BOOT_A_LEFT; said: $said"
fi

fresh 3 3
boot 1 0 noab
if [ "$s95" = 1 ] && [ -z "$sleeps" ] && [ "$reboots" = 0 ]; then
	ok "napi failing on a card without rauc.slot= (not A/B): no deadline, no reboot"
else
	bad "a boot without rauc.slot=: S95avb $s95, deadline '$sleeps', reboot $reboots; said: $said"
fi

[ "$FAILS" -eq 0 ] && exit 0 || exit 1
