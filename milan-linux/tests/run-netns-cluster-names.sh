#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The cluster names milan-ctrld leaves for the USB gadget (-C FILE,
# docs/usb-names.md), across a veth pair in a private user and network
# namespace:
#   1. at boot, the model's 66 AUDIO_CLUSTER names, one line each in cluster
#      order: "AVB In 01".."AVB In 32", "AVB Out 01".."AVB Out 32", then the
#      USB loopback's "Loopback 01" and "Loopback 02"
#   2. a controller names cluster 1 (USB capture channel 2), cluster 33 (USB
#      playback channel 2) and cluster 65, "Loopback 02" (USB capture channel
#      34): once the store has saved them, the file has the three and the 63
#      others as they were
#   3. killed with SIGKILL (a power cut) after an entity rename; restarted from
#      its journal: the file is written again with the three names kept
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
	n=1; while [ $n -le 32 ]; do printf 'AVB In %02u\n' $n; n=$((n + 1)); done
	n=1; while [ $n -le 32 ]; do printf 'AVB Out %02u\n' $n; n=$((n + 1)); done
	printf 'Loopback 01\nLoopback 02\n'
}
wait_for() { # <seconds> <command...>
	t=$(($1 * 10)); shift
	i=0; while [ $i -lt $t ] && ! "$@"; do sleep 0.1; i=$((i + 1)); done; "$@"
}
defaults > "$TMP/want"
sed -e '2s/.*/Lead Vox/' -e '34s/.*/Click Track/' -e '66s/.*/Desk Return/' "$TMP/want" > "$TMP/want-renamed"
same() { cmp -s "$TMP/cluster-names" "$1"; }

start
check "1 the model's names at boot, in cluster order" "$(wait_for 5 same "$TMP/want"; echo $?)" \
	"$(wc -l < "$TMP/cluster-names" 2>/dev/null) lines; $(sed -n '1p;32p;33p;64p;65p;66p' "$TMP/cluster-names" 2>/dev/null | tr '\n' '|')"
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
names = [(aecp.D_AUDIO_CLUSTER, 1, "Lead Vox"), (aecp.D_AUDIO_CLUSTER, 33, "Click Track"),
         (aecp.D_AUDIO_CLUSTER, 65, "Desk Return")] \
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
check "2 SET_NAME on clusters 1, 33 and 65 answered and read back" "$(aecp clusters; echo $?)" "AECP"
check "2 the saved names reach the file, the 63 others unchanged" \
	"$(wait_for 10 same "$TMP/want-renamed"; echo $?)" "$(sed -n '1,2p;33,34p;65,66p' "$TMP/cluster-names" | tr '\n' '|')"

check "3 an entity rename answered" "$(aecp entity; echo $?)" "AECP"
sleep 3        # the store's debounced save
kill -9 "$C"; wait "$C" 2>/dev/null || true
cp "$TMP/want" "$TMP/cluster-names"      # a stale file: the boot must write it again
start
check "3 after a power cut, the journal's names written again at boot" \
	"$(wait_for 5 same "$TMP/want-renamed"; echo $?)" "a stale default file replaced: $(sed -n '2p;34p;66p' "$TMP/cluster-names" | tr '\n' '|')"
grep -q 'cluster names' "$TMP/c.log" && { echo "[FAIL] writer warned: $(grep 'cluster names' "$TMP/c.log")"; fail=1; }
exit $fail
