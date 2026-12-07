#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of milan-napi (milan-linux/src/napi_list.c) against the running
# kernel, in a user and network namespace of its own: a veth pair VA (two RX and
# two TX queues) with GRO on, which gives veth NAPIs with IDs, and threaded
# NAPI on. veth names no queue's NAPI, as a TX channel of am65-cpsw did not
# before the TX NAPI ID patch (ethcap-patches/*-am65-cpsw-tx-napi-id.patch).
#
# - milan-napi prints a line for every queue, "napi 0 pid 0" for one that
#   names no NAPI, so that avb-irq.sh can tell it from a resolved one (it used
#   to leave such a queue out);
# - milan-napi's NAPI_GET for the ID in each napi/<dev>-<id> thread's name gives
#   that thread's pid; an ID no NAPI has gives ENOENT;
# - avb-irq.sh napi on a veth whose queues name no NAPI (a profile laid out
#   for its four RX and four TX queues): with threaded NAPI off, it fails
#   closed before turning it on, so the device keeps it off and has no
#   napi/<dev>-* thread afterwards; with it on (GRO), it fails closed and
#   leaves it on, the same threads at the same policies (GRO on both, so
#   both have NAPIs);
# - avb-irq.sh usbnet on a veth (GRO on, threaded NAPI off) standing in for
#   usb0, with a stand-in backlog_napi/0 process, in a namespace whose
#   rps_cpus refuse writes (not the initial one) and whose poll threads would
#   refuse their CPU: exit 1, threaded NAPI still off, no napi/<dev>-* thread
#   left, each RX queue's rps_cpus as it was, said in the log (the series
#   before left threaded NAPI on and two unplaced poll threads here).
#
# usage: test-milan-napi.sh [BSP root]   (needs cc, python3, unshare -rnm, ip)
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=${1:-$HERE/../..}
SRC=$BSP/milan-linux/src
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0
# device names of this run alone: the namespace has its own network, not its
# own pids, so another run's napi/<dev>-* threads are in /proc too
N=$(($$ % 100000))
VA=va$N VB=vb$N VC=vc$N VD=vd$N VU=vu$N
ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

cc -std=gnu11 -O2 -Wall -Wextra -Werror -o "$T/milan-napi" "$SRC/napi_list.c" || exit 1
# the probe borrows milan-napi's NAPI_GET (napi_pid); without it, the rows are still judged
if cc -std=gnu11 -O2 -Wall -Wextra -Wno-unused-function -I"$SRC" -o "$T/napi-get" "$HERE/test-milan-napi-get.c" 2> "$T/cc"; then
	probe=yes
else
	probe=no
	bad "milan-napi has no NAPI_GET by ID: the probe does not build ($(grep -m1 error "$T/cc"))"
	printf '#!/bin/sh\n' > "$T/napi-get" && chmod +x "$T/napi-get"
fi
# ETHTOOL_SGRO (0x2c) through SIOCETHTOOL (0x8946): GRO on, without ethtool
cat > "$T/gro.py" << 'PY'
import ctypes, fcntl, socket, struct, sys
v = (ctypes.c_char * 8).from_buffer(bytearray(struct.pack('II', 0x2c, 1)))
fcntl.ioctl(socket.socket(socket.AF_INET, socket.SOCK_DGRAM), 0x8946,
            struct.pack('16sP', sys.argv[1].encode(), ctypes.addressof(v)))
PY
cat > "$T/inside.sh" << INSIDE
set -e
mount -t sysfs sysfs /sys
ip link add $VA numrxqueues 2 numtxqueues 2 type veth peer name $VB numrxqueues 2 numtxqueues 2
ip link set $VA up
ip link set $VB up
python3 -I "$T/gro.py" $VA
echo 1 > /sys/class/net/$VA/threaded
sleep 0.3
"$T/milan-napi" $VA > "$T/rows"
ids=
for d in /proc/[0-9]*; do
	c=\$(cat "\$d/comm" 2>/dev/null) || continue
	case "\$c" in napi/$VA-*) echo "\${d#/proc/} \${c#napi/$VA-}" >> "$T/threads"; ids="\$ids \${c#napi/$VA-}" ;; esac
