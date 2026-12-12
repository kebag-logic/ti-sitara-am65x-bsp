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
# The evidence of a failed boot (S04watchdog, /data/log/failed-boot):
#
#   - each deadline reboot saves <slot>-<n> first: the verdict with the
#     criterion S99bootgood named, dmesg, syslog, rcS.failures;
#   - a good boot names the entries present in its log and leaves them;
#   - only the newest 3 entries stay, a half-written one is dropped, an
#     entry stays under 2 MiB whatever the size of the logs;
#   - with too little free space on /data, or /data not mounted, nothing is
#     saved and the reboot still happens;
#   - a copy that hangs (dmesg stuck) does not hold the reboot back;
#   - a healthy boot writes nothing to /data.
#
# The stand-ins: avb-irq.sh (napi and pin exit as the case says; pin records
# the control relay placed or refused, as the tree's records it for
# S99bootgood), the other
# avb-*.sh and milan-bridge.sh record their calls; pidof finds what was
# started; rauc status mark-good resets the slot's attempts to 3 (RAUC's
# U-Boot backend, boot-attempts not set); fw_printenv reads the environment
# file; sleep records its argument and returns at once, so S04watchdog, run
# last, decides as it would 150 s into the boot. Nothing reboots. "sleep 1",
# the deadline's wait for the evidence copy, really sleeps 0.05 s and is not
# recorded. /data is a directory of the test (FAILED_BOOT_DATA, a mounts
# file says it is mounted rw); df reports the free space a file holds;
# dmesg prints a known line (or hangs while a file says so).
#
# usage: test-boot-chain.sh [BSP root]
#   BUSYBOX=/path/to/busybox test-boot-chain.sh   runs the scripts under
#   BusyBox ash, with the BusyBox applets they use first in PATH
#   BOOT_BOARD=sk test-boot-chain.sh   the SK-AM62B-P1's chooser instead:
#   pb2-boot.cmd.in through res/ab/sk-boot.sed (the init scripts are the same)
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

case "${BOOT_BOARD:-pb2}" in
pb2) ;;
sk)
	[ -f "$CMD" ] && [ -f "$BSP/res/ab/sk-boot.sed" ] || { bad "no $CMD or res/ab/sk-boot.sed"; exit 1; }
	sed -f "$BSP/res/ab/sk-boot.sed" "$CMD" > "$T/sk-boot.cmd" || { bad "sk-boot.sed"; exit 1; }
	CMD=$T/sk-boot.cmd
	echo "  info  the SK-AM62B-P1's chooser (res/ab/sk-boot.sed)" ;;
*) bad "BOOT_BOARD=$BOOT_BOARD: pb2 or sk"; exit 1 ;;
esac

for f in "$OVL/etc/init.d/S95avb" "$OVL/etc/init.d/S99bootgood" "$OVL/etc/init.d/S04watchdog" "$CMD"; do
	[ -f "$f" ] || { bad "no $f"; exit 1; }
done

# the scripts' shell and tools: BusyBox's applets, where it has them
if [ -n "${BUSYBOX:-}" ]; then
	mkdir -p "$T/bb"
	for a in sh awk sed cat cut tail head sort tr wc mkdir mv rm ls du date ps sync grep kill basename readlink touch; do
		"$BUSYBOX" --list | grep -qx "$a" && ln -s "$BUSYBOX" "$T/bb/$a"
	done
	PATH=$T/bb:$PATH
	export PATH
	echo "  info  scripts under $BUSYBOX: $(ls "$T/bb" | tr '\n' ' ')"
fi

