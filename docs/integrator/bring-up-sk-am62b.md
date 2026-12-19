# SK-AM62B-P1 bring-up checklist

> **NOT validated on SK-AM62B-P1 hardware.** Each command below is from this tree. Expected results come from the shared image and the SK board configuration.

Do the steps in order.

Stop at the first step that fails.

## Before the first boot

| # | Step | Verify with | Expect | Source |
|---|---|---|---|---|
| 1 | Build the shared kernel with the SK port already in the tree | `make kernel` | the build includes `k3-am625-sk-usb.dtb` | [porting page](porting-sk-am62b.md) |
| 2 | Check the SK bridge tree at PHY address 1 | `sh res/tdm8-pb2/check-ethcap-dtb.sh res/tdm8-sk/k3-am625-sk-usb.dtb 1` | exit 0 | [check script](../../res/tdm8-pb2/check-ethcap-dtb.sh) |
| 3 | Set the boot switches for microSD | the board's DIP switches | SD boot selected | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.16.2 |
| 3a | Boot the [SK factory card](../build/reproducible-build.md#build-from-the-tag) via `boot.scr` | `cat /proc/device-tree/model` | the model names the USB-to-Milan bridge | [SK build script](../../build-tdm8-uac2-sk.sh) |

On a separate extlinux card, select `usb` at the menu. `SK_DEFAULT_LABEL=usb ./build-tdm8-uac2-sk.sh image` only stages files for that card.

## On the board

Log in on `ttyS2`, the XDS110 USB port.

| # | Invariant or item | Verify with | Expect | Source |
|---|---|---|---|---|
| 4 | Image version | `grep VERSION_ID /etc/os-release` | the content of `VERSION` | [`version.py`](../../tools/version.py#L31) |
| 5 | Four cores up | `nproc` | `4` | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |
| 6 | Strict CPSW tree | `ls /proc/device-tree/bus@f0000/ethernet@8000000/ti,tx-dma-strict-priority` | the file exists | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L33) |
| 7 | One AVB port | `ls /sys/class/net` | `eth0`, `usb0`, `lo`, no `eth1` | [`0037` port check](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L426) |
| 8 | Port admitted | `/usr/sbin/avb-shaper.sh admitted && echo admitted` | `admitted` | [`avb-shaper.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L553) |
| 9 | Strict order | Copy `check-prio.sh` and `check-q8-regs.awk` together from `validation/pb2-tsn/`, then run `sh check-prio.sh` | every check passes | [`check-prio.sh`](../../validation/pb2-tsn/check-prio.sh), [Traffic priority](../traffic-priority.md#verification) |
| 10 | CBS on class A only | `tc qdisc show dev eth0` and `/usr/sbin/avb-shaper.sh verify` | one `cbs` qdisc, verify exits 0 | [`avb-shaper.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L553) |
| 11 | PAUSE and EEE off | `/usr/sbin/avb-link.sh check` | exit 0; exit 3, `PENDING`, means no PHY attached yet | [Link policy](../link-policy.md) |
| 12 | usb0 cap | `cat /sys/kernel/config/usb_gadget/g/functions/*.usb0/bulk_mbps` | `50` | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L339) |
| 13 | Diagnostics off | `avb-diag enabled; echo $?` | `1` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| 14 | gPTP running | `milan-dp -g` | `port_state=SLAVE`, then `locked=1` | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L52) |
| 15 | Bridge daemons | `/etc/init.d/S95avb status` | interrupts, shaper, gPTP and stack sections, no errors | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L240) |
| 15a | Identify on LD11 | a Milan controller sets the entity's IDENTIFY control | LD11 blinks until it is cleared or times out, then gets its trigger back. The SK has no identify key: SW5 is the power button, never pressed in this check | [Identify](../../milan-linux/IDENTIFY.md#the-identify-key-per-board-and-the-sk-am62b-p1s-ld11) |

Step 9 uses port 2 register addresses by default, the SK bridge's port as the cap's.

## From the USB host

