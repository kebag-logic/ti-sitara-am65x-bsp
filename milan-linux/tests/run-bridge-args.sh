#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The daemons' command lines milan-bridge.sh start builds. milan-ctrld gets the
# ENTITY's firmware_version, the image's release (the version file
# tools/version.py stamps from VERSION), and its serial_number, the USB
# gadget's TDM8_SERIAL (IEEE 1722.1-2021 7.2.1). It leaves the AUDIO_CLUSTERs'
# names where the USB gadget reads them (-C, docs/usb-names.md).
# start-stop-daemon and chrt are stubs that record each daemon's command line;
# private user and mount namespaces give the script a /run of its own.
#
# usage: run-bridge-args.sh [SHELL]   (sh; the board's is busybox ash)

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "${1:-}" != --inside ]; then
	exec unshare -rm sh "$0" --inside "${1:-sh}"
fi
RUNSH=$2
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

release=$(cat "$HERE/../../VERSION")
serial=$(sed -n 's/^entity_model_id=0x//p' "$HERE/../config/entity.conf")-0a1b2c3d4e5f
printf '%s\n' "$release" > "$TMP/bsp-version"
cat > "$TMP/avb.env" <<EOF
AVB_ENTITY_CONF=$HERE/../config/entity.conf
AVB_JOURNAL=$TMP/journal.bin
AVB_VERSION_FILE=$TMP/bsp-version
TDM8_SERIAL=$serial
EOF

fail=0
check() { # <what> <expected> <milan-ctrld's command line>
	case "$3" in
	*"$2"*) echo "PASS $1" ;;
	*) echo "FAIL $1: no '$2' in: $3"; fail=1 ;;
	esac
}

bridge() { # <start|stop>
	PATH=$TMP/bin:$PATH AVB_ENV=$TMP/avb.env STUB_LOG=$TMP/log "$RUNSH" "$HERE/../scripts/milan-bridge.sh" "$1" > /dev/null
}

bridge start
bridge stop
line=$(grep '^milan-ctrld ' "$TMP/log")
check "ENTITY firmware_version: the release, $release" " [-F] [$release] " "$line"
check "ENTITY serial_number: the USB serial, $serial" " [-S] [$serial] " "$line"
# the file tdm8-uac2.sh names the USB channels from: per model, as the journal
model=$(sed -n 's/^entity_model_id=0[xX]//p' "$HERE/../config/entity.conf" | tr a-f A-F | sed 's/^0*//')
check "cluster names for the USB gadget: per model, $model" " [-C] [/var/lib/milan/cluster-names-$model] " "$line"
check "journal: AVB_JOURNAL as it is" " [-N] [$TMP/journal.bin] " "$line"

# a service start that opened the port is a startup like any other: ADP takes its
# 0 to 2 s startup draw (Milan v1.2 5.6.3.5.2), and no option asks for another
: > "$TMP/log"
AVB_PORT_OPENED=1 bridge start
bridge stop
check "a start that opened the port: milan-ctrld's command line is any start's" "$line" "$(grep '^milan-ctrld ' "$TMP/log")"

# a provisioned board's fixed journal-soc-<id>.bin: each model its own file beside it
for name in journal-soc-0a1b2c3d4e5f.bin "journal-soc-0a1b2c3d4e5f-$model.bin"; do
	: > "$TMP/log"
	sed -i "/^AVB_JOURNAL=/s|=.*|=$TMP/$name|" "$TMP/avb.env"
	bridge start
	bridge stop
	check "provisioned journal $name: the model's own" " [-N] [$TMP/journal-soc-0a1b2c3d4e5f-$model.bin] " \
		"$(grep '^milan-ctrld ' "$TMP/log")"
done
sed -i "/^AVB_JOURNAL=/s|=.*|=$TMP/journal.bin|" "$TMP/avb.env"

# without a version file, or a serial, milan-ctrld keeps the generated image's
: > "$TMP/log"
sed -i '/^AVB_VERSION_FILE=/s|=.*|=/nonexistent|; /^TDM8_SERIAL=/d' "$TMP/avb.env"
bridge start
bridge stop
line=$(grep '^milan-ctrld ' "$TMP/log")
check "no version file: -F empty, the generated firmware_version" " [-F] [] " "$line"
check "no TDM8_SERIAL: -S empty, the generated serial_number" " [-S] [] " "$line"
line=$(grep '^milan-mediad ' "$TMP/log")
case "$line" in
*"[-j]"*) echo "FAIL no AVB_JACK_PCM: milan-mediad has no jack: $line"; fail=1 ;;
*) echo "PASS no AVB_JACK_PCM: milan-mediad has no jack" ;;
esac
# the stream-port loopback is no USB channel: no -u under either profile. The talker thread runs on with no
# output stream (-U) under the default profile, as 4.0.3's USB loopback kept it; under ios it idles, as in 4.0.3
for profile in default ios; do
	: > "$TMP/log"
	{ [ "$profile" = default ] || echo TDM8_USB_PROFILE=ios; cat "$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env"; } \
		> "$TMP/gadget-$profile.env"
	printf 'AVB_GADGET_ENV=%s\n' "$TMP/gadget-$profile.env" >> "$TMP/avb.env"
	bridge start
	bridge stop
	sed -i '/^AVB_GADGET_ENV=/d' "$TMP/avb.env"
	line=$(grep '^milan-mediad ' "$TMP/log")
	if [ "$profile" = default ]; then
		check "default profile: the gadget's channels, the talker thread running on (-U)" " [-c] [8] [-U] [-t] " "$line"
	else
		check "ios profile: the gadget's channels, the talker thread idle with no stream (no -U)" " [-c] [8] [-t] " "$line"
	fi
	case "$line" in
	*"[-u]"*) echo "FAIL $profile profile: no USB loopback channels (-u): $line"; fail=1 ;;
	*) echo "PASS $profile profile: no USB loopback channels (-u)" ;;
	esac
done

# the SK-AM62B-P1's headphone jack: its PCM and queue to milan-mediad, its mixer set once before
: > "$TMP/log"
printf '#!/bin/sh\necho set >> "%s"\n' "$TMP/setup.log" > "$TMP/bin/jack-setup"
chmod +x "$TMP/bin/jack-setup"
printf 'AVB_JACK_PCM=hw:CARD=AM62xSKEVM,DEV=0\nAVB_JACK_SETUP=%s\n' "$TMP/bin/jack-setup" >> "$TMP/avb.env"
bridge start
bridge stop
line=$(grep '^milan-mediad ' "$TMP/log")
check "AVB_JACK_PCM: milan-mediad plays the jack on it" " [-j] [hw:CARD=AM62xSKEVM,DEV=0] [-q] [4000000] " "$line"
check "AVB_JACK_SETUP: run once, before milan-mediad" "set" "$(cat "$TMP/setup.log" 2>/dev/null)"
exit "$fail"
