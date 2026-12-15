# Debug audio

Start on the board with a known signal playing. Take two snapshots a few seconds apart. Compare counters within one boot and daemon lifetime.

**Use only `cat` for ALSA snapshots. Never poll `amixer` or other ALSA controls on a live board.**

On PREEMPT_RT a control reader can block the [pitch writer](../../milan-linux/src/audio_alsa.c) without priority inheritance. Measuring the stream can cause a glitch.

Examples below are output excerpts from the linked formatters and fixtures. They omit device identities. No hardware observation is implied.

| Board | Signal path |
|---|---|
| PB2 with Ethernet Cap | USB and Milan. No analogue jack. |
| SK-AM62B-P1 | Same bridge plus the 3.5 mm headset jack. [sk-jack-mixer.sh](../../br2-external/board/ti-sk-am62b/rootfs-overlay/usr/sbin/sk-jack-mixer.sh) sets up the TLV320AIC3106 at registration or stack start. |
| [MYIR](../boards/myir-am62x.md) | Check PCM and TDM8 gadget state. The shared Milan image and its diagnostics have yet to be ported. |

## Is audio flowing?

| Board command | Example output | Normal | Investigate |
|---|---|---|---|
| `cat /proc/asound/cards` | `MilanUSB` | Gadget present. SK also has `AM62xSKEVM` once registered. | Missing card after startup. Check gadget binding or codec probe. |
| `cat /proc/asound/card*/pcm*/sub*/status` | `state: RUNNING` | On the expected PCM, `hw_ptr` and `appl_ptr` advance. Idle devices can show `closed`. | `XRUN`, stalled pointers or unexpected close. |
| `milan-dp` | `listener_locked=1` | Active paths advance `talker_frames_tx`, `listener_frames_rx` and `playout_frames` as applicable. | Bound but idle, repeated stops, or a control block with no media rows. |
| `milan-bridge.sh status` | `milan-mediad: running` | Both daemons running. Requests a syslog snapshot from each via SIGUSR1. | `milan-ctrld: not running` or missing media process. |
| `/etc/init.d/S95avb status` | `--- gPTP ---` | Admitted link, time service and stack present. Includes the preceding status request. | Missing port or stopped service. Check the first failed section. |
| `grep -E 'milan-ctrld\|milan-mediad\|S95avb' /var/log/messages` | `gPTP rate` | Fresh summaries after a status request. | `no AVB stack` or repeated restarts. |
| `grep sk-jack-mixer /var/log/messages` (SK) | `the jack at 0 dB` | Setup completed after registration. | `did not take` or only the initial missing-card message. Check the [jack map](../integrator/bring-up-sk-am62b.md). |

[PCM status](../../milan-linux/src/alsa_port.c) tells you a device is running. Advancing [media counters](../../milan-linux/src/milan_dp.c) can still represent silence.
The [status script](../../milan-linux/scripts/milan-bridge.sh) logs both daemons. Use it once per incident.

## Which clock and rate?

| Board command | Example output | Normal | Investigate |
|---|---|---|---|
| `cat /proc/asound/card*/pcm*/sub*/hw_params` | `format: S32_LE`, `rate: 48000` | Open bridge PCM matches the [profile](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env). | Unexpected channel count, rate or `closed` during use. |
| `tdm8-uac2.sh status` | `uac2.c_srate = 48000` | Bound UDC and expected function, rates and channels. | Missing gadget or wrong profile. A TDM8 bridge process marked `DEAD` needs investigation. |
| `milan-dp \| grep -E '^(clock_\|crf\|gptp_)'` | `clock_source=0`, `clock_locked=1` | The [selected source](../../milan-linux/src/media_clock.h) is locked. | Repeated `clock_restarts` or missing PDUs on the chosen input. |

Source 0 is internal, 1 follows CRF and 2 plus the input index follows AAF. Check `crf_active`, `crf_locked` and `crf_pdus` when following CRF.

