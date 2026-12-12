#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of board-detect.sh, the step at the top of rcS that gives the
# SK-AM62B-P1 its own board data in the PocketBeagle 2's image, on fake roots:
#
#   D1  a PocketBeagle 2 ("beagle,am62-pocketbeagle2", "ti,am625"): board
#       pocketbeagle2, nothing mounted, no init reload, even with the SK's
#       board data in the image
#   D2  an SK ("ti,am625-sk", "ti,am625"): board sk-am62b, each board file
#       bound over its own path, in order, and init told to reload inittab
#   D3  a compatible that only looks like the SK's (ti,am625-skx), the SoC
#       alone, or no device tree at all: pocketbeagle2
#   D4  a board file with no file of the image's to replace: an error and
#       exit 1, the other files still bound
#   D5  a real run (a mount stand-in, init a process of the test's): the
#       mounts done, SIGHUP sent to init, the board in /run/board; a second run in the same boot
#       does nothing
#   D6  a real run on a PocketBeagle 2: /run/board says pocketbeagle2,
#       nothing mounted, no signal, nothing printed
#
# usage: test-board-detect.sh [BSP root]
#   BUSYBOX=/path/to/busybox test-board-detect.sh   runs the script under
#   BusyBox ash, with the BusyBox applets it uses first in PATH
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=${1:-$(cd "$HERE/../.." && pwd)}
DETECT=$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/board-detect.sh
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0
ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

[ -f "$DETECT" ] || { bad "no $DETECT"; exit 1; }

SH=sh
if [ -n "${BUSYBOX:-}" ]; then
	mkdir -p "$T/bb"
	for a in sh tr find sort cat; do
		"$BUSYBOX" --list | grep -qx "$a" && ln -s "$BUSYBOX" "$T/bb/$a"
	done
	PATH=$T/bb:$PATH
	export PATH
	SH="$BUSYBOX sh"
	echo "  info  board-detect.sh under $BUSYBOX: $(ls "$T/bb" | tr '\n' ' ')"
fi

# a root with the image's files and the SK's board data
R=$T/root
mkdir -p "$R/etc/avb" "$R/etc/milan" "$R/usr/sbin" "$R/usr/share/board/sk-am62b/etc/avb" \
	"$R/usr/share/board/sk-am62b/etc/milan" "$R/usr/share/board/sk-am62b/usr/sbin"
for f in etc/avb/avb.env etc/milan/entity.conf etc/inittab usr/sbin/milan-ctrld; do
	echo "image $f" > "$R/$f"
	echo "sk $f" > "$R/usr/share/board/sk-am62b/$f"
done

# the stand-ins of a real run: mount records its arguments; init is a
# process of the test's own (BOARD_INIT_PID; kill is the shell's builtin)
# that records a SIGHUP and leaves, or leaves by itself after 10 s
mkdir -p "$T/bin"
printf '#!/bin/sh\necho "mount $*" >> "%s/calls"\n' "$T" > "$T/bin/mount"
chmod +x "$T/bin/mount"
init_start() { # sets init_pid
	sh -c 'trap "echo SIGHUP >> \"$1/calls\"; exit 0" HUP; i=0; while [ "$i" -lt 200 ]; do sleep 0.05; i=$((i + 1)); done' sh "$T" &
	init_pid=$!
	sleep 0.2
}
init_stop() { # waits for a SIGHUP'd init, or stops one still waiting
	if [ "${1:-}" = hup ]; then
		wait "$init_pid"
	else
		kill "$init_pid" 2>/dev/null
		wait "$init_pid" 2>/dev/null
	fi
}

compat() { # <file> <string>...: a device tree compatible, NUL-separated
	f=$1; shift
	: > "$f"
	for c in "$@"; do printf '%s\0' "$c" >> "$f"; done
}

# dry run: <compat file> > $T/out, rc in $rc
dry() {
	BOARD_DT_COMPAT=$1 BOARD_ROOT=$R BOARD_RUN=$T/run-dry $SH "$DETECT" --dry-run > "$T/out" 2> "$T/err"
	rc=$?
}

# ---- D1 ----
compat "$T/pb2" beagle,am62-pocketbeagle2 ti,am625
dry "$T/pb2"
if [ "$rc" = 0 ] && [ "$(cat "$T/out")" = "board pocketbeagle2" ] && [ ! -s "$T/err" ]; then
	ok "D1 PocketBeagle 2: board pocketbeagle2, nothing bound, no reload"
else
	bad "D1 PocketBeagle 2: rc $rc, out: $(tr '\n' '|' < "$T/out") err: $(cat "$T/err")"
fi

# ---- D2 ----
compat "$T/sk" ti,am625-sk ti,am625
dry "$T/sk"
cat > "$T/want" << 'EOF'
board sk-am62b
bind /usr/share/board/sk-am62b/etc/avb/avb.env /etc/avb/avb.env
bind /usr/share/board/sk-am62b/etc/inittab /etc/inittab
bind /usr/share/board/sk-am62b/etc/milan/entity.conf /etc/milan/entity.conf
bind /usr/share/board/sk-am62b/usr/sbin/milan-ctrld /usr/sbin/milan-ctrld
reload /etc/inittab
EOF
if [ "$rc" = 0 ] && cmp -s "$T/out" "$T/want" && [ ! -s "$T/err" ]; then
	ok "D2 SK: board sk-am62b, 4 files bound in order, inittab reloaded"
