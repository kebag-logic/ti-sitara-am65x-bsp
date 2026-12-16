#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The identify key milan-bridge.sh start gives milan-ctrld (-B, -b) on both
# boards, with clean and retained persistent data. The SK-AM62B-P1 (device tree
# compatible ti,am625-sk) always gets -B none -b pb2-identify; the PocketBeagle 2
# keeps AVB_IDENTIFY_BUTTON and its overrides. start-stop-daemon and chrt are
# stubs that record each daemon's command line; private user and mount
# namespaces give the script a /run of its own.
#
# usage: test-bridge-identify.sh [LAUNCHER [REFERENCE-LAUNCHER]]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$HERE/../..
LAUNCHER=${1:-$REPO/milan-linux/scripts/milan-bridge.sh}
REF=${2:-}

if [ "${1:-}" != --inside ]; then
	exec unshare -rm sh "$0" --inside "$LAUNCHER" "$REF"
fi
shift
LAUNCHER=$1
REF=${2:-}
mount -t tmpfs none /run
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

mkdir "$TMP/bin"
cat > "$TMP/bin/start-stop-daemon" <<'EOF'
#!/bin/sh
# -S ... -p PIDFILE -x EXE -- ARGS: the command line to $STUB_LOG, a stand-in's
# PID to PIDFILE; -K ... -p PIDFILE: the stand-in ends
mode=$1; pidfile=; exe=
while [ $# -gt 0 ]; do
	case "$1" in
	-p) pidfile=$2; shift 2 ;;
	-x) exe=$2; shift 2 ;;
	--) shift; break ;;
	*) shift ;;
	esac
done
if [ "$mode" = -K ]; then
	kill "$(cat "$pidfile")"
	exit 0
fi
{ printf '%s' "${exe##*/}"; for a in "$@"; do printf ' [%s]' "$a"; done; echo; } >> "$STUB_LOG"
sleep 30 &
echo $! > "$pidfile"
EOF
printf '#!/bin/sh\n' > "$TMP/bin/chrt"
chmod +x "$TMP/bin/start-stop-daemon" "$TMP/bin/chrt"

release=$(cat "$REPO/VERSION")
serial=$(sed -n 's/^entity_model_id=0x//p' "$REPO/milan-linux/config/entity.conf")-0a1b2c3d4e5f
printf '%s\n' "$release" > "$TMP/bsp-version"

# the PocketBeagle 2's identify-button default, from the board's own avb.env
pb2_avb_env=$REPO/br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env
pb2_button=$(sed -n 's/^AVB_IDENTIFY_BUTTON=//p' "$pb2_avb_env" 2>/dev/null) || pb2_button=
fail=0
if [ -z "$pb2_button" ]; then
	echo "FAIL pb2 profile: no AVB_IDENTIFY_BUTTON value in $pb2_avb_env"
	fail=1
fi

check() { # <profile> <data> <expected substring> <milan-ctrld's command line>
	case "$4" in
	*"$3"*) echo "PASS $1 $2: $3" ;;
	*) echo "FAIL $1 $2: no '$3' in: $4"; fail=1 ;;
	esac
}

run_case() { # <launcher> <profile> <data> [all]
	case "$2" in
	pb2) printf 'ti,am62-pocketbeagle2\0ti,am625\0' > "$TMP/compat" ;;
	sk) printf 'ti,am625-sk\0ti,am625\0' > "$TMP/compat" ;;
	*) echo "bad profile: $2" >&2; return 1 ;;
	esac
	{
		printf 'AVB_ENTITY_CONF=%s\n' "$REPO/milan-linux/config/entity.conf"
		printf 'AVB_JOURNAL=%s\n' "$TMP/journal.bin"
		printf 'AVB_VERSION_FILE=%s\n' "$TMP/bsp-version"
		printf 'TDM8_SERIAL=%s\n' "$serial"
		if [ "$2" = pb2 ]; then
			printf 'AVB_IDENTIFY_BUTTON=%s\n' "$pb2_button"
		fi
		printf '[ ! -r "%s/local.env" ] || . "%s/local.env"\n' "$TMP" "$TMP"
	} > "$TMP/avb.env"
	rm -f "$TMP/local.env"
	case "$3" in
	clean) ;;
	retained-pwrbutton) printf 'AVB_IDENTIFY_BUTTON=tps65219-pwrbutton\n' > "$TMP/local.env" ;;
	retained-none) printf 'AVB_IDENTIFY_BUTTON=none\n' > "$TMP/local.env" ;;
	retained-pb2) printf 'AVB_IDENTIFY_BUTTON=pb2-identify\n' > "$TMP/local.env" ;;
	esac
	: > "$TMP/log"
	PATH=$TMP/bin:$PATH AVB_ENV=$TMP/avb.env AVB_DT_COMPAT=$TMP/compat \
		STUB_LOG=$TMP/log "$1" start > /dev/null 2>&1 < /dev/null ||
		echo "FAIL $2 $3: '$1' start failed" >&2
	PATH=$TMP/bin:$PATH AVB_ENV=$TMP/avb.env AVB_DT_COMPAT=$TMP/compat \
		STUB_LOG=$TMP/log "$1" stop > /dev/null 2>&1 < /dev/null ||
		echo "FAIL $2 $3: '$1' stop failed" >&2
	if [ "${4:-}" = all ]; then cat "$TMP/log"; else grep '^milan-ctrld ' "$TMP/log" || true; fi
}

cat > "$TMP/rows" <<'EOF'
sk|clean| [-B] [none] [-b] [pb2-identify] 
sk|retained-pwrbutton| [-B] [none] [-b] [pb2-identify] 
sk|retained-none| [-B] [none] [-b] [pb2-identify] 
sk|retained-pb2| [-B] [none] [-b] [pb2-identify] 
pb2|clean| [-B] [auto] [-b] [pb2-identify] 
pb2|retained-pwrbutton| [-B] [auto] [-b] [tps65219-pwrbutton] 
pb2|retained-none| [-B] [auto] [-b] [none] 
pb2|retained-pb2| [-B] [auto] [-b] [pb2-identify] 
EOF

while IFS='|' read -r profile data expected; do
	line=$(run_case "$LAUNCHER" "$profile" "$data")
	check "$profile" "$data" "$expected" "$line"
done < "$TMP/rows"

# the reference launcher must start every daemon with the same arguments, byte
# for byte, on the PocketBeagle 2 rows
if [ -n "$REF" ]; then
	while IFS='|' read -r profile data expected; do
		[ "$profile" = pb2 ] || continue
		a=$(run_case "$LAUNCHER" "$profile" "$data" all)
		b=$(run_case "$REF" "$profile" "$data" all)
		if [ -n "$a" ] && [ "$a" = "$b" ]; then
			echo "PASS pb2 $data: $(echo "$a" | wc -l) daemon command lines identical to the reference"
		else
			echo "FAIL pb2 $data: not identical to the reference"
			echo "  under test: $a"
			echo "  reference:  $b"
			fail=1
		fi
	done < "$TMP/rows"
fi

exit "$fail"