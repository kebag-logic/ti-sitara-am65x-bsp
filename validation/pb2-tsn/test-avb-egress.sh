#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Real gPTP packets through clsact and two observable egress bands.
set -eu
if [ "${1:-}" != inner ]; then exec unshare -rnm bash "$0" inner; fi
mount --make-rprivate /
mount -t sysfs sysfs /sys
sysctl -qw net.ipv6.conf.default.disable_ipv6=1
here=$(cd "$(dirname "$0")" && pwd)
overlay=$here/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay
p=$overlay/usr/sbin
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
echo N >"$t"/dscp_map
export AVB_ENV=/dev/null AVB_CPSW_PARAMS="$t"
ip link add eth0 type veth peer name peer
ip link set eth0 up; ip link set peer up
# Only fixture input is the unrelated ethtool RX-rule listing.
cat >"$t"/ethtool <<EOF
#!/bin/sh
case "\$1" in
-N) exit 0 ;;
-n) cat "$here"/samples/prio-q8-pass/rules.txt ;;
esac
EOF
chmod +x "$t"/ethtool
export AVB_ETHTOOL="$t/ethtool"
sh "$p/avb-prio.sh" start
tc qdisc replace dev eth0 root handle 1: prio bands 2 priomap 1 1 1 1 1 1 1 0 1 1 1 1 1 1 1 1
for band in 1 2; do tc qdisc replace dev eth0 parent 1:$band handle $((10+band)): pfifo; done
frame() { python3 - <<'PY'
import socket
with socket.socket(socket.AF_PACKET,socket.SOCK_RAW) as s:
    s.bind(('eth0',0))
    s.send(bytes.fromhex('0180c200000e')+s.getsockname()[4]+bytes.fromhex('88f7')+bytes(46))
PY
}
counts() { tc -s qdisc show dev eth0 | awk '/^qdisc pfifo/{which=$3;next} which && /Sent/{print which,$2,$4;which=""}'; }
sh "$p/avb-prio.sh" verify
frame; echo 'Original queue counters'; counts
# An additional, valid provisioned classifier after the reserved definitions.
tc filter add dev eth0 egress protocol 0x88f7 pref 49000 flower action skbedit priority 0 pass
reject() { if sh "$p/avb-prio.sh" verify; then echo "accepted conflicting classifier" >&2; exit 1; fi; }
reject
frame; echo 'Queue counters after second gPTP packet'; counts
tc -s filter show dev eth0 egress pref 49000

test "$(counts | awk '$1=="11:" {print $3}')" = 1
test "$(counts | awk '$1=="12:" {print $3}')" = 1
tc filter del dev eth0 egress pref 49000
tc filter add dev eth0 egress protocol all pref 30000 matchall action gact pass
reject
tc filter del dev eth0 egress pref 30000

# Install exactly the optional relay filters with the released bytecode.
export CONTROL_RELAY_BPF="$overlay/etc/avb/control-relay.bpf"
export CONTROL_RELAY_AVDECC_BPF="$overlay/etc/avb/control-relay-avdecc.bpf"
ip link add cr-e type dummy
marked=$(sed -n 's/^RELAY_AVDECC_BPF_PROG="\(.*\)"$/\1/p' "$p/control-relay.sh")
tc filter add dev eth0 egress pref 49150 protocol all bpf bytecode "$marked" action skbedit priority 6 action gact pass
tc filter add dev eth0 egress pref 49151 protocol all handle 0x40000000/0x40000000 fw action skbedit priority 0 queue_mapping 0 action gact pass
for pref in 49152 49153; do
	file=$CONTROL_RELAY_BPF
	[ "$pref" != 49152 ] || file=$CONTROL_RELAY_AVDECC_BPF
	tc filter add dev eth0 egress pref "$pref" protocol all bpf bytecode "$(cat "$file")" \
		action police rate 1mbit burst 8k conform-exceed continue/pipe \
		action police pkts_rate 500 pkts_burst 16 conform-exceed continue/pipe \
		action mirred egress mirror dev cr-e action gact pass
done
sh "$p/avb-prio.sh" verify
tc filter del dev eth0 egress pref 49151
tc filter add dev eth0 egress pref 49151 protocol all handle 0x40000000/0x40000000 fw action skbedit priority 7 queue_mapping 0 action gact pass
reject
echo "PASS early terminator, late override, two packet counters and relay identity"
