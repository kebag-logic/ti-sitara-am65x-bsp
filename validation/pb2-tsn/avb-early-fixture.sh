#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Relocate the installed init scripts and replace hardware helpers for boot tests.
set -eu
overlay=$(dirname "$0")/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay
t=$(mktemp -d)
# the verifiers this test's S95avb started (VERIFIER_RUNS keeps them running),
# ended by PID, then the tree
cleanup() {
	for c in /proc/[0-9]*/cmdline; do
		tr '\0' ' ' 2>/dev/null < "$c" | grep -qF "$t/usr/sbin/avb-link.sh verify-pending" || continue
		p=${c#/proc/}; kill "${p%/cmdline}" 2>/dev/null || :
	done
	rm -rf "$t"
}
trap cleanup EXIT
mkdir -p "$t/etc/init.d" "$t/usr/sbin" "$t/run" "$t/sys/class/net/eth0" "$t/bin"
dt="$t/proc/device-tree/bus@f0000/ethernet@8000000"
mkdir -p "$dt"
touch "$dt/ti,tx-dma-strict-priority"
echo 1 > "$t/sys/class/net/eth0/avb_open_id"
echo "held 0" > "$t/sys/class/net/eth0/avb_policy"
echo 0x1002 > "$t/sys/class/net/eth0/flags"
for s in S05avb-link S07avb-early S95avb; do
	# /proc/device-tree alone: a PID's /proc is the host's
	sed -E -e '1s@^#!/bin/sh$@#!/usr/bin/env sh@' -e "s@/(data/etc/|etc/|usr/sbin/|run/|sys/|proc/device-tree)@$t/\1@g" \
		"$overlay/etc/init.d/$s" > "$t/etc/init.d/$s"
done
sed -E "s@/(etc/init.d/|usr/sbin/|proc/|run/)@$t/\1@g" \
	"$overlay/etc/network/if-pre-up.d/avb-pause" > "$t/hook"
sed -E "s@/(etc/init.d/|proc/)@$t/\1@g" "$overlay/etc/network/if-method" > "$t/method"
method() { ADDRFAM=inet sh "$t/method" "$1"; }
export PATH="$t/bin:$PATH" TRACE="$t/trace" IFACE=eth0 NETFLAGS="$t/sys/class/net/eth0/flags" AVB_KMSG="$t/kmsg"
for s in usr/sbin/avb-shaper.sh usr/sbin/avb-prio.sh usr/sbin/avb-link.sh usr/sbin/avb-gptp.sh \
	usr/sbin/avb-irq.sh usr/sbin/avb-cgroup.sh usr/sbin/milan-bridge.sh etc/init.d/S41ptp0prio \
	etc/init.d/S51cgroups bin/ip bin/logger; do
	cat > "$t/$s" <<'STUB'
#!/bin/sh
call="${0##*/} $*"
if [ "$call" = "avb-shaper.sh admit 1" ]; then call="avb-shaper.sh admit"; fi
echo "$call" >> "$TRACE"
[ "$call" != "${FAIL_CALL:-}" ] || { echo "refused: $call" >&2; exit 1; }
# a check that cannot read the PHY: PENDING, kept as avb-link.sh keeps it
if [ "$call" = "${PENDING_CALL:-}" ]; then
	echo "avb-link: RESULT: PENDING" > "$AVB_RUN_DIR/link-check"
	exit 3
fi
case "$call" in
"avb-link.sh verify-pending"*)
	# whether it inherited the admission lock; VERIFIER_RUNS: it keeps running
	echo "verifier locked=${AVB_ADMIT_LOCKED:-}" >> "$TRACE"
	[ -z "${VERIFIER_RUNS:-}" ] || while :; do sleep 0.1; done ;;
"avb-shaper.sh admit") echo armed > "$TRACE.gate" ;;
"avb-shaper.sh admitted") [ "$(cat "$TRACE.gate")" = armed ] ;;
"avb-shaper.sh attach") echo 0x1003 > "$NETFLAGS" ;;
"ip link set eth0 down") echo held > "$TRACE.gate"; echo 0x1002 > "$NETFLAGS" ;;
esac
STUB
done
cat > "$t/bin/ethtool" <<'STUB'
#!/bin/sh
case "$1" in
-A) [ "${FAIL_CALL:-}" != pause ] ;;
-a) printf 'Autonegotiate: off\nRX: off\nTX: off\n' ;;
*) exit 1 ;;
esac
STUB
chmod +x "$t"/usr/sbin/* "$t"/etc/init.d/* "$t/bin/"*
s05() { "$t/etc/init.d/S05avb-link" start; }
s07() { "$t/etc/init.d/S07avb-early" start; }
s95() { "$t/etc/init.d/S95avb" start; }
reject() { if "$@"; then echo "unexpected success: $*" >&2; exit 1; fi; }
reset_boot() {
	verifier_pid=$(cut -d' ' -f1 "$t/run/avb/link-verify" 2>/dev/null || :)
	[ -z "$verifier_pid" ] || kill "$verifier_pid" 2>/dev/null || :
	rm -f "$t/run/avb.boot" "$t/run/ifstate" "$t/run/avb/link-check" "$t/run/avb/link-verify" "$t/run/avb.stopped" "$AVB_KMSG"
	: > "$TRACE"; echo held > "$TRACE.gate"
	echo 0x1002 > "$NETFLAGS"; unset FAIL_CALL PENDING_CALL VERIFIER_RUNS
}
# the verifier S95avb recorded runs: its PID, a process of avb-link.sh verify-pending
verifier() {
	read -r vp _ < "$t/run/avb/link-verify" || return 1
	tr '\0' ' ' < "/proc/$vp/cmdline" 2>/dev/null | grep -q 'avb-link.sh verify-pending'
}
# a call the background verifier makes, within 5 s
traced_soon() {
	i=0
	until grep -qx "$1" "$TRACE"; do
		i=$((i + 1)); [ "$i" -le 50 ] || return 1
		sleep 0.1
	done
}
no_stack() { ! grep -Eq '^(milan-bridge|avb-gptp)\.sh start$' "$TRACE" || exit 1; }
mkdir -p "$t/etc/network" "$t/run/avb"
cp "$overlay/etc/network/interfaces" "$t/etc/network/interfaces"
echo placed > "$t/run/avb/relay"
export AVB_RUN_DIR="$t/run/avb"
touch "$t/run/usb_gadgets.early"
