#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-gptp.sh start, on a copy whose cgroup helper is faked, with
# start-stop-daemon and flexptpd faked (the port is lo, which start looks for
# in the host's /sys):
#   - at boot, its status block not there yet, start returns as soon as
#     flexptpd has made it, well within the second it waited before;
#   - with a block left by an earlier flexptpd (a restart), it waits the
#     second, as before;
#   - a flexptpd that exits at once fails the start, with or without a block.
#
# usage: test-gptp-start.sh [path to avb-gptp.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
GPTP=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-gptp.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
cleanup() {
	p=$(cat "$T/run/flexptpd.pid" 2> /dev/null)   # never empty: BusyBox kill "" is kill 0
	[ -n "$p" ] && kill "$p" 2> /dev/null
	rm -rf "$T"
}
trap cleanup EXIT INT TERM
mkdir -p "$T/bin" "$T/run"
sed -e "s|/usr/sbin/avb-cgroup.sh|$T/bin/avb-cgroup.sh|" -e "s|/usr/sbin/flexptpd|$T/bin/flexptpd|" "$GPTP" > "$T/avb-gptp.sh"
printf '#!/bin/sh\nexit 0\n' > "$T/bin/avb-cgroup.sh"
: > "$T/flexptpd.conf"

# start-stop-daemon -S -b -m -p <pidfile> -x /bin/sh -- -c <command>: the
# command in the background, its pid written; -K -q -p <pidfile>
cat > "$T/bin/start-stop-daemon" << 'FAKE'
#!/bin/sh
act= pf=
while [ $# -gt 0 ]; do
	case "$1" in
	-S) act=start ;;
	-K) act=stop ;;
	-p) pf=$2; shift ;;
	-x) shift ;;
	--) shift; break ;;
	esac
	shift
done
case "$act" in
start) /bin/sh "$@" < /dev/null > /dev/null 2>&1 & echo $! > "$pf" ;;
stop) p=$(cat "$pf" 2> /dev/null); [ -n "$p" ] && kill "$p" ;;
esac
FAKE
# flexptpd: FAKE_PTP ok (its block after 0.2 s) or die
cat > "$T/bin/flexptpd" << 'FAKE'
#!/bin/sh
[ "$FAKE_PTP" = die ] && exit 1
sleep 0.2
: > "$FAKE_SHM"
exec sleep 30
FAKE
chmod +x "$T/bin/"*

rc=0
ok()  { echo "PASS $*"; }
bad() { echo "FAIL $*"; sed 's/^/    /' "$T/out"; rc=1; }
gptp() { # <start|stop> <flexptpd mode>
	env PATH="$T/bin:$PATH" FAKE_PTP="$2" FAKE_SHM="$T/shm" AVB_ENV=/dev/null AVB_INTERFACE=lo \
		AVB_GPTP_CONF="$T/flexptpd.conf" AVB_GPTP_LOG="$T/log" AVB_RUN_DIR="$T/run" AVB_GPTP_SHM="$T/shm" \
		sh "$T/avb-gptp.sh" "$1" > "$T/out" 2>&1
}
ms() { awk '{ printf "%d", $1 * 1000 }' /proc/uptime; }   # busybox date has no %N

rm -f "$T/shm"
t0=$(ms); gptp start ok; r=$?; t=$(($(ms) - t0))
if [ "$r" -eq 0 ] && [ -e "$T/shm" ] && [ "$t" -lt 700 ] && grep -q 'flexptpd pid' "$T/out"; then
	ok "start at boot: back $t ms after, once flexptpd made its status block"
else bad "start at boot: exit $r after $t ms"; fi
gptp stop ok

t0=$(ms); gptp start ok; r=$?; t=$(($(ms) - t0))
if [ "$r" -eq 0 ] && [ "$t" -ge 1000 ]; then
	ok "start with an earlier block (a restart): the second waited, $t ms"
else bad "start with an earlier block: exit $r after $t ms"; fi
gptp stop ok

for b in fresh old; do
	if [ "$b" = fresh ]; then rm -f "$T/shm"; else : > "$T/shm"; fi
	gptp start die; r=$?
	if [ "$r" -ne 0 ] && grep -q 'flexptpd exited at once' "$T/out"; then
		ok "flexptpd exiting at once, $b block: start fails"
	else bad "flexptpd exiting at once, $b block: exit $r"; fi
done
exit "$rc"