done
"$T/napi-get" \$ids 4000000 > "$T/get"
INSIDE
# avb-irq.sh napi on real sysfs and procfs: VC starts with threaded NAPI off,
# VD (GRO, so it has NAPIs) with it on
cat > "$T/layout4.env" << 'ENV'
AVB_NAPI_RX_QUEUES=4
AVB_NAPI_TX_QUEUES=4
AVB_NAPI_RX_FLOW=0
AVB_NETCTL_RX_FLOW=1
AVB_MRP_RX_FLOW=2
AVB_AVDECC_RX_FLOW=3
AVB_INTERACTIVE_RX_FLOW=-
AVB_NAPI_TX_CHANNEL=3
AVB_NAPI_NETCTL_TX_CHANNEL=2
AVB_NAPI_MRP_TX_CHANNEL=1
AVB_NAPI_AVDECC_TX_CHANNEL=0
AVB_NAPI_INTERACTIVE_TX_CHANNEL=-
AVB_CONTROL_RELAY=no
ENV
printf '#!/bin/sh\necho "$*" >> "%s/syslog"\n' "$T" > "$T/logger" && chmod +x "$T/logger"
cat > "$T/irq.sh" << INSIDE
set -e
mount -t sysfs sysfs /sys
for d in $VC $VD; do
	ip link add \$d numrxqueues 4 numtxqueues 4 type veth peer name \$d-p numrxqueues 4 numtxqueues 4
	ip link set \$d up
	ip link set \$d-p up
done
# GRO on both, so both have NAPIs: VC's stay unthreaded, VD's are threaded
python3 -I "$T/gro.py" $VC
python3 -I "$T/gro.py" $VD
echo 1 > /sys/class/net/$VD/threaded
sleep 0.3
threads() { for d in /proc/[0-9]*; do c=\$(cat "\$d/comm" 2>/dev/null) || continue; case "\$c" in napi/\$1-*) echo "\${d#/proc/} \$(chrt -p "\${d#/proc/}" | tr '\n' ' ')" ;; esac; done | sort; }
for d in $VC $VD; do
	echo "\$d before threaded=\$(cat /sys/class/net/\$d/threaded)" > "$T/\$d.state"
	threads \$d >> "$T/\$d.state"
	rc=0
	AVB_ENV="$T/layout4.env" AVB_INTERFACE=\$d AVB_NAPI_LIST="$T/milan-napi" AVB_LOGGER="$T/logger" \
		sh "$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh" napi > "$T/\$d.out" 2>&1 || rc=\$?
	sleep 0.3
	echo "\$d after threaded=\$(cat /sys/class/net/\$d/threaded) rc=\$rc" >> "$T/\$d.state"
	threads \$d >> "$T/\$d.state"
done
INSIDE
: > "$T/threads"
if ! unshare -rnm sh "$T/inside.sh" > "$T/out" 2>&1; then
	echo "  FAIL  the namespace's veth: $(tr '\n' ' ' < "$T/out")"
	exit 1
fi

want="rx 0 napi 0 pid 0;rx 1 napi 0 pid 0;tx 0 napi 0 pid 0;tx 1 napi 0 pid 0;"
got=$(tr '\n' ';' < "$T/rows")
if [ "$got" = "$want" ]; then
	ok "milan-napi: a line for each of $VA's 4 queues, 'napi 0 pid 0' where the queue names no NAPI"
else
	bad "milan-napi $VA: '$got', want '$want'"
fi
[ "$probe" = yes ] || exit 1
n=$(wc -l < "$T/threads")
good=0
while read -r pid id; do
	grep -qx "napi $id rc 0 pid $pid" "$T/get" && good=$((good + 1))
done < "$T/threads"
if [ "$n" -ge 1 ] && [ "$good" = "$n" ]; then
	ok "NAPI_GET by ID: each of the $n napi/$VA-<id> threads' pid ($(tr '\n' ' ' < "$T/threads"))"
else
	bad "NAPI_GET by ID: $good of $n threads' pids; threads $(tr '\n' ' ' < "$T/threads"), replies $(tr '\n' ' ' < "$T/get")"
fi
if grep -qx "napi 4000000 rc -2 pid 0" "$T/get"; then
	ok "NAPI_GET of an ID no NAPI has: ENOENT"
else
	bad "NAPI_GET of an absent ID: $(tail -n 1 "$T/get")"
fi

if ! unshare -rnm sh "$T/irq.sh" > "$T/irq.out" 2>&1; then
	bad "avb-irq.sh napi on veths: the namespace failed: $(tr '\n' ' ' < "$T/irq.out")"
else
	# VC: off before, off after, no thread either side
	if grep -qx "$VC before threaded=0" "$T/$VC.state" && grep -qx "$VC after threaded=0 rc=1" "$T/$VC.state" &&
		[ "$(grep -c '^[0-9]' "$T/$VC.state")" = 0 ] && grep -q "FAIL CLOSED: .*threaded NAPI left off" "$T/$VC.out"; then
		ok "avb-irq.sh napi, a real veth with threaded NAPI off and no queue's NAPI ID: exit 1, threaded NAPI still off, no napi/<dev>-* thread made"
	else
		bad "avb-irq.sh napi, veth threaded off: $(tr '\n' ' ' < "$T/$VC.state") output: $(tr '\n' ' ' < "$T/$VC.out")"
	fi
	# VD: on before and after, the same threads at the same policies
	sed -n "/^$VD before/,/^$VD after/p" "$T/$VD.state" | grep '^[0-9]' > "$T/vd.before"
	sed -n "/^$VD after/,\$p" "$T/$VD.state" | grep '^[0-9]' > "$T/vd.after"
	if grep -qx "$VD before threaded=1" "$T/$VD.state" && grep -qx "$VD after threaded=1 rc=1" "$T/$VD.state" &&
		[ -s "$T/vd.before" ] && cmp -s "$T/vd.before" "$T/vd.after" && grep -q "FAIL CLOSED" "$T/$VD.out"; then
		ok "avb-irq.sh napi, a real veth with threaded NAPI on: exit 1, left on, its $(wc -l < "$T/vd.after") threads and their policies as they were"
	else
		bad "avb-irq.sh napi, veth threaded on: $(tr '\n' ' ' < "$T/$VD.state") output: $(tr '\n' ' ' < "$T/$VD.out")"
	fi
fi
# usbnet's put-back on a real kernel: a stand-in for the backlog thread (a
# process named backlog_napi/0; the host's kernel may have none); rps_cpus
# refuses (an unprivileged namespace), and taskset would refuse every poll
# thread its CPU
cat > "$T/usb.sh" << INSIDE
set -e
mount -t sysfs sysfs /sys
ip link add $VU numrxqueues 2 numtxqueues 2 type veth peer name $VU-p numrxqueues 2 numtxqueues 2
ip link set $VU up
ip link set $VU-p up
python3 -I "$T/gro.py" $VU
echo 0 > /sys/class/net/$VU/threaded
polls() { n=0; for d in /proc/[0-9]*; do case "\$(cat "\$d/comm" 2>/dev/null)" in napi/$VU-*) n=\$((n + 1)) ;; esac; done; echo \$n; }
rps() { cat /sys/class/net/$VU/queues/rx-*/rps_cpus | tr '\n' ' '; }
python3 -I -c 'import ctypes, time; ctypes.CDLL(None).prctl(15, b"backlog_napi/0", 0, 0, 0); time.sleep(60)' &
bl=\$!
echo \$bl > "$T/backlog.pid"
sleep 0.3
echo "before threaded=\$(cat /sys/class/net/$VU/threaded) polls=\$(polls) rps=\$(rps)" > "$T/usb.state"
rc=0
AVB_ENV=/dev/null AVB_USB_NET=$VU AVB_TASKSET=/bin/false AVB_CHRT=/bin/true AVB_RENICE=/bin/true \
	AVB_LOGGER="$T/logger" AVB_RUN_DIR="$T/run" AVB_S95="$T/no-S95avb" sh "$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh" usbnet \
	> "$T/usb.out" 2>&1 || rc=\$?
