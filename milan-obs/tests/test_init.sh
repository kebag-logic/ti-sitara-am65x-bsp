#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# S97milan-obs on the host, with a milan-obs that logs its calls: off without
# the /data switch (nothing called), on with it, the task page only on a kernel
# with perf events, stop undoing what start did.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d) || exit 1
trap 'kill $(cat "$T/run/cpustated.pid" 2>/dev/null) 2>/dev/null; rm -rf "$T"' EXIT
FAILS=0
ok() { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }
cat > "$T/milan-obs" <<EOF
#!/bin/sh
echo "\$*" >> "$T/calls"
case "\$1" in
start) mkdir -p "\$MILAN_OBS_RUN"; touch "\$MILAN_OBS_RUN/found" ;;
stop) rm -f "\$MILAN_OBS_RUN/found" ;;
cpustated) exec sleep 30 ;;
esac
EOF
chmod +x "$T/milan-obs"
export AVB_DIAG_BIN="$HERE/../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag"
export AVB_DIAG_FILE="$T/switch.env" MILAN_OBS_DEFAULTS="$HERE/init/milan-obs.env"
export MILAN_OBS_BIN="$T/milan-obs" MILAN_OBS_RUN="$T/run" MILAN_OBS_PERF="$T/perf"
S="sh $HERE/init/S97milan-obs"
$S start && [ ! -e "$T/calls" ] || bad "started with setting absent"
echo DIAG=yes > "$AVB_DIAG_FILE"
$S start && [ ! -e "$T/calls" ] || bad "started with malformed setting"
$S status >/dev/null
[ $? -eq 3 ] || bad "reported active while off"
"$AVB_DIAG_BIN" on || exit 1
$S start | grep -q "no perf events" || bad "a kernel without perf not named"
[ -e "$T/run/found" ] && [ ! -e "$T/run/cpustated.pid" ] || bad "observer alone on a kernel without perf"
$S stop
touch "$T/perf"
$S start || bad "observer start"
sleep 0.3
p=$(cat "$T/run/cpustated.pid")
kill -0 "$p" && grep -qx "cpustated -p 1000 -c 0" "$T/calls" || bad "task page"
"$AVB_DIAG_BIN" off || exit 1
$S stop && grep -qx stop "$T/calls" || bad "observer stop"
: > "$T/calls"
$S start && [ ! -s "$T/calls" ] || bad "started with DIAG=0"
$S stop && [ ! -s "$T/calls" ] || bad "repeated stop"
echo "observer init failures $FAILS"
[ "$FAILS" -eq 0 ]