An unused CRF input may be idle. [Lock fixtures](../../milan-linux/tests/medialock.py) distinguish domain lock from each stream's lock.

## Is gPTP locked?

| Board command | Example output | Normal | Investigate |
|---|---|---|---|
| `flexptpd-status flexptpd.eth0` | `portState SLAVE` | On a follower, `asCapable 1`, `gmPresent 1` and `locked 1` after acquisition. | Missing block, increasing `syncTimeouts` or repeated steps. |
| `milan-dp -g` | `locked=1` | Same block with different names. Compare `time_error_ns` over time. | Persistent unlock or repeated `gm_changes`. |
| `avb-gptp.sh status` | `flexptpd: running` | Service running and publishing updates. | Stopped or stale block. |
| `tail /var/log/flexptpd.log` | `flexptpd: stopped` | No unexpected stops. Logging depends on diagnostics. | A stop coincides with loss of lock. |
| `milan-gptp-watch -i eth0` | `RESULT: PASS` | [Wire check](../../milan-linux/src/gptp_watch.c) sees paired Sync and Follow_Up on a follower. | `RESULT: FAIL`, missed Syncs or missing hardware timestamps. |

See the [status fields](tools.md) and [daemon pin](../../br2-external/package/flexptp-gptp/flexptp.pin). A grandmaster has a different role from a follower.

## Is USB audio following the host?

USB OUT feeds board capture and the Talker. Board playback feeds USB IN. The host adapts OUT to feedback. Compare the [gadget](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) with the host's active alternate setting.

| Command | Example output | Normal | Investigate |
|---|---|---|---|
| Linux host `cat /proc/asound/card*/stream*` | `Status: Running` | The intended direction runs at the negotiated format. | Idle during playback, wrong rate or wrong channel count. |
| Board `cat /sys/kernel/config/usb_gadget/g/functions/uac2.0/c_sync` | `async` | Asynchronous OUT with feedback on the bridge. | Unexpected mode or absent function. |
| Board `milan-dp \| grep -E 'pitch=\|level_\|underruns=\|overruns='` | `talker_level_target=144` | Level stays near the [target](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env) in steady playback. Pitch can move. | Running dry, growing overruns or level drifting to a limit. |

