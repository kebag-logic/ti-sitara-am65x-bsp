#!/bin/sh
# board-linkpol-check.sh - the link policy's board check (no flow control, no EEE; the owner's 12-03 06:38), run ON
# the bridge after its first boot of an image with the policy (7j on), as the bundle's other board checks are (BusyBox sh,
# root). It reads; the only writes are milan-phyreg's to the PHY's MMD access registers 13 and 14, which phylib sets
# again before each MMD access of its own (docs/link-policy.md).
#
#   1. the boot's own check: /run/avb/link-check exists, ends "avb-link: RESULT: PASS"; no "avb-link" error in the
#      kernel log (each FAIL of the boot check is one there)
#   2. now: avb-link.sh status passes (pause settings, register 4, MMD 7.60, MMD 3.1, --show-eee, PAUSE counters)
#   3. the image carries the policy: the PHY's device tree node has eee-broken-100tx and eee-broken-1000t;
#      milan-phyreg and avb-link.sh are installed, avb-link.sh executable; S95avb runs avb-link.sh check
#
# usage: sh board-linkpol-check.sh       (the bench: ssh bridge 'sh -s' < board-linkpol-check.sh)
# Exit 0 = every check passed; 1 = one failed (each line says which).
# Desk test only: LINKPOL_RUN (the link-check file), LINKPOL_DT (the device tree root), LINKPOL_ROOT (a root for
# /usr/sbin and /etc/init.d) stand in for the board's.
set -u
fail=0
pass() { echo "PASS $*"; }
bad() { echo "FAIL $*"; fail=1; }
LC=${LINKPOL_RUN:-/run/avb/link-check}
DT=${LINKPOL_DT:-/proc/device-tree}
R=${LINKPOL_ROOT:-}

# 1. the boot's check
if [ -r "$LC" ]; then
	res=$(sed -n 's/^avb-link: RESULT: //p' "$LC" | tail -n 1)
	case "$res" in
	PASS) pass "1. the boot's avb-link.sh check: PASS at $(head -n 1 "$LC")" ;;
	*) bad "1. the boot's avb-link.sh check: ${res:-no verdict} at $(head -n 1 "$LC")"
	   grep ': FAIL$' "$LC" | sed 's/^/INFO 1. /' ;;
	esac
else
	bad "1. no $LC: avb-link.sh check did not run at boot (S95avb)"
fi
k=$(dmesg 2>/dev/null | grep -c 'avb-link:')
if [ "$k" -eq 0 ]; then
	pass "1. no avb-link line in the kernel log"
else
	bad "1. $k avb-link line(s) in the kernel log"
	dmesg | grep 'avb-link:' | head -n 10 | sed 's/^/INFO 1. /'
fi

# 2. now
out=$("$R/usr/sbin/avb-link.sh" status 2>&1); rc=$?
echo "$out" | sed 's/^/INFO 2. /'
if [ "$rc" -eq 0 ]; then
	pass "2. avb-link.sh status now: PASS"
else
	bad "2. avb-link.sh status now: exit $rc ($(echo "$out" | grep -c ': FAIL$') item(s) FAIL)"
fi

# 3. the image
# /proc/device-tree is a symlink to /sys/firmware/devicetree/base. A trailing
# slash follows the root on both BusyBox and GNU find, without following
# arbitrary links below it. DT booleans are empty files: use -e, never -s.
nodes=$(find "$DT/" -name eee-broken-1000t 2>/dev/null)
n=0
for p in $nodes; do
	d=$(dirname "$p")
	if [ -e "$d/eee-broken-100tx" ] &&
	   tr '\0' '\n' < "$d/compatible" 2>/dev/null | grep -qx 'ethernet-phy-id2000.a231'; then
		n=$((n + 1))
		pass "3. ${d#"$DT"}: eee-broken-100tx and eee-broken-1000t ($(tr '\0' ' ' < "$d/compatible" 2>/dev/null))"
	fi
done
[ "$n" -ge 1 ] || bad "3. no PHY node in the device tree with eee-broken-100tx and eee-broken-1000t"
for f in /usr/sbin/milan-phyreg /usr/sbin/avb-link.sh; do
	if [ -x "$R$f" ]; then pass "3. $f installed, executable"; else bad "3. $f missing or not executable"; fi
done
if grep -q 'avb-link.sh check' "$R/etc/init.d/S95avb" 2>/dev/null; then
	pass "3. S95avb runs avb-link.sh check"
else
	bad "3. S95avb does not run avb-link.sh check"
fi

[ "$fail" = 0 ] && echo "board-linkpol-check: all passed" || echo "board-linkpol-check: FAILED"
exit "$fail"
