#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of usb0's control relay placed late, at S99usb_gadgets, on an A/B
# card: the tree's own S95avb, S99bootgood, S99usb_gadgets (board/common) and
# avb-irq.sh pin (its paths moved under a temporary root, its defaults for
# the relay's record and for S95avb kept), in the boot's order: S95avb start
# (no usb0 yet: pin defers the relay, gPTP and the bridge start), S99bootgood
# start (its check in the background), S99usb_gadgets start (the gadget up,
# then pin, whose exit nothing reads).
#
#   - the relay refused there (no backlog_napi/0 thread): gPTP and the bridge
#     stopped (S95avb nostack, said, daemon.err), recorded "refused", the slot
#     not marked good (unhealthy);
#   - the relay placed there: recorded "placed", gPTP and the bridge left
#     running, the slot marked good, and only once the gadget was up;
#   - the gadget never up (AVB_CONTROL_RELAY=yes): recorded "deferred", not
#     marked good; with AVB_CONTROL_RELAY=no: marked good.
#
# The stand-ins: avb-irq.sh napi (out of this test: exit 0; pin, usbnet are
# the tree's), the other avb-*.sh and milan-bridge.sh record their calls and
# what runs, pidof reads it; tdm8-uac2.sh gadget-up makes usb0 (two RX
# queues, threaded NAPI, napi/usb0-0); S99bootgood's sleep waits for the
# gadget (S99usb_gadgets done) and then returns at once; rauc records whether
# the gadget was up when it marked the slot good.
#
# usage: test-relay-late.sh [BSP root]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=${1:-$(cd "$HERE/../.." && pwd)}
OVL=$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay
GADGETS=$BSP/br2-external/board/common/rootfs-overlay/etc/init.d/S99usb_gadgets
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0
ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }
SLEEP=$(command -v sleep)

for f in "$OVL/etc/init.d/S95avb" "$OVL/etc/init.d/S99bootgood" "$OVL/usr/sbin/avb-irq.sh" "$GADGETS"; do
	[ -f "$f" ] || { bad "no $f"; exit 1; }
done

mkdir -p "$T/sbin" "$T/bin" "$T/init.d" "$T/cpu"
echo 0-3 > "$T/cpu/online"
echo 0-3 > "$T/cpu/possible"
moved() { # <script>: its paths under $T
	sed -e "s|/usr/sbin/|$T/sbin/|g" -e "s|/etc/avb/avb.env|$T/env|g" -e "s|/etc/init.d/|$T/init.d/|g" \
		-e "s|/sys/devices/system/cpu/|$T/cpu/|g" -e "s|/sys/class/net/|$T/sys/class/net/|g" \
		-e "s|/proc/cmdline|$T/cmdline|g" -e "s|/run/|$T/run/|g" -e "s|/\\.bootgood-probe|$T/probe|g" \
		-e "s|/root/|$T/root/|g" "$1"
}
moved "$OVL/etc/init.d/S95avb" > "$T/init.d/S95avb"
moved "$OVL/etc/init.d/S99bootgood" > "$T/init.d/S99bootgood"
moved "$GADGETS" > "$T/init.d/S99usb_gadgets"
moved "$OVL/usr/sbin/avb-irq.sh" > "$T/avb-irq.real"

# avb-irq.sh: napi out of this test, the rest the tree's
cat > "$T/sbin/avb-irq.sh" << EOF
#!/bin/sh
echo "avb-irq.sh \$*" >> "$T/log"
[ "\$1" != napi ] || exit 0
exec sh "$T/avb-irq.real" "\$@"
EOF
for s in avb-cgroup.sh avb-shaper.sh avb-prio.sh avb-link.sh; do
	printf '#!/bin/sh\necho "%s $*" >> "%s/log"\n' "$s" "$T" > "$T/sbin/$s"
done
# <name> <daemons...>: start adds them to what runs, stop takes them out
daemons() {
	n=$1; shift
	cat > "$T/sbin/$n" << EOF
#!/bin/sh
echo "$n \$*" >> "$T/log"
case "\$1" in
start) printf '%s\n' $* >> "$T/running" ;;
stop) for d in $*; do sed -i "/^\$d\\\$/d" "$T/running"; done ;;
esac
EOF
}
daemons avb-gptp.sh flexptpd
daemons milan-bridge.sh milan-ctrld milan-mediad
# the gadget up: usb0, its RX queues unsteered, threaded NAPI, its poll thread
cat > "$T/sbin/tdm8-uac2.sh" << EOF
#!/bin/sh
echo "tdm8-uac2.sh \$*" >> "$T/log"
[ "\$1" = gadget-up ] || exit 0
for q in rx-0 rx-1; do mkdir -p "$T/sys/class/net/usb0/queues/\$q" && echo 0 > "$T/sys/class/net/usb0/queues/\$q/rps_cpus"; done
echo 1 > "$T/sys/class/net/usb0/threaded"
sh "$T/thread" 700 napi/usb0-0
EOF
# <pid> <comm> [policy] [priority]: a kernel thread on CPUs 0-3
cat > "$T/thread" << EOF
#!/bin/sh
mkdir -p "$T/proc/\$1"
echo "\$2" > "$T/proc/\$1/comm"
printf 'Name:\t%s\nCpus_allowed_list:\t0-3\n' "\$2" > "$T/proc/\$1/status"
{ printf '%s (%s) S' "\$1" "\$2"
  for f in \$(seq 4 52); do case \$f in 40) printf ' %s' "\${4:-0}" ;; 41) printf ' %s' "\${3:-0}" ;; *) printf ' 0' ;; esac; done
  echo; } > "$T/proc/\$1/stat"
