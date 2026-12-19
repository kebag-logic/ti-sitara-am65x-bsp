#!/bin/sh
# Usage: sk-jack-mixer.sh. Sets the SK-AM62B-P1's TLV320AIC3106 mixer for the
# headset jack, once its sound card is registered.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# The sound drivers are modules, and the boot loads them only after the AVB
# stack has started: so 82-sk-jack-mixer.rules runs this when the card's
# control device is added, after the codec's driver wrote its defaults
# (aic3x_init: every volume at -23.5 dB), at every boot. milan-bridge.sh runs
# it too, as AVB_JACK_SETUP (the SK's /etc/avb/avb.env: made by its
# post-build, bound at boot by board-detect.sh), for a card already there,
# such as at a restart of the stack; without a card that is no failure. The
# codec's
# DACs reach HPLOUT and HPROUT, the 3.5 mm jack (k3-am625-sk-usb.dts),
# through its HP mixers, which the driver resets to off:
# DACL1 into the left HP mixer, DACR1 into the right, at 0 dB from the PCM to
# the output stage, the output stage at 0 dB and unmuted. The control names are
# tlv320aic3x.c's (Linux 7.3).
#
# The headset's microphone, on MIC3R behind the codec's mic bias, goes into
# the left PGA mixer, so it is the left ADC, channel 0 of the capture that
# milan-mediad sends as "Jack In"; the right PGA mixer stays empty. The PGA's
# gain is SK_JACK_MIC_PGA half-dB steps, 40 (+20 dB) unless set: a headset's
# electret at speech level is then around -10 dBFS. The ADC's AGC stays off,
# as the driver leaves it, so the gain is fixed.
#
# Nothing else reads or writes the mixer: milan-mediad plays and captures the
# jack at fixed gains, and a controller has no control of them.
#
# The card is the device tree's simple-audio-card "AM62x-SKEVM", whose ALSA ID
# is AM62xSKEVM. Logged to syslog (tag sk-jack-mixer): udev keeps no output.
# Exit 0 when set, or with no card yet; 1 when a control does not take.

# udev runs it with what environment it has
PATH=${PATH:+$PATH:}/usr/sbin:/usr/bin:/sbin:/bin
CARD=${SK_JACK_CARD:-AM62xSKEVM}
MIC_PGA=${SK_JACK_MIC_PGA:-40}
ASOUND=${SK_JACK_ASOUND:-/proc/asound}
log() { # <priority> <message>
	echo "sk-jack-mixer: $2" >&2
	logger -t sk-jack-mixer -p "daemon.$1" "$2" 2>/dev/null
}
if [ ! -e "$ASOUND/$CARD" ]; then
	log info "no ALSA card $CARD yet: 82-sk-jack-mixer.rules sets its mixer once it is registered"
	exit 0
fi

rc=0
set_control() { # <name> <value>
	amixer -q -c "$CARD" cset name="$1" "$2" || { log err "$1 = $2 did not take"; rc=1; }
}
# the TLV controls count up to 0 dB: PCM 127 (DAC volume, 0 dB), HP DAC 118
# (the HP mixer's DAC input, 0 dB), HP 0 (the output stage's gain, 0 dB)
set_control 'Left HP Mixer DACL1 Switch' on
set_control 'Right HP Mixer DACR1 Switch' on
set_control 'PCM Playback Volume' 127,127
set_control 'HP DAC Playback Volume' 118,118
set_control 'HP Playback Volume' 0,0
set_control 'HP Playback Switch' on,on
# the microphone: MIC3R into the left ADC alone, the PGA at MIC_PGA (0 to 119)
set_control 'Left PGA Mixer Mic3R Switch' on
set_control 'Right PGA Mixer Mic3R Switch' off
set_control 'PGA Capture Volume' "$MIC_PGA,$MIC_PGA"
set_control 'PGA Capture Switch' on,on
[ "$rc" -ne 0 ] || log info "$CARD: the jack at 0 dB (PCM 127, HP DAC 118, HP 0), MIC3R into the left ADC at PGA $MIC_PGA"
exit "$rc"
