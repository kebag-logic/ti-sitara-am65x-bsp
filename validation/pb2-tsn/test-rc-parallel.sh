#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Run the real rcS, S05, S07, S95, gadget and ifup gate on a private tree.
set -eu
. "$(dirname "$0")/avb-early-fixture.sh"
common="$overlay/../../common/rootfs-overlay"
export FIXTURE="$t"
ln -s /proc/uptime "$t/proc/uptime"
relocate() {
	sed -E -e '1s@^#!/bin/sh$@#!/usr/bin/env sh@' \
		-e "s@/(etc/|data/|usr/sbin/|run/|sys/|proc/)@$t/\\1@g" "$1" > "$2"
	chmod +x "$2"
}
relocate "$overlay/etc/init.d/rcS" "$t/rcS"
# the real board step: no device tree here, so a PocketBeagle 2 (nothing mounted)
relocate "$overlay/usr/sbin/board-detect.sh" "$t/usr/sbin/board-detect.sh"
relocate "$overlay/etc/init.d/S10udevd" "$t/etc/init.d/S10udevd"
mkdir -p "$t/data"
touch "$t/data/.growrootfs.done"
relocate "$common/etc/init.d/S99usb_gadgets" "$t/etc/init.d/S99usb_gadgets"
mkdir -p "$t/etc/avb"
echo "AVB_INTERFACE=eth0
AVB_GADGET_ENV=$t/etc/avb/gadget" > "$t/etc/avb/avb.env"
touch "$t/etc/avb/gadget"
cat > "$t/bin/taskset" <<'STUB'
#!/bin/sh
[ "$1" = -c ] || exit 1
export TEMP_CPU="$2"
shift 2
exec "$@"
STUB
for cmd in usr/sbin/bridge-provision.sh usr/sbin/tdm8-uac2.sh \
	etc/init.d/S00hostname etc/init.d/S01cpu-lock etc/init.d/S01seedrng etc/init.d/S01syslogd \
	etc/init.d/S02klogd etc/init.d/S02sysctl etc/init.d/S04watchdog \
	etc/init.d/S05growrootfs bin/start-stop-daemon bin/udevadm etc/init.d/S11modules \
	etc/init.d/S30dbus-daemon etc/init.d/S35nftables etc/init.d/S40network \
	etc/init.d/S49ntp etc/init.d/S50crond etc/init.d/S50sshd etc/init.d/S99bootgood \
	etc/init.d/S99zz-control-relay; do
	cat > "$t/$cmd" <<'STUB'
#!/bin/sh
call="${0##*/} $*"
echo "$call" >> "$TRACE"
[ "$call" != "${FAIL_CALL:-}" ] || exit 1
case "$call" in
'bridge-provision.sh keys') [ "$TEMP_CPU" = 3 ] || exit 1; touch "$FIXTURE/keys" ;;
'tdm8-uac2.sh gadget-up') [ "$TEMP_CPU" = 2 ] || exit 1; touch "$FIXTURE/usb" ;;
'S40network start') METHOD=static sh "$FIXTURE/hook" && ADDRFAM=inet METHOD=static sh "$FIXTURE/method" prepare && echo eth0=eth0 > "$FIXTURE/run/ifstate" ;;
esac
STUB
	chmod +x "$t/$cmd"
done
chmod +x "$t/bin/taskset"
cat >> "$t/usr/sbin/avb-cgroup.sh" <<'STUB'
if [ "$1" = exec-required ]; then
	case "$2" in sessions|system) ;; *) exit 1 ;; esac
	shift 2
	exec "$@"
fi
STUB
# Hold the port worker until *both* independent jobs have actually run.
# A serial schedule times out. The fixture has no carrier file.
sed -i '/^case "\$call" in/a\
"avb-shaper.sh queues") [ "$TEMP_CPU" = 1 ] || [ "$METHOD" = static ] || exit 1; i=0; while [ ! -e "$FIXTURE/usb" ] || [ ! -e "$FIXTURE/keys" ]; do i=$((i+1)); [ "$i" -lt 200 ] || exit 1; sleep 0.01; done ;;' \
	"$t/usr/sbin/avb-shaper.sh"
