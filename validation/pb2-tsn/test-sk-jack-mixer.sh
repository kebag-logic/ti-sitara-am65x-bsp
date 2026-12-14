#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of the SK-AM62B-P1's jack mixer at boot (sk-jack-mixer.sh and
# 82-sk-jack-mixer.rules), with amixer, logger and /proc/asound faked. The
# boot's order on the SK: the AVB stack starts before the sound modules load,
# so milan-bridge.sh's AVB_JACK_SETUP runs with no card; the card then
# registers, its codec driver writing its defaults (aic3x_init: PCM 80, HP DAC
# 71, -23.5 dB), and udev runs the rule's script:
#
#   - no card yet: exit 0 at once, no wait, no control touched, said in syslog;
#   - the card registered with the driver's defaults, then the rule's run: the
#     jack at 0 dB (PCM 127,127, HP DAC 118,118, HP 0,0, switches on) and the
#     microphone into the left ADC (Jack In), logged;
#   - a control that does not take: exit 1, an error in syslog;
#   - the rule: on the add of the SK card's control device alone, running the
#     script the image installs.
#
# usage: test-sk-jack-mixer.sh
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
SK=$HERE/../../br2-external/board/ti-sk-am62b/rootfs-overlay
MIXER=$SK/usr/sbin/sk-jack-mixer.sh
RULE=$SK/etc/udev/rules.d/82-sk-jack-mixer.rules
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
mkdir -p "$T/bin" "$T/asound"
rc=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; sed 's/^/    /' "$T/log" "$T/out" 2>/dev/null; rc=1; }

# the card's controls, one "<name>=<value>" a line; amixer cset changes them
cat > "$T/bin/amixer" <<'FAKE'
#!/bin/sh
echo "amixer $*" >> "$FAKE_LOG"
[ "$1 $2 $3" = "-q -c AM62xSKEVM" ] && [ "$4" = cset ] || exit 1
name=${5#name=}
[ "$name" != "${FAKE_REFUSE:-}" ] || exit 1
grep -q "^$name=" "$FAKE_MIXER" || exit 1
sed -i "s|^$name=.*|$name=$6|" "$FAKE_MIXER"
FAKE
printf '#!/bin/sh\necho "logger $*" >> "$FAKE_LOG"\n' > "$T/bin/logger"
printf '#!/bin/sh\necho "sleep $*" >> "$FAKE_LOG"\n' > "$T/bin/sleep"
chmod +x "$T/bin/"*
export FAKE_LOG="$T/log" FAKE_MIXER="$T/mixer"
run() { env PATH="$T/bin:$PATH" SK_JACK_ASOUND="$T/asound" sh "$MIXER" > "$T/out" 2>&1; }
# the codec as its driver leaves it at probe (tlv320aic3x.c aic3x_init, DEFAULT_VOL)
probe() {
	mkdir -p "$T/asound/AM62xSKEVM"
	cat > "$T/mixer" <<-'EOF2'
	Left HP Mixer DACL1 Switch=on
	Right HP Mixer DACR1 Switch=on
	PCM Playback Volume=80,80
	HP DAC Playback Volume=71,71
	HP Playback Volume=0,0
	HP Playback Switch=off,off
	Left PGA Mixer Mic3R Switch=off
	Right PGA Mixer Mic3R Switch=off
	PGA Capture Volume=0,0
	PGA Capture Switch=off,off
	EOF2
}
has() { grep -qx "$1" "$T/mixer"; }

# milan-bridge.sh at S07, before the sound modules load
: > "$T/log"
run; r=$?
if [ "$r" -eq 0 ] && ! grep -q '^amixer' "$T/log" && ! grep -q '^sleep' "$T/log" &&
   grep -q 'logger -t sk-jack-mixer -p daemon.info no ALSA card AM62xSKEVM yet: 82-sk-jack-mixer.rules' "$T/log"; then
	ok "no card yet (AVB_JACK_SETUP at the stack's start): exit 0 at once, nothing set, said in syslog"
else
	bad "no card yet: exit $r"
fi

# the modules load, the codec's driver writes its defaults, the card registers: the rule runs the script
probe; : > "$T/log"
run; r=$?
if [ "$r" -eq 0 ] && has 'PCM Playback Volume=127,127' && has 'HP DAC Playback Volume=118,118' &&
   has 'HP Playback Volume=0,0' && has 'HP Playback Switch=on,on' && has 'Left HP Mixer DACL1 Switch=on' &&
   has 'Right HP Mixer DACR1 Switch=on'; then
	ok "the card registered with the driver's -23.5 dB, then the rule's run: the jack at 0 dB"
else
	bad "the jack after the rule's run: exit $r"; sed 's/^/    /' "$T/mixer"
fi
if has 'Left PGA Mixer Mic3R Switch=on' && has 'Right PGA Mixer Mic3R Switch=off' && has 'PGA Capture Volume=40,40' &&
   has 'PGA Capture Switch=on,on'; then
	ok "the microphone into the left ADC at +20 dB (Jack In)"
else
	bad "the microphone"; sed 's/^/    /' "$T/mixer"
fi
grep -q 'logger -t sk-jack-mixer -p daemon.info AM62xSKEVM: the jack at 0 dB' "$T/log" &&
	ok "set: logged to syslog" || bad "set: not logged"

probe; : > "$T/log"
FAKE_REFUSE='HP DAC Playback Volume' run; r=$?
if [ "$r" -eq 1 ] && grep -q 'logger -t sk-jack-mixer -p daemon.err HP DAC Playback Volume = 118,118 did not take' "$T/log" &&
   has 'PCM Playback Volume=127,127'; then
	ok "a control that does not take: exit 1, an error in syslog, the others set"
else
	bad "a control that does not take: exit $r"
fi

# the rule: the add of the SK card's control device, the installed script
rules=$(grep -v '^#' "$RULE" | grep .)
if [ "$(echo "$rules" | wc -l)" -eq 1 ] &&
   echo "$rules" | grep -q 'ACTION=="add", SUBSYSTEM=="sound", KERNEL=="controlC\*", ATTRS{id}=="AM62xSKEVM", RUN+="/usr/sbin/sk-jack-mixer.sh"' &&
   [ -x "$MIXER" ]; then
	ok "82-sk-jack-mixer.rules: the SK card's control device added runs /usr/sbin/sk-jack-mixer.sh"
else
	bad "82-sk-jack-mixer.rules: $rules"
fi
exit "$rc"
