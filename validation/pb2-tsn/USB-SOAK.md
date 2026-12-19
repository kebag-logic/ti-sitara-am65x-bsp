# USB audio glitch soak: Linux and Windows

A soak of the board's USB audio path.

A host plays a 32-channel counting ramp to the board's USB audio device, records the board's USB capture at the same time, and checks every recorded frame.

Meanwhile the board's own glitch counters are read.

The same checker, `usb-ramp.py`, runs on Linux and on Windows.

## Prepare and restore the bench

Use an isolated network and agree on an interruption. Disconnect speakers and headphones before playing the full-scale ramp.

1. Save the original USB settings, stream formats, maps and bindings on both endpoints.
2. On PB2 or SK set `TDM8_LOOPBACK_CHANNELS=0` in `etc/avb/local.env` on the persistent partition if needed for [32 × 32](../../docs/usb-names.md#the-usb-loopback). Reboot after a change.
3. Bind all four Talkers to the returning peer as described below. Check both directions before playback.
4. After the trial, stop playback, restore the original settings and reboot if changed. Restore the formats, maps and bindings. Verify the starting state on both endpoints.

## What is looped

The board plays the host's 32 channels into its AAF talkers (8, 8, 8 and 8 channels) and records its AAF listeners into the host's 32 capture channels.

The looping peer binds its inputs to the device’s outputs and returns each input on its matching output. Device inputs bind to those peer outputs.

Any loop that returns the 32 channels unchanged and in order will do.

Use the [32-channel profile in both directions](../../docs/usb-names.md). Run from `validation/pb2-tsn` unless stated otherwise.

Before a run, check on the board (`milan-dp`) that each input's format and audio map carries all its channels.

Narrowing a format can require removing mappings first. Restoring the format alone leaves those channels unmapped.

## The checker

`usb-ramp.py run` plays frame n with the value `(n mod W) * C + c` on channel c (C = channel count, W = 2^32 / C), records, and holds
every recorded frame to the next counter on every channel:

| Defect | Meaning |
|---|---|
| discontinuity | a frame whose counter is not the next one: frames lost or repeated on every channel |
| off the ramp | a frame where some channels are not their expected sample; the defect keeps the mask of those channels, which names the stream |
| silence inside | zero frames between ramp frames |

Each defect is kept with its wall-clock time, to lay against the events of the soak.

The host's own xruns are counted apart: they are the host's, not the board's.

Exit 0 means the checked ramp was bit-exact with no host xrun. The checker accepts `checked_seconds` up to one second short of the requested duration.

The summary (`--out soak.json`) has the counts, the loop's latency, and up to 10000 defects as
`[time, recorded frame, kind, detail]`.

## Linux

Install Python 3, NumPy and alsa-utils (aplay, arecord). The ALSA backend opens the card's `hw` device directly without mixing or conversion.

### One-minute check

Run from the repository root. Replace `CARD_ID` with the host's gadget card ID from `cat /proc/asound/cards`.
Close other audio applications.

`python3 validation/pb2-tsn/usb-ramp.py run --backend alsa --device CARD_ID --channels 32 --rate 48000 --seconds 60 --out soak.json`

Example [summary](../../validation/pb2-tsn/usb-ramp.py) field, `"pass": true`. Check the duration and both host xrun counts.
A false verdict or nonzero exit needs investigation. Compare the first defect with the board counters.

### Longer run

Run from `validation/pb2-tsn`.

```sh
cat /proc/asound/cards                      # the board's card id, e.g. "bridge"
python3 usb-ramp.py run --backend alsa --device CARD_ID --channels 32 --seconds 3600 --out soak.json --progress soak.log
```

## Windows 10 (1703 or later) and Windows 11

Windows has an in-box USB Audio 2.0 class driver.

The check needs WASAPI in exclusive mode: shared mode mixes in floating point and resamples, and a 32-bit ramp does not survive that.

1. Install Python 3.12 or later from python.org, with "Add python.exe to PATH" ticked.
2. In a terminal: `py -m pip install numpy sounddevice`
3. Plug the board in. In Settings > System > Sound > More sound settings (the classic Sound panel), for the board's
   playback device and its recording device:
   - Properties > Advanced: Default Format "32 bit, 48000 Hz";
   - tick "Allow applications to take exclusive control of this device";
   - untick "Enable audio enhancements" where it is offered;
   - Levels: 100, not muted.
4. Find the board's name: `py usb-ramp.py list`. A part of the name is enough for `--device`; the checker takes the
   WASAPI device with 32 channels each way.
5. Run: `py usb-ramp.py run --backend sounddevice --device "<part of the name>" --channels 32 --seconds 3600 --out soak.json --progress soak.log`
6. Close every other application that uses the board's audio first: exclusive mode refuses a device in use.

The board's counters from Windows: `ssh root@<the board's address> milan-dp`, with the OpenSSH client built into Windows, over the NCM control interface after the [Windows NCM acceptance checks](../usb-ncm/WINDOWS.md).

Keep the control bridge and normal management traffic active during the soak.

## The soak

One hour of ramp.

Inject three disturbances:

- Three ACMP churn cycles, unbinding and rebinding the entire loop.
- A grandmaster change and return.
- A five-second drop of the device’s AVB link.

Defects inside an injection's window are expected and graded apart: from 2 s before the injection to 15 s after its recovery.

Outside those windows, a pass is:
- the ramp bit-exact;
- the board's glitch counters unmoved: `talker*_underruns`, `talker*_overruns`, `talker*_late`,
  `listener*_jumps`, `playout_underruns`, `playout_jumps`;
- steady `talker_pitch` and `playout_pitch` in `milan-dp`. Never poll ALSA controls on the live board. See [audio snapshots](../../docs/developer/audio-debug.md).

  Each stays within ±100 ppm of its middle, and never at the control's ends (750000 and 1005000).

Keep the summary, progress log, exact injection times and before/after `milan-dp` snapshots privately. Record any restart that resets the counters.

Lay each defect against the counters that moved in the same interval:
- `talker*` counters: the USB OUT direction, host to board;
- `playout_*` counters: USB IN, board to host;
- `listener*` counters: the network input, i.e. the loop's peer.

Status: the checker and the Linux ALSA backend were run against the board. The sounddevice/WASAPI backend has not
yet been run on a Windows host.