mkdir -p "$T/sbin" "$T/bin" "$T/run" "$T/cpu" "$T/net/eth0" "$T/wd" "$T/data" "$T/varlog"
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
printf '#!/bin/sh\n[ "$1" != 1 ] || exec /bin/sleep 0.05\necho "sleep $*" >> "%s/log"\n' "$T" > "$T/bin/sleep"
# dmesg: a known line, or stuck while dmesg-hang exists; df -Pk: the free KiB in df-avail
printf '#!/bin/sh\nwhile [ -e "%s/dmesg-hang" ]; do /bin/sleep 0.05; done\necho "kernel: the test dmesg"\n' "$T" > "$T/bin/dmesg"
printf '#!/bin/sh\necho "Filesystem 1024-blocks Used Available Capacity Mounted on"\necho "/dev/mmcblk1p4 253871 1000 $(cat "%s/df-avail") 1%% $2"\n' \
	"$T" > "$T/bin/df"
printf '#!/bin/sh\necho "gadget status $*"\n' > "$T/sbin/tdm8-uac2.sh"
echo 200000 > "$T/df-avail"
echo "/dev/mmcblk1p4 $T/data ext4 rw,noatime 0 0" > "$T/mounts.rw"
cp "$T/mounts.rw" "$T/mounts"
echo "syslog: the test messages" > "$T/varlog/messages"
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
printf '%s\n' AVB_INTERFACE=eth0 AVB_STACK=native AVB_ALLMULTI=no AVB_PRIO=yes "FAILED_BOOT_DATA=$T/data" > "$T/env"
# the deadline the board has: avb.env's, or the scripts' defaults
grep -E '^(BOOTGOOD_WAIT_S|BOOT_DEADLINE_S)=' "$OVL/etc/avb/avb.env" >> "$T/env"
WAIT_S=$(. "$T/env"; echo "${BOOTGOOD_WAIT_S:-90}")
DEADLINE_S=$(. "$T/env"; echo "${BOOT_DEADLINE_S:-$((WAIT_S + 60))}")

moved() { # <script>: its paths under $T
	sed -e "s|/usr/sbin/|$T/sbin/|g" -e "s|^ENV_FILE=/etc/avb/avb.env|ENV_FILE=$T/env|" \
		-e "s|/sys/devices/system/cpu/|$T/cpu/|g" -e "s|/sys/class/net/|$T/net/|g" -e "s|/proc/cmdline|$T/cmdline|g" \
		-e "s|/run/|$T/run/|g" -e "s|/\\.bootgood-probe|$T/probe|g" -e "s|/sys/class/watchdog/|$T/wd/|g" \
		-e "s|/proc/mounts|$T/mounts|g" -e "s|/var/log/|$T/varlog/|g" "$1"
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
	rm -f "$T/run/avb.boot" "$T/run/bootgood" "$T/run/bootgood.why" "$T/run/bootdeadline.pid" "$T/run/avb/relay" \
		"$T/run/failed-boot.done"
	echo "1.00 rcS: ./S95avb exited 1 (the test)" > "$T/run/rcS.failures"
	. "$T/uboot.env"
	pb2_dtb= sk_dtb= cargs= bootslot= rootpart= bc_retry=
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
	AVB_ENV="$T/env" PATH="$T/bin:$PATH" FAILED_BOOT_SAVE_S="${SAVE_S:-400}" sh "$T/S04watchdog" start > "$T/wd.out" 2>&1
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
	entries=$(cd "$T/data/log/failed-boot" 2>/dev/null && ls -d [AB]-* 2>/dev/null | sort -t- -k2n | tr '\n' ' ' | sed 's/ $//')
	. "$T/uboot.env"
	echo "    boot of $slot: S95avb $s95, gPTP started $gptp, verdict '${verdict}', mark-good $marks, deadline sleep '$sleeps'," \
		"reboot $reboots; A_LEFT=$BOOT_A_LEFT B_LEFT=$BOOT_B_LEFT; failed-boot entries '$entries'"
}
fresh() { # <A left> <B left>
	printf 'BOOT_ORDER="A B"\nBOOT_A_LEFT=%s\nBOOT_B_LEFT=%s\n' "$1" "$2" > "$T/uboot.env"
}
failed_boot() { # <what failed>: this boot of A failed closed and was rebooted
	[ "$slot" = A ] && [ "$s95" = 1 ] && [ "$gptp" = 0 ] && [ "$verdict" = unhealthy ] && [ "$marks" = 0 ] &&
		[ "$sleeps" = "$DEADLINE_S" ] && [ "$reboots" = 1 ] && echo "$said" | grep -q "$1" &&
		echo "$said" | grep -q "slot A not healthy $DEADLINE_S s into the boot (unhealthy: .*): rebooting, slot B has"
}
FB=$T/data/log/failed-boot
saved() { # <entry> <criterion>: the entry holds this boot's evidence, complete
	[ -f "$FB/$1/verdict" ] && grep -q "^verdict: unhealthy: .*$2" "$FB/$1/verdict" &&
		grep -qx "kernel: the test dmesg" "$FB/$1/dmesg" && grep -q "the test messages" "$FB/$1/messages" &&
		grep -q "S95avb exited 1" "$FB/$1/rcS.failures" && grep -q "gadget status status" "$FB/$1/gadget" &&
		[ -s "$FB/$1/ps" ] && echo "$said" | grep -q "failed-boot evidence saved in $FB/$1 "
}