else
	bad "D2 SK: rc $rc"; diff "$T/want" "$T/out" | sed 's/^/        /'
fi

# ---- D3 ----
d3=0
compat "$T/skx" ti,am625-skx ti,am625
compat "$T/soc" ti,am625
for f in "$T/skx" "$T/soc" "$T/none"; do
	dry "$f"
	[ "$rc" = 0 ] && [ "$(cat "$T/out")" = "board pocketbeagle2" ] || { d3=1; echo "        $(basename "$f"): rc $rc $(tr '\n' '|' < "$T/out")"; }
done
if [ "$d3" = 0 ]; then ok "D3 ti,am625-skx, ti,am625 alone, no device tree: pocketbeagle2"
else bad "D3 a board that is not the SK"; fi

# ---- D4 ----
echo "sk extra" > "$R/usr/share/board/sk-am62b/etc/avb/extra.env"
dry "$T/sk"
if [ "$rc" = 1 ] && grep -q 'etc/avb/extra.env: no /etc/avb/extra.env to replace' "$T/err" &&
   [ "$(grep -c '^bind ' "$T/out")" = 4 ] && ! grep -q extra "$T/out"; then
	ok "D4 a board file with nothing to replace: exit 1, named, the other 4 still bound"
else
	bad "D4 rc $rc, err: $(cat "$T/err"), out: $(tr '\n' '|' < "$T/out")"
fi
rm -f "$R/usr/share/board/sk-am62b/etc/avb/extra.env"

# ---- D5 ----
mkdir -p "$T/run"
: > "$T/calls"
init_start
BOARD_DT_COMPAT=$T/sk BOARD_ROOT=$R BOARD_RUN=$T/run BOARD_INIT_PID=$init_pid PATH="$T/bin:$PATH" $SH "$DETECT" > "$T/out" 2> "$T/err"
rc=$?
init_stop hup
cat > "$T/want" << EOF
mount -o bind $R/usr/share/board/sk-am62b/etc/avb/avb.env $R/etc/avb/avb.env
mount -o bind $R/usr/share/board/sk-am62b/etc/inittab $R/etc/inittab
mount -o bind $R/usr/share/board/sk-am62b/etc/milan/entity.conf $R/etc/milan/entity.conf
mount -o bind $R/usr/share/board/sk-am62b/usr/sbin/milan-ctrld $R/usr/sbin/milan-ctrld
SIGHUP
EOF
first=1
[ "$rc" = 0 ] && cmp -s "$T/calls" "$T/want" && [ "$(cat "$T/run/board")" = sk-am62b ] &&
	[ "$(cat "$T/out")" = "board-detect: sk-am62b, 4 file(s) from /usr/share/board/sk-am62b" ] && first=0
[ "$first" = 0 ] || { echo "        first run:"; diff "$T/want" "$T/calls" | sed 's/^/        /'; }
: > "$T/calls"
init_start
BOARD_DT_COMPAT=$T/sk BOARD_ROOT=$R BOARD_RUN=$T/run BOARD_INIT_PID=$init_pid PATH="$T/bin:$PATH" $SH "$DETECT" > "$T/out2" 2>&1
rc2=$?
init_stop
if [ "$first" = 0 ] && [ "$rc2" = 0 ] && [ ! -s "$T/calls" ] && [ ! -s "$T/out2" ]; then
	ok "D5 SK, real run: 4 bind mounts, SIGHUP to init, /run/board sk-am62b; the second run does nothing"
else
	bad "D5 rc $rc/$rc2, run/board $(cat "$T/run/board" 2>/dev/null), out: $(cat "$T/out"), second run: $(cat "$T/calls" "$T/out2")"
fi

# ---- D6 ----
rm -rf "$T/run"; mkdir -p "$T/run"
: > "$T/calls"
init_start
BOARD_DT_COMPAT=$T/pb2 BOARD_ROOT=$R BOARD_RUN=$T/run BOARD_INIT_PID=$init_pid PATH="$T/bin:$PATH" $SH "$DETECT" > "$T/out" 2>&1
rc=$?
init_stop
if [ "$rc" = 0 ] && [ ! -s "$T/calls" ] && [ ! -s "$T/out" ] && [ "$(cat "$T/run/board")" = pocketbeagle2 ]; then
	ok "D6 PocketBeagle 2, real run: /run/board pocketbeagle2, no mount, no signal, silent"
else
	bad "D6 rc $rc, calls: $(cat "$T/calls"), out: $(cat "$T/out")"
fi

[ "$FAILS" = 0 ] || { echo "board-detect: $FAILS check(s) failed"; exit 1; }
echo "board-detect: all checks passed"
exit 0
