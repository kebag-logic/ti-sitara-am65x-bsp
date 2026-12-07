#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Relocate the installed init scripts and replace hardware helpers for boot tests.
set -eu
overlay=$(dirname "$0")/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
mkdir -p "$t/etc/init.d" "$t/usr/sbin" "$t/run" "$t/sys/class/net/eth0" "$t/bin"
dt="$t/proc/device-tree/bus@f0000/ethernet@8000000"
mkdir -p "$dt"
touch "$dt/ti,tx-dma-strict-priority"
echo 1 > "$t/sys/class/net/eth0/avb_open_id"
echo "held 0" > "$t/sys/class/net/eth0/avb_policy"
echo 0x1002 > "$t/sys/class/net/eth0/flags"
for s in S05avb-link S07avb-early S95avb; do
	sed -E -e '1s@^#!/bin/sh$@#!/usr/bin/env sh@' -e "s@/(data/etc/|etc/|usr/sbin/|run/|sys/|proc/)@$t/\1@g" \
		"$overlay/etc/init.d/$s" > "$t/etc/init.d/$s"
done
sed -E "s@/(etc/init.d/|usr/sbin/|proc/|run/)@$t/\1@g" \
	"$overlay/etc/network/if-pre-up.d/avb-pause" > "$t/hook"
sed -E "s@/(etc/init.d/|proc/)@$t/\1@g" "$overlay/etc/network/if-method" > "$t/method"
method() { ADDRFAM=inet sh "$t/method" "$1"; }
export PATH="$t/bin:$PATH" TRACE="$t/trace" IFACE=eth0
for s in usr/sbin/avb-shaper.sh usr/sbin/avb-prio.sh usr/sbin/avb-link.sh usr/sbin/avb-gptp.sh \
	usr/sbin/avb-irq.sh usr/sbin/avb-cgroup.sh usr/sbin/milan-bridge.sh etc/init.d/S41ptp0prio \
	etc/init.d/S51cgroups bin/ip bin/logger; do
	cat > "$t/$s" <<'STUB'
#!/bin/sh
call="${0##*/} $*"
if [ "$call" = "avb-shaper.sh admit 1" ]; then call="avb-shaper.sh admit"; fi
echo "$call" >> "$TRACE"
[ "$call" != "${FAIL_CALL:-}" ] || exit 1
case "$call" in
"avb-shaper.sh admit") echo armed > "$TRACE.gate" ;;
"avb-shaper.sh admitted") [ "$(cat "$TRACE.gate")" = armed ] ;;
"ip link set eth0 down") echo held > "$TRACE.gate" ;;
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
reset_boot() { rm -f "$t/run/avb.boot"; : > "$TRACE"; echo held > "$TRACE.gate"; rm -f "$t/run/ifstate"; unset FAIL_CALL; }
no_stack() { ! grep -Eq '^(milan-bridge|avb-gptp)\.sh start$' "$TRACE" || exit 1; }
mkdir -p "$t/etc/network" "$t/run/avb"
cp "$overlay/etc/network/interfaces" "$t/etc/network/interfaces"
echo placed > "$t/run/avb/relay"
export AVB_RUN_DIR="$t/run/avb"
touch "$t/run/usb_gadgets.early"