echo "  info  deadline $DEADLINE_S s (S99bootgood waits $WAIT_S s), from S04watchdog's start on an A/B boot"
fresh 3 3
seen=
n=0
want_entries=
for want in A A A B; do
	n=$((n + 1))
	boot 1 0
	seen="$seen$slot"
	if [ "$want" = A ]; then
		if failed_boot "NAPI threads not placed: no AVB stack" && [ "$BOOT_A_LEFT" = $((3 - n)) ]; then
			ok "boot $n, slot A, napi fails: S95avb exit 1 before gPTP, not marked good, rebooted at $DEADLINE_S s, A has $BOOT_A_LEFT left"
			want_entries="$want_entries${want_entries:+ }A-$n"
			if saved "A-$n" "AVB stack not started" && [ "$entries" = "$want_entries" ]; then
				ok "boot $n: before the reboot, the evidence saved in A-$n (verdict '$(sed -n 's/^verdict: //p' "$FB/A-$n/verdict")', dmesg, syslog, rcS.failures)"
			else
				bad "boot $n: no complete evidence in A-$n: entries '$entries'; said: $said"
			fi
		else
			bad "boot $n of slot A, napi failing: slot $slot, S95avb $s95, gPTP $gptp, verdict '$verdict', mark-good $marks," \
				"deadline '$sleeps', reboot $reboots, A_LEFT $BOOT_A_LEFT; said: $said"
		fi
	elif [ "$slot" = B ] && [ "$s95" = 0 ] && [ "$gptp" = 1 ] && [ "$verdict" = good ] && [ "$marks" = 1 ] && [ "$reboots" = 0 ] &&
		[ "$BOOT_A_LEFT" = 0 ] && [ "$BOOT_B_LEFT" = 3 ]; then
		ok "boot 4: A used up, the chooser takes B, healthy: marked good (B back to 3), no reboot"
		if grep -q "failed-boot evidence present: $FB/A-1 $FB/A-2 $FB/A-3\$" "$T/bg.out" && [ "$entries" = "A-1 A-2 A-3" ]; then
			ok "boot 4: the good boot logs 'failed-boot evidence present: A-1 A-2 A-3' (full paths) and leaves them"
		else
			bad "boot 4: want the good boot to log the 3 entries and keep them: entries '$entries'; bootgood said: $(cat "$T/bg.out")"
		fi
	else
		bad "boot 4, want B healthy: slot $slot, S95avb $s95, verdict '$verdict', mark-good $marks, reboot $reboots," \
			"A_LEFT $BOOT_A_LEFT B_LEFT $BOOT_B_LEFT; said: $said"
	fi
