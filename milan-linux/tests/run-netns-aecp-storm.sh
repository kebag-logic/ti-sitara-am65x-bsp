#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# AECP under a controller's enumeration storm: milan-ctrld on veth0, tests/aecp-storm.py on veth1 as
# three la_avdecc-like controllers (10 commands in flight each, one sent per ms, 250 ms AEM timeout,
# one retry), two full enumerations each. Every command must be answered on its first try: no retry,
# none missing (IEEE 1722.1-2021 9.2.1). The plant: the same storm against milan-ctrld -R 16,5, the
# FPGA's AECP ingress bucket, must lose commands, or this test would not see the fault it guards.
#
# usage: run-netns-aecp-storm.sh <milan-ctrld> <entity.conf>
set -u
CTRLD=$1
CONF=$2
HERE=$(cd "$(dirname "$0")" && pwd)
exec unshare -rn sh -s "$CTRLD" "$CONF" "$HERE" <<'INNER'
CTRLD=$1; CONF=$2; HERE=$3
ip link add veth0 type veth peer name veth1 && ip link set veth0 up && ip link set veth1 up || exit 2
LOG=$(mktemp)
storm() { # <ctrld args> -> the storm's summary JSON; exit status: 0 every command answered first time
	"$CTRLD" -i veth0 -e "$CONF" -g none -N none -n -d /aecp-storm-dp -m /aecp-storm-m $1 > "$LOG" 2>&1 &
	pid=$!
	sleep 2
	eid=$(sed -n 's/.*entity \([0-9a-f]\{16\}\) on veth0.*/\1/p' "$LOG" | head -1)
	mac=$(sed -n 's/.*(mac \([0-9a-f]\{12\}\),.*/\1/p' "$LOG" | head -1)
	timeout 60 python3 -I "$HERE/aecp-storm.py" veth1 "$eid" "$mac" --window 10 --rounds 2 --controllers 3
	rc=$?
	kill "$pid"; wait "$pid" 2>/dev/null
	return $rc
}
fail=0
echo "aecp-storm: milan-ctrld's own AECP ingress (the default)"
if storm ""; then echo "[PASS] 3 controllers x 2 enumerations, 10 in flight: every command answered on its first try"
else echo "[FAIL] commands retried or missing under the storm"; fail=1; fi
echo "aecp-storm: the plant, -R 16,5 (the FPGA's bucket)"
if storm "-R 16,5"; then echo "[FAIL] the plant lost nothing: the test does not see the fault"; fail=1
else echo "[PASS] the plant loses commands, as the FPGA's bucket does"; fi
rm -f "$LOG"
[ $fail -eq 0 ] && echo "aecp-storm: PASS" || echo "aecp-storm: FAIL"
exit $fail
INNER