| # | Invariant or item | Verify with | Expect | Source |
|---|---|---|---|---|
| 16 | USB device revision | `lsusb -v -d 1d6b:0104` | `bcdDevice` matches `VERSION` | [Image build](image-build.md#version-to-usb-device-revision) |
| 17 | 32 x 32 audio | the host's audio settings | 32 input channels, 32 output | [`AVB_USB_CHANNELS`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L145) |
| 18 | Entity under 20 s | stopwatch from power-on to the entity in a controller app | every one of ten boots under 20 s | [release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest), known issues |
| 19 | Entity without a link | unplug Ethernet, refresh the controller | the entity stays listed | [USB entity visibility](../usb-entity-visibility.md) |

## Update path

| # | Item | Verify with | Expect | Source |
|---|---|---|---|---|
| 20 | Slots known | `rauc status` | two rootfs slots, one booted | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| 21 | Update and commit | `rauc install <bundle> && reboot`, then `rauc status` | the other slot booted and marked good | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |

## The jack output

The SK image plays two AUDIO_CLUSTERs of its STREAM_PORT_INPUT 3, "Jack Out L" and "Jack Out R".

They go to the on-board TLV320AIC3106 and its 3.5 mm headphone jack.

The jack's microphone is an input of the bridge: [The jack input](#the-jack-input). The PocketBeagle 2 image has neither the clusters nor the jack.

> **NOT validated on SK-AM62B-P1 hardware.** The data path is tested on a host (below); nothing has played through the codec yet.

### Connecting it from a controller

The jack is unmapped at boot. The default map of STREAM_PORT_INPUT 3 maps only its run's eight clusters, so the jack is silent until a controller maps it.

Dynamic mapping is the only way; there is no fixed default.

| # | Step | AVDECC command | Clause |
|---|---|---|---|
| 1 | Bind one of the SK's STREAM_INPUTs 0 to 3 to a talker's STREAM_OUTPUT | ACMP `CONNECT_RX` (the controller's "connect") | IEEE 1722.1-2021 clause 8 (ACMP) |
| 2 | Map a channel of that stream to the jack: on the SK's STREAM_PORT_INPUT 3, the mapping {stream_index = the STREAM_INPUT, stream_channel = the channel, cluster_offset = 8 for Jack Out L or 9 for Jack Out R, cluster_channel = 0} | AECP `ADD_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.45; Milan v1.2 5.4.2.27 |
| 3 | Check it | AECP `GET_AUDIO_MAP` of STREAM_PORT_INPUT 3, **map index 1**: the port's map is paged eight cluster channels a page, and the jack's two are on the second | IEEE 1722.1-2021 7.4.44; Milan v1.2 5.4.2.26 |
| 4 | Disconnect the jack | AECP `REMOVE_AUDIO_MAPPINGS` of the same mappings | IEEE 1722.1-2021 7.4.46; Milan v1.2 5.4.2.28 |

Any STREAM_INPUT's stream may feed the jack, not only STREAM_INPUT 3's: a mapping names its stream (IEEE 1722.1-2021 7.2.19).

Milan v1.2 maps a STREAM_PORT_INPUT dynamically, with no AUDIO_MAP descriptor (5.3.3.9).

A stream channel may feed the jack and a USB channel at once (5.3.10.1).

The SK answers `BAD_ARGUMENTS` to a cluster_offset past 11 on port 3, and past 9 on ports 0 to 2.

Each port's last two clusters are the [loopback](../avb-loopback.md)'s, "Loopback In 01" and "Loopback In 02": 10 and 11 on port 3, 8 and 9 on ports 0 to 2.

The journal has room for port 3's twelve clusters' mappings (`MILAN_NVM3_MAPIN_ENTRIES_3` in [`nvm_shape_gen.h`](../../milan-linux/config/sk-am62b/nvm_shape_gen.h)); a jack mapping kept across a reboot is not tested here.

### Clocking, latency and drift

The codec's sample clock is its own 12.288 MHz crystal, not the AVB media clock: Linux 7.3 `k3-am62x-sk-common.dtsi` `tlv320_mclk`, with the codec the I2S clock master.

`milan-mediad -j` handles it as it handles the USB host:

| Item | Design | Source |
|---|---|---|
| Path | a second playout on the board's media clock, two channels; the listener writes the jack's mapped stream channels into it from the same PDUs it plays to USB | [`listener.c`](../../milan-linux/src/listener.c) `routes`, [`playout.h`](../../milan-linux/src/playout.h) |
| Rate adaptation | the playout's servo, the one that steers the UAC2 gadget's pitch, steers a software rate converter in front of the codec's PCM (32-tap Kaiser-windowed sinc, 256 phases; flat to 0.01 dB up to 18 kHz, -0.24 dB at 20 kHz, residue below -100 dB) | [`asrc.h`](../../milan-linux/src/asrc.h), [`test_asrc.c`](../../milan-linux/tests/test_asrc.c) |
| Drift | the converter's pitch settles on the crystal's offset from the media clock, up to ±1000 ppm; the servo locks in about 10 s; no sample is dropped or repeated; a presentation error past 1 ms places the playout again (an audible glitch, counted). The codec's path holds frames past its PCM buffer that its delay counts, 1.1 ms on this board: the first measurement after each placement takes them, and as many frames are skipped (`measure_latency`). `milan-mediad` logs it as `jack latency N us measured after placement P`, at most every 10 s | [`playout.c`](../../milan-linux/src/playout.c), [`milan_mediad.c`](../../milan-linux/src/milan_mediad.c) |
| Latency | a constant 4 ms (`AVB_JACK_QUEUE_NS`, `-q`) after the presentation time, the converter's 16-frame hold included, plus the McASP FIFO and the codec's DAC filters (not measured). The jack is therefore about 3 ms behind the USB host's capture and is not sample-aligned with other listeners | [`milan_mediad.c`](../../milan-linux/src/milan_mediad.c) |
| Mixer | set by `sk-jack-mixer.sh` when the codec's card registers (`82-sk-jack-mixer.rules`), after the driver's -23.5 dB defaults; again at a stack start that finds the card (`AVB_JACK_SETUP`). 0 dB from the PCM to the jack; logged (`sk-jack-mixer`); nothing else reads or writes an ALSA control; no controller volume | [`sk-jack-mixer.sh`](../../br2-external/board/ti-sk-am62b/rootfs-overlay/usr/sbin/sk-jack-mixer.sh), [`82-sk-jack-mixer.rules`](../../br2-external/board/ti-sk-am62b/rootfs-overlay/etc/udev/rules.d/82-sk-jack-mixer.rules) |
| Optional | only with `AVB_JACK_PCM` set (the SK post-build sets it); without it, `milan-mediad` runs as on the PocketBeagle 2 | [SK post-build](../../br2-external/board/ti-sk-am62b/post-build.sh) |
| Start order | the codec's card registers from udev a few seconds after the AVB stack starts; `milan-mediad` does not wait for it ([Start, retries and recovery](#start-retries-and-recovery)) | [`milan_mediad.c`](../../milan-linux/src/milan_mediad.c) `jack_codec`, [`playout.h`](../../milan-linux/src/playout.h) `playout_attach`, [`jack_in.h`](../../milan-linux/src/jack_in.h) `jack_in_attach` |

#### Start, retries and recovery

Start:

- The streams start at once. The jack's playout and microphone run silent until each PCM opens.
- The jack's playout is not placed, and takes no input's frames, until its sink is attached.
- The capture's backlog is skipped where it is attached. What came since goes at most 256 frames a slot, unconverted, so the other outputs keep their slot time.
- The maps a controller set apply once the jack plays; saved maps do too, after a reboot.

Retries:

- Each direction is tried on its own: once a second for 30 s, then up to 10 s apart, never given up. One direction opening says nothing of the other.
- A capture the converter refuses, or one that loses its device as it is handed over, is tried again the same way, at the start too.
- Once attached, it logs `the codec's playback attached` (`capture attached`) and the time since its start. A direction still closed after 30 s is logged once, as a warning.

Recovery:

- A capture that loses its device later (the codec unbound) is let go by the talker and logged: `the codec's capture lost its device`. It is then opened again as above.
- A playback that loses its device is not reopened: it needs a daemon restart, as on 4.0.3 ([#80](https://github.com/kebag-logic/ti-sitara-am65x-bsp/issues/80)).

### On the board

| # | Item | Verify with | Expect |
|---|---|---|---|
| 22 | The jack PCM | `cat /proc/asound/cards /proc/asound/pcm` | On card `AM62xSKEVM`, device 0 lists both playback and capture, even before mapping |
| 23 | Jack setup | `grep sk-jack-mixer /var/log/messages` | `the jack at 0 dB` after registration. [Keep controls idle](../developer/audio-debug.md) |
| 24 | The jack's playout | `grep 'jack ' /var/log/messages` | `jack on hw:CARD=AM62xSKEVM,DEV=0: ...`, then, once an input listens, `jack active, locked` with a pitch near 1000000 |
| 25 | Sound | steps 1 and 2 above with a talker playing a tone | the tone in headphones on the jack |

With the Talker running, check `grep -E 'jack in on|without the jack' /var/log/messages`. Expect `jack in on hw:CARD=AM62xSKEVM,DEV=0`. If the log says `running without the jack's microphone`, the capture PCM failed to open.

If step 24 shows the jack locked but step 25 is silent, check the McASP1 FET switch lines (`MCASP1_FET_EN`, `MCASP1_BUF_BT_EN`, `MCASP1_FET_SEL` on the TCA6424).

The tree leaves them as mainline does, and their state at power-on is not known ([SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), "The headphone jack").

### A board that ran an earlier image of this branch

The jack changes the entity model, so the model ID changes (`0x024B4C4250420202` to `0x024B4C534B000101` for the jack output, then to `0x024B4C534B000102` with "Jack In", then to `0x024B4C534B000103` with the USB loopback's clusters).

4.0.4 changes it to `0x024B4C534B000104`, with the stream-port loopback's clusters.

The journal in `/var/lib/milan` is named after the model ID, so the new model starts a new one.

`milan-ctrld` does not carry the earlier SK journals' settings: `0x024B4C534B000104` starts on its defaults ([updating to 4.0.4](../avb-loopback.md#updating-to-404)).

It logs a warning naming each earlier journal, and leaves them as they are for a rollback to the other slot.

### What is not validated

- Anything on a board: the codec's card probing with the headphone and microphone routes, the FET lines and the mixer controls taking.
- S32_LE at 48 kHz on McASP1 with the codec the clock master, and the sound itself.
- The latency past the 4 ms queue (McASP FIFO, the codec's filters) and the converter's CPU load on the A53.
- A jack mapping kept across a reboot.

Tested on a host, with no codec:

| Target | Checks |
|---|---|
| `make check-asrc` | the converter on a fake codec: rate at ±1000 ppm, response, delay, errors |
| `make check-sk-jack` | [`run-netns-jack.sh`](../../milan-linux/tests/run-netns-jack.sh): two SK-model bridges on a veth pair; the cluster names, the default map, ADD and REMOVE on port 3; silence before and after; R - L constant, no frame skipped or repeated; a simulated codec 150 ppm fast (or `JPPM=-300`) followed to within 5 ppm. [`run-netns-jack-in.sh`](../../milan-linux/tests/run-netns-jack-in.sh) at +150 and -150 ppm: the microphone, its checks in [The jack input](#the-jack-input) |

## The jack input

The SK image captures the jack's microphone as one AUDIO_CLUSTER of its STREAM_PORT_OUTPUT 3, "Jack In".

It is descriptor 80, cluster 8 of the port, after "AVB Out 25" to "AVB Out 32".

A controller sends it in any channel of STREAM_OUTPUT 3's stream. The jack outputs, "Jack Out L" and "Jack Out R", stay as above.

> **NOT validated on SK-AM62B-P1 hardware.** The data path is tested on a host; nothing has been captured from the codec yet.

### Connecting it from a controller

"Jack In" is unmapped at boot: the default map of STREAM_PORT_OUTPUT 3 maps only its run's eight clusters. Unmapped, it is sent nowhere.

A stream channel has one source, so the channel it takes must first be freed.

| # | Step | AVDECC command | Clause |
|---|---|---|---|
| 1 | Free a channel of STREAM_OUTPUT 3, e.g. channel 0: on STREAM_PORT_OUTPUT 3, remove {stream_index = 3, stream_channel = 0, cluster_offset = 0, cluster_channel = 0} | AECP `REMOVE_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.46; Milan v1.2 5.4.2.28 |
| 2 | Map the microphone into it: add {3, 0, cluster_offset = 8, 0} | AECP `ADD_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.45; Milan v1.2 5.4.2.27 |
| 3 | Check it | AECP `GET_AUDIO_MAP` of STREAM_PORT_OUTPUT 3 | IEEE 1722.1-2021 7.4.44; Milan v1.2 5.4.2.26 |
| 4 | Undo | `REMOVE_AUDIO_MAPPINGS` of {3, 0, 8, 0}, then `ADD_AUDIO_MAPPINGS` of {3, 0, 0, 0} | as above |

Milan v1.2 maps a STREAM_PORT_OUTPUT dynamically (5.3.3.9, 5.3.9.1). A channel no mapping names carries silence (5.3.9.1).

The SK answers `BAD_ARGUMENTS` to a cluster_offset past 10 on port 3, and past 9 on ports 0 to 2.

Each port's last two clusters are the [loopback](../avb-loopback.md)'s, "Loopback Out 01" and "Loopback Out 02": 9 and 10 on port 3, 8 and 9 on ports 0 to 2.

### Clocking, latency and drift

The mirror of the jack output, on the talker side:

| Item | Design | Source |
|---|---|---|
| Capture | the codec's PCM through the ALSA glue, 2 channels S32_LE at 48 kHz; channel 0 (the left ADC) is the microphone | [`alsa_port.h`](../../milan-linux/src/alsa_port.h), [`jack_in.h`](../../milan-linux/src/jack_in.h) |
| Rate adaptation | the same software converter, in front of the talker; a level servo steers its pitch until 192 frames (`AVB_JACK_QUEUE_NS`, 4 ms) wait for the talker | [`asrc.h`](../../milan-linux/src/asrc.h) `audio_asrc_src_open` |
| Drift | the pitch settles on the crystal's offset from the media clock, up to ±1000 ppm; no sample dropped or repeated once locked | [`test_jack_in.c`](../../milan-linux/tests/test_jack_in.c) |
| Latency | the 4 ms queue, the codec's period and the converter's 16 frames, plus the codec's ADC filters (not measured), before the stream's presentation time offset | [`milan_mediad.c`](../../milan-linux/src/milan_mediad.c) |
| Codec path | the headset's mic ring on MIC3R, its bias the codec's "Mic Bias" (2.0 V); the [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) routes it, line in stays unrouted | [SK bridge tree](../../res/tdm8-sk/k3-am625-sk-usb.dts), "The headphone jack" |
| Mixer | set by `sk-jack-mixer.sh` with the outputs': MIC3R into the left PGA mixer alone, the PGA at +20 dB (`SK_JACK_MIC_PGA`, half-dB steps, default 40), AGC off; never read or written at run time | [`sk-jack-mixer.sh`](../../br2-external/board/ti-sk-am62b/rootfs-overlay/usr/sbin/sk-jack-mixer.sh) |
| Errors | an xrun of the codec's capture is recovered by the glue and counted (`lost`); the microphone primes again. A converter restart rings for about 32 frames | `grep 'jack in' /var/log/messages` |

The microphone is rate-adapted, so it is not bit-exact against the codec's samples: a ramp comes through within ±1 LSB, with no frame skipped or repeated.

### What is tested on a host

| Target | Checks |
|---|---|
| `make check-jack-in` | [`test_jack_in.c`](../../milan-linux/tests/test_jack_in.c): a fake codec, slot by slot; priming silence, ±150 ppm followed and locked, a codec xrun and a codec that stops |
| `make check-sk-jack` | [`run-netns-jack-in.sh`](../../milan-linux/tests/run-netns-jack-in.sh): the default map, `BAD_ARGUMENTS`, silence while unmapped, the microphone's ramp in stream 3 channel 0 within 0.5 s, the crystal's ±150 ppm followed to within 5 ppm, the stream's other channels bit for bit, silence after REMOVE |
| `make check-alsa-port` | [`test_alsa_port.c`](../../milan-linux/tests/test_alsa_port.c): the glue's start, xrun, suspend and stop policy on alsa-lib's null PCM; no ALSA call outside it |

## References

| Source |
|---|
| [Porting to SK-AM62B-P1](porting-sk-am62b.md) |
| IEEE 1722.1-2021 (AVDECC) 7.2.19, 7.4.44 to 7.4.46; Avnu Milan Specification v1.2 5.3.3.9, 5.3.10.1, 5.4.2.26 to 5.4.2.28 |
| [Invariants](invariants.md) |
| [Developer guide: classic issues](../developer/classic-issues.md) |
| TI SPRUJ40F, *AM62x SK EVM User's Guide*: [PDF](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) |
| [Latest release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest) |
