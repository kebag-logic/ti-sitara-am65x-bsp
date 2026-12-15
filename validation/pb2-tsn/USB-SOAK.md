# USB audio glitch soak: Linux and Windows

A soak of the board's USB audio path.

A host plays a 32-channel counting ramp to the board's USB audio device, records the board's USB capture at the same time, and checks every recorded frame.

Meanwhile the board's own glitch counters are read.

The same checker, `usb-ramp.py`, runs on Linux and on Windows.

## What is looped

The board plays the host's 32 channels into its AAF talkers (8, 8, 8 and 8 channels) and records its AAF listeners into the host's 32 capture channels.

The looping peer binds its inputs to the device’s outputs and returns each input on its matching output. Device inputs bind to those peer outputs.

Any loop that returns the 32 channels unchanged and in order will do.

Before a run, check on the board (`milan-dp`) that each input's format and audio map carries all its channels.

Reducing an AAF input’s channel count trims its map. Restoring the format does not restore mappings. Until repaired, that input returns only its initial channels.

## The checker

`usb-ramp.py run` plays frame n with the value `(n mod W) * 24 + c` on channel c (W = 2^32 / 24), records, and holds
every recorded frame to the next counter on every channel:

| Defect | Meaning |
|---|---|
| discontinuity | a frame whose counter is not the next one: frames lost or repeated on every channel |
| off the ramp | a frame where some channels are not their expected sample; the defect keeps the mask of those channels, which names the stream |
| silence inside | zero frames between ramp frames |

Each defect is kept with its wall-clock time, to lay against the events of the soak.

The host's own xruns are counted apart: they are the host's, not the board's.

Exit 0 means the ramp came back bit-exact for the whole run with no host xrun.

The summary (`--out soak.json`) has the counts, the loop's latency, and up to 10000 defects as
`[time, recorded frame, kind, detail]`.

## Linux

Needs Python 3 with numpy, and alsa-utils (aplay, arecord). The ALSA backend opens the card's `hw` device: no mixer,
no conversion.

```sh
cat /proc/asound/cards                      # the board's card id, e.g. "bridge"
python3 usb-ramp.py run --backend alsa --device <card id> --seconds 3600 --out soak.json --progress soak.log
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
- the two servo pitches steady: `talker_pitch` and `playout_pitch` in `milan-dp`; the gadget's "Capture Pitch" and "Playback Pitch" controls on the board.

  Each stays within ±100 ppm of its middle, and never at the control's ends (750000 and 1005000).

- the CPU at 1.4 GHz the whole run, never throttled ([CPU frequency](../../docs/integrator/cpu-frequency.md)).

  On the board, for the whole soak: `cpu-lock.sh watch --interval 10 --count 720 > cpu-soak.txt` (2 h; size `--count` to the run).

  It logs each CPU's frequency, each thermal zone's temperature and each cooling device's state every 10 s.

  It ends with the maximum temperature and the board check: `RESULT: PASS` is required. Any throttle, at any time, is a FAIL, injection windows included.

  Report the maximum temperature and its margin to the 95 C passive trip.

Lay each defect against the counters that moved in the same interval:
- `talker*` counters: the USB OUT direction, host to board;
- `playout_*` counters: USB IN, board to host;
- `listener*` counters: the network input, i.e. the loop's peer.

Status: the checker and the Linux ALSA backend were run against the board. The sounddevice/WASAPI backend has not
yet been run on a Windows host.