EOF
cat > "$T/bin/taskset" << EOF
#!/bin/sh
sed -i "s/^Cpus_allowed_list:.*/Cpus_allowed_list:\t\$2/" "$T/proc/\$3/status"
EOF
cat > "$T/bin/chrt" << EOF
#!/bin/sh
case "\$1" in -f) pol=1 ;; -r) pol=2 ;; -o) pol=0 ;; -b) pol=3 ;; -i) pol=5 ;; *) exit 2 ;; esac
s=\$(awk -v pr="\$3" -v pol="\$pol" '{ \$40 = pr; \$41 = pol; print }' "$T/proc/\$4/stat")
echo "\$s" > "$T/proc/\$4/stat"
EOF
cat > "$T/bin/renice" << EOF
#!/bin/sh
s=\$(awk -v n="\$1" '{ \$19 = n; print }' "$T/proc/\$3/stat")
echo "\$s" > "$T/proc/\$3/stat"
EOF
printf '#!/bin/sh\necho "$*" >> "%s/syslog"\n' "$T" > "$T/bin/logger"
printf '#!/bin/sh\ngrep -qx "$1" "%s/running" 2>/dev/null\n' "$T" > "$T/bin/pidof"
# S99bootgood's poll: it waits for the gadget, as the boot runs S99usb_gadgets meanwhile
cat > "$T/bin/sleep" << EOF
#!/bin/sh
echo "sleep \$*" >> "$T/log"
i=0
while [ ! -e "$T/gadgets-done" ] && [ "\$i" -lt 200 ]; do "$SLEEP" 0.05; i=\$((i + 1)); done
EOF
cat > "$T/bin/rauc" << EOF
#!/bin/sh
if [ -e "$T/gadgets-done" ]; then echo "rauc \$* (gadget up)"; else echo "rauc \$* (gadget not up)"; fi >> "$T/log"
EOF
for s in fw_setenv ip usleep modprobe start-stop-daemon; do printf '#!/bin/sh\nexit 0\n' > "$T/bin/$s"; done
# the plain gadget, without the AVB profile: no usb0 here
mkdir -p "$T/root"
printf '#!/bin/sh\necho "setup_gadgets.sh" >> "%s/log"\n' "$T" > "$T/root/setup_gadgets.sh"
chmod +x "$T/sbin"/* "$T/bin"/* "$T/init.d"/* "$T/root/setup_gadgets.sh"
: > "$T/gadget.env"

# one boot. <AVB_CONTROL_RELAY> <backlog: yes|no> <gadget: yes|no>. Sets s95,
# relay, verdict, marks, running, said
boot() {
	rm -rf "$T/sys" "$T/proc" "$T/run" "$T/gadgets-done"
	mkdir -p "$T/sys/class/net/eth0" "$T/proc" "$T/run" "$T/root"
	echo 1 > "$T/sys/class/net/eth0/avb_open_id"
	echo "           CPU0       CPU1       CPU2       CPU3" > "$T/proc/interrupts"
	sh "$T/thread" 701 napi/eth0-0
	[ "$2" = no ] || sh "$T/thread" 702 backlog_napi/0 1 50
	sh "$T/thread" 703 backlog_napi/2 1 50
	: > "$T/log"; : > "$T/running"; : > "$T/syslog"
	echo "console=ttyS2 rauc.slot=A root=/dev/mmcblk1p2" > "$T/cmdline"
	echo $$ > "$T/run/watchdog.pid"
	{
		printf '%s\n' AVB_INTERFACE=eth0 AVB_STACK=native AVB_ALLMULTI=no AVB_PRIO=yes "AVB_CONTROL_RELAY=$1" \
			"AVB_IRQ_MATCH='^no interrupt of this test\$'" "AVB_USB_IRQ_MATCH='^no interrupt of this test\$'" \
			"AVB_USB_IRQ_PRIO_MATCH='^no interrupt of this test\$'" "AVB_MMC_IRQ_MATCH='^no interrupt of this test\$'" \
			AVB_USB_NET=usb0 AVB_USB_NET_CPU=0 BOOTGOOD_WAIT_S=20
		[ "$3" = no ] || echo "AVB_GADGET_ENV=$T/gadget.env"
	} > "$T/env"
	export AVB_SYSFS="$T/sys" AVB_PROC="$T/proc" AVB_TASKSET="$T/bin/taskset" AVB_CHRT="$T/bin/chrt" \
		AVB_RENICE="$T/bin/renice" AVB_LOGGER="$T/bin/logger"
	PATH="$T/bin:$PATH" sh "$T/init.d/S95avb" start > "$T/s95.out" 2>&1
	s95=$?
	PATH="$T/bin:$PATH" sh "$T/init.d/S99bootgood" start > "$T/bg.out" 2>&1
	PATH="$T/bin:$PATH" sh "$T/init.d/S99usb_gadgets" start > "$T/gadgets.out" 2>&1
	: > "$T/gadgets-done"
	i=0
	while [ ! -s "$T/run/bootgood" ] && [ "$i" -lt 200 ]; do "$SLEEP" 0.05; i=$((i + 1)); done
	unset AVB_SYSFS AVB_PROC AVB_TASKSET AVB_CHRT AVB_RENICE AVB_LOGGER
	relay=$(cat "$T/run/avb/relay" 2>/dev/null)
	verdict=$(cat "$T/run/bootgood" 2>/dev/null)
	why=$(cat "$T/run/bootgood.why" 2>/dev/null)
	marks=$(grep '^rauc status mark-good' "$T/log" | sed 's/^rauc status mark-good //')
	running=$(tr '\n' ' ' < "$T/running" | sed 's/ $//')
	said=$(cat "$T/s95.out" "$T/gadgets.out" "$T/syslog" | tr '\n' ' ')
	echo "    S95avb $s95, relay '$relay', running '$running', verdict '$verdict', mark-good '$marks'"
}

boot yes no yes
if [ "$s95" = 0 ] && [ "$relay" = refused ] && [ "$running" = "" ] && [ "$verdict" = unhealthy ] && [ -z "$marks" ] &&
	grep -q '^avb-gptp.sh stop' "$T/log" && grep -q '^milan-bridge.sh stop' "$T/log" &&
	echo "$said" | grep -q "S95avb: usb0's control relay not placed (avb-irq.sh usbnet): no AVB stack (the bridge and gPTP stopped)" &&
	grep -q "daemon.err usb0's control relay not placed (avb-irq.sh usbnet): no AVB stack" "$T/syslog"; then
	ok "the relay refused at S99usb_gadgets, after S95avb started the stack: gPTP and the bridge stopped, said and logged, recorded refused, not marked good"
else
	bad "late refusal: want S95avb 0, relay refused, nothing running, unhealthy, no mark-good, gPTP and the bridge stopped; said: $said"
	sed 's/^/        /' "$T/log"
fi

boot yes yes yes
if [ "$s95" = 0 ] && [ "$relay" = placed ] && [ "$running" = "flexptpd milan-ctrld milan-mediad" ] && [ "$verdict" = good ] &&
	[ "$marks" = "(gadget up)" ] && ! grep -q '^avb-gptp.sh stop\|^milan-bridge.sh stop' "$T/log"; then
	ok "the relay placed at S99usb_gadgets: recorded placed, gPTP and the bridge left running, marked good once the gadget was up"
else
	bad "late placement: want S95avb 0, relay placed, the three daemons running, good, mark-good once with the gadget up; said: $said"
	sed 's/^/        /' "$T/log"
fi

boot yes yes no
if [ "$s95" = 0 ] && [ "$relay" = deferred ] && [ "$verdict" = unhealthy ] && [ -z "$marks" ] &&
	[ "$why" = "usb0's control relay not placed (relay: deferred)" ]; then
	ok "the gadget never up, AVB_CONTROL_RELAY=yes: recorded deferred, not marked good, the criterion named: $why"
else
	bad "no gadget, AVB_CONTROL_RELAY=yes: want relay deferred, unhealthy (the relay criterion), no mark-good; why '$why'; said: $said"
fi

boot no yes no
if [ "$s95" = 0 ] && [ "$relay" = deferred ] && [ "$verdict" = good ] && [ -n "$marks" ]; then
	ok "the gadget never up, AVB_CONTROL_RELAY=no: marked good (no relay asked for)"
else
	bad "no gadget, AVB_CONTROL_RELAY=no: want relay deferred, good, marked; said: $said"
fi

if [ "$FAILS" -eq 0 ]; then echo "test-relay-late: PASS"; exit 0; fi
echo "test-relay-late: FAIL ($FAILS)"
exit 1
