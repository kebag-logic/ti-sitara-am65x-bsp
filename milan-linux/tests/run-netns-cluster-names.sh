#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The cluster names milan-ctrld leaves for the USB gadget (-C FILE,
# docs/usb-names.md), across a veth pair in a private user and network
# namespace:
#   1. at boot, the model's 80 AUDIO_CLUSTER names, one line each in cluster
#      order, 10 to a stream port: 8 of "AVB In 01".."AVB In 32" then "Loopback
#      In 01" and "Loopback In 02" for each input port, 8 of "AVB Out
#      01".."AVB Out 32" then "Loopback Out 01" and "Loopback Out 02" for each
#      output port
#   2. a controller names cluster 1 (USB capture channel 2), cluster 41 (USB
#      playback channel 2), cluster 9 (STREAM_PORT_INPUT 0's "Loopback In 02")
#      and cluster 79 (STREAM_PORT_OUTPUT 3's "Loopback Out 02"): once the store
#      has saved them, the file has the four and the 76 others as they were
#   3. killed with SIGKILL (a power cut) after an entity rename; restarted from
#      its journal: the file is written again with the four names kept
#
# usage: run-netns-cluster-names.sh <build dir>   (KEEPLOG=FILE keeps milan-ctrld's log)

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-cluster-names.sh <build dir>}")
	exec timeout --kill-after=10s 120s unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
DP=/milan-dp-cn-$$; MD=/milan-media-cn-$$
E="$HERE/../config/entity.conf"
cleanup() {
	kill $C 2>/dev/null || true
	wait 2>/dev/null || true
	[ -z "$KEEPLOG" ] || cp "$TMP/c.log" "$KEEPLOG"
	rm -f "/dev/shm$DP" "/dev/shm$MD"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

start() {
	"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DP" -m "$MD" -N "$TMP/j.bin" -C "$TMP/cluster-names" >> "$TMP/c.log" 2>&1 &
	C=$!
}
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
defaults() {
	for d in In Out; do
		n=1; while [ $n -le 32 ]; do
			printf 'AVB %s %02u\n' "$d" $n
			[ $((n % 8)) != 0 ] || printf 'Loopback %s 01\nLoopback %s 02\n' "$d" "$d"
			n=$((n + 1))
		done
	done
}
wait_for() { # <seconds> <command...>
	t=$(($1 * 10)); shift
	i=0; while [ $i -lt $t ] && ! "$@"; do sleep 0.1; i=$((i + 1)); done; "$@"
}
defaults > "$TMP/want"
sed -e '2s/.*/Lead Vox/' -e '42s/.*/Click Track/' -e '10s/.*/Desk Return/' -e '80s/.*/Loop Send/' "$TMP/want" \
	> "$TMP/want-renamed"
same() { cmp -s "$TMP/cluster-names" "$1"; }

start
check "1 the model's names at boot, in cluster order" "$(wait_for 5 same "$TMP/want"; echo $?)" \
	"$(wc -l < "$TMP/cluster-names" 2>/dev/null) lines; $(sed -n '1p;9p;10p;11p;40p;41p;49p;50p;80p' "$TMP/cluster-names" 2>/dev/null | tr '\n' '|')"
sleep 2        # MAAP, before the controller

aecp() { # set NAME | entity NAME
	python3 -I - "$HERE" "$@" <<'PY'
import struct, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import aecp, peer
mac = bytes.fromhex("020000000002")
wire = peer.Wire("veth0", mac)
wire.control_only()
ctl = aecp.Controller(wire, mac, peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:]), (peer.CONTROLLER,))
names = [(aecp.D_AUDIO_CLUSTER, 1, "Lead Vox"), (aecp.D_AUDIO_CLUSTER, 41, "Click Track"),
         (aecp.D_AUDIO_CLUSTER, 9, "Desk Return"), (aecp.D_AUDIO_CLUSTER, 79, "Loop Send")] \
    if sys.argv[2] == "clusters" else [(aecp.D_ENTITY, 0, "renamed by a controller")]
ok = True
for d, k, s in names:
    r, _ = ctl.command(aecp.SET_NAME, struct.pack(">HHHH", d, k, 0, 0) + s.encode().ljust(64, b"\0"))
    ok &= r is not None and r["status"] == aecp.SUCCESS
    r, _ = ctl.command(aecp.GET_NAME, struct.pack(">HHHH", d, k, 0, 0))
    ok &= r is not None and aecp.cstr(r["payload"][8:72]) == s
sys.exit(0 if ok else 1)
PY
}
check "2 SET_NAME on clusters 1, 41, 9 and 79 answered and read back" "$(aecp clusters; echo $?)" "AECP"
check "2 the saved names reach the file, the 76 others unchanged" \
	"$(wait_for 10 same "$TMP/want-renamed"; echo $?)" "$(sed -n '1,2p;10p;41,42p;80p' "$TMP/cluster-names" | tr '\n' '|')"

check "3 an entity rename answered" "$(aecp entity; echo $?)" "AECP"
sleep 3        # the store's debounced save
kill -9 "$C"; wait "$C" 2>/dev/null || true
cp "$TMP/want" "$TMP/cluster-names"      # a stale file: the boot must write it again
start
check "3 after a power cut, the journal's names written again at boot" \
	"$(wait_for 5 same "$TMP/want-renamed"; echo $?)" "a stale default file replaced: $(sed -n '2p;10p;42p;80p' "$TMP/cluster-names" | tr '\n' '|')"
grep -q 'cluster names' "$TMP/c.log" && { echo "[FAIL] writer warned: $(grep 'cluster names' "$TMP/c.log")"; fail=1; }
exit $fail