sleep 0.3
echo "after threaded=\$(cat /sys/class/net/$VU/threaded) polls=\$(polls) rps=\$(rps) rc=\$rc" >> "$T/usb.state"
kill \$bl
INSIDE
if ! unshare -rnm sh "$T/usb.sh" > "$T/usb.ns" 2>&1; then
	bad "avb-irq.sh usbnet on a veth: the namespace failed: $(tr '\n' ' ' < "$T/usb.ns")"
	[ -s "$T/backlog.pid" ] && kill "$(cat "$T/backlog.pid")" 2>/dev/null
else
	b=$(sed -n 's/^before threaded=0 polls=0 rps=//p' "$T/usb.state")
	if [ -n "$b" ] && grep -qx "after threaded=0 polls=0 rps=${b} rc=1" "$T/usb.state" &&
		grep -q "refuses rps_cpus" "$T/usb.out" && grep -q "relay not placed (above).*put back as they were (read back)" "$T/usb.out"; then
		ok "avb-irq.sh usbnet, a real veth refusing rps_cpus: exit 1, threaded NAPI still off, no poll thread left, rps_cpus ${b}as they were"
	else
		bad "avb-irq.sh usbnet, a real veth refusing: $(tr '\n' ' ' < "$T/usb.state") output: $(tr '\n' ' ' < "$T/usb.out")"
	fi
fi
[ "$FAILS" -eq 0 ] && exit 0 || exit 1