The [UAC2 patches](../../res/tdm8-pb2/uac2-patches) expose one module parameter, `diagnostics`. Completion counters live in debugfs. See [glitch checks](#where-is-a-glitch).

## What does the stream map look like?

| Command | Example output | Normal | Investigate |
|---|---|---|---|
| Board `milan-dp \| grep -E '^(source\|sink)[0-9]'` | `bound:1`, `started:1` | Expected sink bound and started. Check its `format:` and the source's `declared:` separately. | Wrong binding, stopped stream or mismatched format. |
| Board `milan-dp \| grep -E 'map[0-9]=\|map_seq=\|output_clusters'` | `input_map0=count:8 0.0>0.0` | Rows cover intended channels. Media and Talker sequence numbers catch up to the control map. | Missing rows after a format change or persistently stale maps. |
| Controller AECP `GET_STREAM_FORMAT` on STREAM_INPUT and STREAM_OUTPUT | `SUCCESS` | Both ends agree on rate and channel count. | A reduced format can trim mappings. Restoring width alone leaves holes. |
| Controller AECP `GET_AUDIO_MAP` on each STREAM_PORT_INPUT and STREAM_PORT_OUTPUT | `(0, 0, 0, 0)` | Read all pages. Compare stream, channel, cluster offset and cluster channel with the board. | Unmapped output channel gives silence. |
| Controller ACMP `GET_RX_STATE` and `GET_TX_STATE` | `rx-state: SUCCESS`, `tx-state: SUCCESS` | Check the returned peer and stream against the intended binding. | A successful reply alone does not establish flow. |

The [map fixtures](../../milan-linux/tests/aecp.py) use zero-based indices. The [ACMP reader](../../milan-linux/tests/acmp.py) prints the endpoint IDs. Keep captures private.

For the [USB loopback](../usb-names.md), inspect output port 3. The example routing puts `3.0>8.0` on PB2 or `3.0>9.0` on SK.

For the [AVB stream-port loopback proposed in #72](https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/72), check **both** maps.

Follow a Listener channel to Loopback In, then the matching Loopback Out to a Talker channel. Read cluster offsets from the [model table](https://github.com/kebag-logic/ti-sitara-am65x-bsp/blob/avb-loopback-404/docs/avb-loopback.md#clusters-per-board).

For a wire check, run the following on an isolated controller host with raw socket access. Substitute its interface and the board's hexadecimal `entity_id` from `milan-dp`.

| Host command | Example output | Normal | Investigate |
|---|---|---|---|
| `python3 milan-linux/tests/acmp.py IFACE rx-state ENTITY 0` | `rx-state: SUCCESS` | Input zero reports the intended Talker. | `no response in 1 s` or unexpected peer. |
| `python3 milan-linux/tests/acmp.py IFACE tx-state ENTITY 0` | `tx-state: SUCCESS` | Output zero reports expected stream and VLAN. | Missing reply or unexpected destination. |

Keep the full [AECP exerciser](../../milan-linux/tests/aecp.py) in a namespace. It changes state.

## Where is a glitch?

First compare `listener_seq_mismatch`, `listener_late_timestamp`, `talker_late`, `talker_send_errors` and `playout_underruns` in `milan-dp`.
A sequence mismatch can mean reordering. A late timestamp alone does not prove a dropped sample.

| Board command | Example output | Normal | Investigate |
|---|---|---|---|
| `dmesg \| grep -E 'wMaxPacketSize\|config_ep_by_speed\|usb_ep_enable\|dwc3\|u_audio'` | `may drop data!` | No endpoint failures. | Packet size capped, endpoint configuration or enable failed. Correlate with host open and close. |
| `avb-diag enabled && echo on \|\| echo off` | `off` | Off in release operation. | Unexpectedly enabled across boots. |
| `avb-diag on && reboot` | Silent setter | After an agreed interruption, confirm `on` after boot. | Setter failed or no fresh boot. |
| `cat /sys/module/u_audio/parameters/diagnostics` | `Y` | The module's diagnostics switch agrees with the boot setting after gadget setup. | Missing module or stale setting. |
| `cat /sys/kernel/debug/uac2-card*/completions` | `ep=usb_in status=0 count=0 last_ns=0` | Coverage rows for USB IN, OUT and feedback. Zero rows do not count successes. | Growing negative statuses during steady traffic. Separate normal teardown from faults. Verify debugfs if missing. |
| `milan-dp \| grep -E '^(MEDIA_DIAG\|DIAG_CLOCK\|COUNTER_SAMPLE)'` | `MEDIA_DIAG v=1` | With diagnostics enabled, compare each event's count and last time within one epoch. | New `rx_late_drop`, ring errors or PCM xruns. Compare monotonic times with USB errors. |
| `avb-trace.sh status` | `avb-trace: running` | Recorder active after diagnostic boot. | Recorder absent or stale tail. |
| `tail /var/lib/avb-trace/trace.log` | `no status block` | Fresh log, scheduler and observer entries. | Missing clock block, long waits or a daemon restart near the glitch. |
| `milan-obs summary` | `faults=0` | Healthy rings and recorder. | Drops, missed anchors or faults compromise evidence. |
| `milan-obs dump` | `# trigger` | A triggered capture shows the recorder window and task snapshot. | No trigger or missing records. The trace service can already have saved and rearmed it. |
| `avb-diag off && reboot` | Silent setter | Confirm `off` after boot. | Recorder still running after reboot. |

[DIAG](diag-switch.md) adds timing, recording and card writes. [Event definitions](../media-diagnostics.md) distinguish lost frames from protocol counters. [Observer notes](../../milan-obs/README.md) explain frozen captures.

## Did every sample come back?

Use a quiet bench. Disconnect loudspeakers and headphones before playing a full-scale ramp. Run from the repository root on the **host** with Python and NumPy.

| Host command | Example output | Normal | Investigate |
|---|---|---|---|
| `python3 validation/pb2-tsn/ramp-gen.py ramp.wav --channels 32 --seconds 1` | `48000 frames, 32 ch, 48000 Hz, S32_LE` | Creates the reference WAV. | Wrong format or dimensions. |
| `python3 validation/pb2-tsn/ramp-check.py ramp.wav` | `RESULT: PASS` | Repeat with the returned WAV. | The supplied `samples/ramp-fail.wav` reports `drop frames=1`. |
| `python3 validation/pb2-tsn/ramp-fast.py ramp.wav` | `discontinuities 0` | Fast check of long recordings. | Frames off ramp or silence inside. |
| `python3 validation/pb2-tsn/ramp-stream.py gen 1 32 \| python3 validation/pb2-tsn/ramp-stream.py check 32` | `"checked_frames": 48000` | Raw stream self-check, `"ok": true`. | Missing or corrupt frames. |
| `python3 milan-linux/tests/loopback_map.py --selftest` | `[PASS] selftest: a clean recording passes` | Also rejects an early replay. | Either assertion fails. |

For a physical round trip, use a 32 × 32 profile and an unchanged return path on all 32 channels.

On the [USB loopback model](../usb-names.md), set `TDM8_LOOPBACK_CHANNELS=0` in `etc/avb/local.env` on the persistent partition and reboot. Restore the original setting and reboot afterwards.

Bind all four eight-channel Talkers to a returning peer and bind its outputs back to the corresponding Listeners. Keep channel order unchanged.

With ALSA utilities installed, replace `CARD_ID` with the host's gadget card ID from `cat /proc/asound/cards`.
Close other audio applications.

`python3 validation/pb2-tsn/usb-ramp.py run --backend alsa --device CARD_ID --channels 32 --rate 48000 --seconds 60 --out soak.json`

Example [summary](../../validation/pb2-tsn/usb-ramp.py) field, `"pass": true`. Check the duration and both host xrun counts.
A false verdict or nonzero exit needs investigation. Compare the first defect with the board counters.

The [host guide](../../validation/pb2-tsn/USB-SOAK.md) covers Windows and Linux. A clean file self-check alone exercises no USB hardware.

## Did the error reach the wire?

Use a host capture with VLAN tags intact. Replace `capture.pcap` with that file and `STREAM` with the stream ID from the first report.

| Host command | Example output | Normal | Investigate |
|---|---|---|---|
| `python3 -I validation/pb2-tsn/aaf-analyze.py capture.pcap` | `sequence: gaps 0 (missing 0), duplicates 0` | Expected payload format and timestamp steps. | Gaps, duplicates or an unexpected rate. Verify the capture itself. |
| `python3 -I validation/pb2-tsn/aaf-analyze.py capture.pcap --stream STREAM --wav payload.wav` | `RESULT: PASS` | One PCM stream extracted. | Unsupported or changing format. |
| `python3 -I validation/pb2-tsn/ramp-check.py payload.wav` | `bit errors 0` | Known ramp counters and channel order survive. | Drops, repeats or changed bits. Match the ramp width to the stream being checked. |
| `python3 -I validation/pb2-tsn/latency-peer.py capture.pcap` | `RESULT: PASS` | On a synchronized peer with hardware timestamps and matching presentation offset, delays fit the budget. | Check clock domain and offset before attributing delay to the sender. |

Examples use the [capture fixtures](../../validation/pb2-tsn/samples). For live scheduling and queue checks see the [board scripts](../../validation/pb2-tsn/README.md#on-the-board).