done
[ "$seen" = AAAB ] || bad "slots booted: $seen, want AAAB"

fresh 3 0
boot 1 0
if [ "$slot" = A ] && [ "$s95" = 1 ] && [ "$verdict" = unhealthy ] && [ "$marks" = 0 ] && [ "$reboots" = 0 ] &&
	echo "$said" | grep -q "slot A not healthy $DEADLINE_S s into the boot (unhealthy: .*), and slot B has no attempts left: staying up"; then
	ok "slot A failing, slot B's attempts used up: not marked good, stays up (no reboot), said"
else
	bad "slot A failing with B exhausted: slot $slot, S95avb $s95, verdict '$verdict', mark-good $marks, reboot $reboots; said: $said"
fi

# the next failed boot rotates: A-1 goes, A-4 comes; a half-written entry
# (a copy the reboot cut short) goes too; 3 MiB of syslog and 1 MiB of
# dmesg still make an entry under 2 MiB, which keeps the logs' last lines
mkdir -p "$FB/.new-99"
: > "$FB/.new-99/dmesg"
awk 'BEGIN { for (i = 1; i <= 40000; i++) printf "syslog line %06d of the test messages, padded to about eighty bytes........\n", i }' \
	> "$T/varlog/messages"
cp "$T/bin/dmesg" "$T/dmesg.small"
printf '#!/bin/sh\nawk '"'"'BEGIN { for (i = 1; i <= 15000; i++) printf "kernel: line %%06d, padded to about seventy bytes.............\\n", i }'"'"'\necho "kernel: the test dmesg"\n' \
	> "$T/bin/dmesg"
fresh 3 3
boot 0 1
if failed_boot "usb0's control relay not placed (avb-irq.sh pin): no AVB stack"; then
	ok "slot A whose pin fails (the control relay not placed): S95avb exit 1 before gPTP, not marked good, rebooted"
else
	bad "slot A, pin failing: slot $slot, S95avb $s95, gPTP $gptp, verdict '$verdict', mark-good $marks, reboot $reboots; said: $said"
fi
kb=$(du -sk "$FB/A-4" 2>/dev/null | cut -f 1)
if saved A-4 "AVB stack not started" && [ "$entries" = "A-2 A-3 A-4" ] && [ ! -e "$FB/.new-99" ] && [ "${kb:-9999}" -le 2048 ] &&
	tail -n 1 "$FB/A-4/messages" | grep -q "syslog line 040000" && ! grep -q "syslog line 000001 " "$FB/A-4/messages"; then
	ok "rotation: A-4 saved, A-1 removed, A-2..A-4 kept (3); the half-written .new-99 dropped; 4 MiB of logs make $kb KiB, the last lines kept"
else
	bad "rotation and size: entries '$entries', .new-99 $(ls -d "$FB/.new-99" 2>/dev/null), A-4 ${kb:-?} KiB; said: $said"
fi
cp "$T/dmesg.small" "$T/bin/dmesg"
echo "syslog: the test messages" > "$T/varlog/messages"
fresh 3 3
boot 0 1
if saved A-5 "AVB stack not started (avb.boot: failed)" && [ "$entries" = "A-3 A-4 A-5" ] && [ "$reboots" = 1 ]; then
	ok "rotation again: A-5 saved, A-3..A-5 kept"
else
	bad "second rotation: entries '$entries', reboot $reboots; verdict file: $(cat "$FB/A-5/verdict" 2>/dev/null); said: $said"
fi

# not enough free space on /data, or /data not mounted: nothing saved, the
# reboot all the same
echo 1000 > "$T/df-avail"
fresh 3 3
boot 1 0
if failed_boot "NAPI threads not placed" && [ "$entries" = "A-3 A-4 A-5" ] && [ -z "$(ls -A "$FB" | grep -v '^A-[345]$')" ] &&
	echo "$said" | grep -q "failed-boot evidence not saved: 1000 KiB free on $T/data, below 32768"; then
	ok "1000 KiB free on /data (below 32 MiB): nothing written, said so, rebooted"