before() {
	a=$(grep -nFx "$1" "$TRACE" | head -1)
	b=$(grep -nFx "$2" "$TRACE" | head -1)
	[ -n "$a" ] && [ -n "$b" ] && [ "${a%%:*}" -lt "${b%%:*}" ] ||
		{ cat "$TRACE" >&2; echo "expected $1 before $2" >&2; exit 1; }
}
boot() {
	reset_boot
	rm -f "$t/keys" "$t/usb" "$t/run/usb_gadgets.early" "$t/run/rcS.failures"
	export FAIL_CALL="${1:-}"
	"$t/rcS"
}
boot
before 'bridge-provision.sh network' 'avb-shaper.sh queues'
# the CPU at 1.4 GHz before any other step; the data path's runtime PM after the modules
before 'S01cpu-lock start' 'bridge-provision.sh identity'
before 'S01cpu-lock start' 'S00hostname start'
before 'S11modules start' 'S01cpu-lock rpm'
[ "$(grep -cFx 'S01cpu-lock start' "$TRACE")" = 1 ]
before 'S00hostname start' 'S01syslogd start'
queue='udevadm trigger --type=devices --action=add'
settle='udevadm settle --timeout=30'
before 'tdm8-uac2.sh gadget-up' "$queue"
before 'S51cgroups start' 'avb-cgroup.sh exec-required system ./S10udevd queued'
before 'udevadm trigger --type=subsystems --action=add' "$queue"
before 'avb-shaper.sh admit' "$queue"
before 'milan-bridge.sh start' "$queue"
before 'milan-bridge.sh start' "$settle"
before "$settle" 'S11modules start'
before 'avb-link.sh train' 'avb-prio.sh start'
before 'bridge-provision.sh keys' 'S50sshd start'
before 'S41ptp0prio start' 'avb-shaper.sh admit'
before 'S51cgroups start' 'avb-irq.sh pin'
before 'avb-irq.sh pin' 'avb-irq.sh napi'
before 'avb-irq.sh napi' 'avb-shaper.sh admit'
before 'avb-shaper.sh admit' 'avb-gptp.sh start'
before 'avb-gptp.sh start' 'milan-bridge.sh start'
before 'milan-bridge.sh start' 'S40network start'
before 'S40network start' 'S50sshd start'
before 'S50sshd start' 'S99bootgood start'
[ "$(grep -cFx 'tdm8-uac2.sh gadget-up' "$TRACE")" = 1 ]
[ "$(grep -cFx 'milan-bridge.sh start' "$TRACE")" = 1 ]
[ ! -e "$t/run/avb.boot" ]
# a boot whose steps all pass leaves no rcS.failures (S04watchdog saves it)
[ ! -e "$t/run/rcS.failures" ]
for call in 'S35nftables start' 'avb-link.sh train' 'avb-prio.sh start' 'avb-shaper.sh attach' \
	'S41ptp0prio start' 'S51cgroups start' 'avb-irq.sh pin' 'avb-irq.sh napi'; do
	reject boot "$call"
	no_stack
	[ "$(cat "$t/run/avb.boot")" = failed ]
	grep -Fxq 'S04watchdog start' "$TRACE"
	grep -Fxq 'S99bootgood start' "$TRACE"
	! grep -Fxq 'S99zz-control-relay start' "$TRACE" || exit 1
	grep -q '^[0-9.]* rcS: .* exited [1-9]' "$t/run/rcS.failures"
done
for call in "$queue" "$settle"; do
	reject boot "$call"
	before 'milan-bridge.sh start' 'milan-bridge.sh stop'
	[ "$(cat "$TRACE.gate")" = held ]
	[ "$(cat "$t/run/avb.boot")" = failed ]
done
rm "$t/data/.growrootfs.done"
boot
before "$settle" 'S05growrootfs start'
before 'S05growrootfs start' 'avb-shaper.sh admit'
touch "$t/data/.growrootfs.done"
reject boot 'milan-bridge.sh start'
before 'milan-bridge.sh stop' 'S40network start'
grep -Fxq 'avb-shaper.sh admitted' "$TRACE"
[ "$(cat "$TRACE.gate")" = armed ]
[ "$(cat "$t/run/avb.boot")" = failed ]
# A custom stanza goes through the real ifup gate. Even there the port
# cannot be admitted until the layout and the USB relay have been placed.
echo '    hwaddress ether 02:00:00:00:00:13' >> "$t/etc/network/interfaces"
boot
before 'S51cgroups start' 'S40network start'
before 'S40network start' 'avb-shaper.sh admit'
before 'avb-shaper.sh admit' 'milan-bridge.sh start'
reject boot 'S51cgroups start'
no_stack
! grep -Fxq 'S40network start' "$TRACE" || exit 1
# The M4F's remoteproc: udev never loads it (modprobe.d blacklist); rcS loads
# it by name with DIAG on, after coldplug and before milan-obs (S97).
blacklist="$overlay/etc/modprobe.d/milan-m4f.conf"
grep -Fxq 'blacklist ti_k3_m4_remoteproc' "$blacklist"
for cmd in bin/modprobe etc/init.d/S97milan-obs; do
	cp "$t/etc/init.d/S00hostname" "$t/$cmd"   # the tracing stub
done
m4f='modprobe ti_k3_m4_remoteproc'
boot
grep -Fxq 'S97milan-obs start' "$TRACE"
! grep -Fxq "$m4f" "$TRACE" || { echo "M4F loaded with DIAG off" >&2; exit 1; }
printf '#!/bin/sh\n[ "$1" = enabled ]\n' > "$t/bin/diag-on"
chmod +x "$t/bin/diag-on"
export AVB_DIAG_BIN="$t/bin/diag-on"
boot
[ "$(grep -cFx "$m4f" "$TRACE")" = 1 ]
before 'S11modules start' "$m4f"
before "$m4f" 'S97milan-obs start'
# the serial path (a device tree without the Ethernet Cap) does the same
rm "$dt/ti,tx-dma-strict-priority"
reset_boot
rm -f "$t/keys" "$t/usb" "$t/run/usb_gadgets.early" "$t/run/rcS.failures"
"$t/rcS" || :
[ "$(grep -cFx "$m4f" "$TRACE")" = 1 ]
before 'S11modules start' "$m4f"
before "$m4f" 'S97milan-obs start'
unset AVB_DIAG_BIN
reset_boot
"$t/rcS" || :
grep -Fxq 'S97milan-obs start' "$TRACE"
! grep -Fxq "$m4f" "$TRACE" || { echo "M4F loaded with DIAG off (serial)" >&2; exit 1; }
touch "$dt/ti,tx-dma-strict-priority"
echo 'PASS parallel workers, no-carrier USB, layout before admission, dependency refusals, management recovery and the DIAG-only M4F load'