else
	bad "low free space: entries '$entries', $(ls -A "$FB" | tr '\n' ' '), reboot $reboots; said: $said"
fi
echo 200000 > "$T/df-avail"
: > "$T/mounts"
fresh 3 3
boot 1 0
if failed_boot "NAPI threads not placed" && [ "$entries" = "A-3 A-4 A-5" ] &&
	echo "$said" | grep -q "failed-boot evidence not saved: $T/data is not mounted read-write"; then
	ok "/data not mounted: nothing written, said so, rebooted"
else
	bad "/data not mounted: entries '$entries', reboot $reboots; said: $said"
fi
cp "$T/mounts.rw" "$T/mounts"

# the copy hangs (dmesg stuck): the reboot comes after FAILED_BOOT_SAVE_S
# all the same, with the entry still under its hidden name (the rotation,
# done before the copy, has already made room: A-3 is gone)
: > "$T/dmesg-hang"
fresh 3 3
SAVE_S=4 boot 1 0
if failed_boot "NAPI threads not placed" && [ "$entries" = "A-4 A-5" ] && [ -d "$FB/.new-6" ] && [ ! -e "$FB/A-6" ] &&
	echo "$said" | grep -q "failed-boot evidence: copy not done after 4 s, rebooting without it"; then
	ok "a copy that hangs: rebooted after FAILED_BOOT_SAVE_S (4 polls), the entry not published"
else
	bad "a hanging copy: entries '$entries', reboot $reboots; said: $said"
fi
# release it (on the board the reboot ends it) and let it finish
rm -f "$T/dmesg-hang"
i=0
while [ ! -e "$T/run/failed-boot.done" ] && [ "$i" -lt 200 ]; do /bin/sleep 0.05; i=$((i + 1)); done

before=$(cd "$T/data" && ls -lR --time-style=full-iso 2>/dev/null || ls -lR)
fresh 2 3
boot 0 0
if [ "$slot" = A ] && [ "$s95" = 0 ] && [ "$gptp" = 1 ] && [ "$verdict" = good ] && [ "$marks" = 1 ] && [ "$reboots" = 0 ] &&
	[ "$BOOT_A_LEFT" = 3 ]; then
	ok "a healthy boot of slot A: the stack started, marked good (A back to 3), not rebooted"
else
	bad "a healthy boot of A: S95avb $s95, gPTP $gptp, verdict '$verdict', mark-good $marks, reboot $reboots, A_LEFT $BOOT_A_LEFT; said: $said"
fi
after=$(cd "$T/data" && ls -lR --time-style=full-iso 2>/dev/null || ls -lR)
if [ "$before" = "$after" ] && [ ! -e "$T/run/bootgood.why" ] && ! grep -q failed-boot "$T/wd.out" &&
	[ "$sleeps" = "$DEADLINE_S" ] && grep -q "failed-boot evidence present: $FB/A-4 $FB/A-5 $FB/A-6\$" "$T/bg.out"; then
	ok "the healthy boot: /data untouched, no deadline work, logs the 3 entries present (A-6: the copy released above)"
else
	bad "the healthy boot and the evidence: /data changed: $([ "$before" = "$after" ] && echo no || echo yes), wd said: $(cat "$T/wd.out"); bootgood said: $(cat "$T/bg.out")"
fi

fresh 3 3
boot 1 0 noab
if [ "$s95" = 1 ] && [ -z "$sleeps" ] && [ "$reboots" = 0 ]; then
	ok "napi failing on a card without rauc.slot= (not A/B): no deadline, no reboot"
else
	bad "a boot without rauc.slot=: S95avb $s95, deadline '$sleeps', reboot $reboots; said: $said"
fi

[ "$FAILS" -eq 0 ] && exit 0 || exit 1
