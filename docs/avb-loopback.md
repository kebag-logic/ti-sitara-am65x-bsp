# The AVB stream-port loopback

## What it does

The bridge has a two-channel loopback between its Listener side and its Talker side.

| Side | Clusters | Where |
|---|---|---|
| Listener | "Loopback In 01", "Loopback In 02" | the last two AUDIO_CLUSTERs of every STREAM_PORT_INPUT, 0 to 3 |
| Talker | "Loopback Out 01", "Loopback Out 02" | the last two AUDIO_CLUSTERs of every STREAM_PORT_OUTPUT, 0 to 3 |

A controller maps a channel of a received stream onto "Loopback In 01".

The same samples then come out of "Loopback Out 01", which it maps onto a channel of any stream the bridge sends.

So any channel of any received stream can be sent back, to check that stream channel by channel. 02 works the same way, independently of 01.

The samples are bit for bit those received: nothing is mixed, converted or resampled.

The loopback is not a USB channel. The computer has 32 input channels and 32 output channels, and still receives every stream channel mapped onto its "AVB In" clusters.

## Clusters per board

Every stream port has the loopback's two clusters after its own.

| Board | Model ID | Port | Clusters | Loopback 01 | Loopback 02 |
|---|---|---|---|---|---|
| PocketBeagle 2 | `0x024B4C4250420204` | STREAM_PORT_INPUT p, 0 to 3 | 10: 8 "AVB In", "Loopback In 01", "Loopback In 02" | cluster offset 8, AUDIO_CLUSTER 10p + 8 | cluster offset 9, AUDIO_CLUSTER 10p + 9 |
| PocketBeagle 2 | | STREAM_PORT_OUTPUT q, 0 to 3 | 10: 8 "AVB Out", "Loopback Out 01", "Loopback Out 02" | cluster offset 8, AUDIO_CLUSTER 10q + 48 | cluster offset 9, AUDIO_CLUSTER 10q + 49 |
| SK-AM62B-P1 | `0x024B4C534B000104` | STREAM_PORT_INPUT 0 to 2 | 10, as on the PocketBeagle 2 | cluster offset 8, AUDIO_CLUSTER 10p + 8 | cluster offset 9, AUDIO_CLUSTER 10p + 9 |
| SK-AM62B-P1 | | STREAM_PORT_INPUT 3 | 12: 8 "AVB In", "Jack Out L", "Jack Out R", "Loopback In 01", "Loopback In 02" | cluster offset 10, AUDIO_CLUSTER 40 | cluster offset 11, AUDIO_CLUSTER 41 |
| SK-AM62B-P1 | | STREAM_PORT_OUTPUT 0 to 2 | 10, as on the PocketBeagle 2 | cluster offset 8, AUDIO_CLUSTER 10q + 50 | cluster offset 9, AUDIO_CLUSTER 10q + 51 |
| SK-AM62B-P1 | | STREAM_PORT_OUTPUT 3 | 11: 8 "AVB Out", "Jack In", "Loopback Out 01", "Loopback Out 02" | cluster offset 9, AUDIO_CLUSTER 81 | cluster offset 10, AUDIO_CLUSTER 82 |

The loopback's clusters are the last of each port, so the SK's jack clusters keep their cluster offsets.

The four "Loopback In 01" clusters, one per STREAM_PORT_INPUT, all feed the same loopback channel. The four "Loopback Out 01" clusters all read it.

On factory defaults nothing is mapped onto or from the loopback: each port's default map has its stream's 8 channels only.

Factory defaults are a first start, and the one reset of the update to 4.0.4. The mappings a controller makes are saved and kept across restarts.

## Map it from a controller

The example sends channel 0 of STREAM_INPUT 1 back in channel 7 of STREAM_OUTPUT 2, on a PocketBeagle 2.

| # | Step | AVDECC command | Clause |
|---|---|---|---|
| 1 | Feed the loopback: on STREAM_PORT_INPUT 1, add {stream_index = 1, stream_channel = 0, cluster_offset = 8, cluster_channel = 0} | AECP `ADD_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.45; Milan v1.2 5.4.2.27 |
| 2 | Free channel 7 of STREAM_OUTPUT 2: on STREAM_PORT_OUTPUT 2, remove {2, 7, 7, 0} | AECP `REMOVE_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.46; Milan v1.2 5.4.2.28 |
| 3 | Send the loopback there: on STREAM_PORT_OUTPUT 2, add {2, 7, 8, 0} | AECP `ADD_AUDIO_MAPPINGS` | as step 1 |
| 4 | Check it | AECP `GET_AUDIO_MAP` of both ports | IEEE 1722.1-2021 7.4.44; Milan v1.2 5.4.2.26 |
| 5 | Undo | `REMOVE_AUDIO_MAPPINGS` of the two added mappings, then `ADD_AUDIO_MAPPINGS` of {2, 7, 7, 0} | as above |

In a controller's matrix this is two crossings: the stream input channel with "Loopback In 01", and "Loopback Out 01" with the stream output channel.

The stream channel mapped onto "Loopback In 01" stays mapped onto its "AVB In" cluster too, so the computer still receives it.

"Loopback Out 01" can be mapped onto several stream output channels at once, on one port or several.

A stream output channel takes one source, so the channel it takes must first be freed (step 2).

The cluster offsets on the SK-AM62B-P1's last ports are in [the table above](#clusters-per-board).

## One source at a time

A loopback channel takes one stream channel at a time.

| Case | Answer |
|---|---|
| "Loopback In 01" is free | `ADD_AUDIO_MAPPINGS` on any STREAM_PORT_INPUT: `SUCCESS` |
| "Loopback In 01" is fed from one STREAM_PORT_INPUT; a mapping onto "Loopback In 01" arrives on another | `BAD_ARGUMENTS`; no map changes, and no other mapping of that command is added |
| The same, onto "Loopback In 02", which is free | `SUCCESS`: 01 and 02 are independent |

To feed the loopback from another port, remove the mapping on the first port, then add the new one.

milan-ctrld logs each refusal with the port that feeds the loopback.

## Delay

A sample leaves "Loopback Out" 96 frames, 2 ms at 48 kHz, after the presentation time its own stream gave it.

The stream that carries it away then adds its presentation time offset, as it does for every channel.

The 96 frames are counted on the bridge's media clock, from the frame the sample's presentation time falls on.

The talker stamps a slot at its media clock time, less its send lead (milan-mediad `-w`), plus its fixed delay (`-F`). At their defaults, 125 us each, the two cancel.

With other values the delay is still the same every time, longer or shorter by their difference.

With the default 2 ms offset, the sample is presented 4 ms after it was first due.

The delay is the same every time: for every port, after a stream stops and starts again, and after a new mapping.

It does not drift, because both sides count frames of the same media clock.

A frame that reaches the bridge more than 2 ms after its presentation time is too late for the loopback: that frame is silent.

## Silence

"Loopback Out" carries silence, never old samples, when:

- nothing is mapped onto "Loopback In";
- the stream that feeds it is not bound, stopped, or not locked to the media clock;
- the mapping onto "Loopback In" was removed, once the talker or the listener has the new map (below);
- the mapping onto "Loopback In" was changed, from when one of them has the new map until both have it;
- the stream that feeds it stopped being locked;
- the bridge's talker timeline stepped back (a gPTP step), over frames it had already sent.

When a stream unlocks, what the loopback held of it is dropped before its `MEDIA_UNLOCKED` counter shows it.

That happens before the next packet is received, so the next 125 us slot is already silent.

The talker looks for a new map after each slot. Its first slot with the new map is the one after it has taken it.

The listener looks for a new map about every 10 ms.

While neither has the new map, a "Loopback Out" that was already mapped can still carry the old source. In tests that was one packet after the command's `SUCCESS`, rarely two.

From the first slot in which one of them has it, a "Loopback In" whose source the map changes is silent, until both have it. Then only the new source plays. A removed source stays silent.

So a newly mapped "Loopback Out" never carries a source removed before it.

A map change that leaves a "Loopback In" source as it was does not interrupt it.

A media clock restart (`mr` toggled) unlocks the stream at the packet that carries it, also when that packet is not played: too early, or another format.

A frame is never sent twice. After a step back, the frames already sent are silent until the talker is past them, or until the feeding stream locks again.

## Names

A controller renames a loopback cluster with `SET_NAME` on its AUDIO_CLUSTER, as any cluster. Each port's cluster has its own name.

The names file `/var/lib/milan/cluster-names-<model>` has a line for each of them. No USB channel takes these lines ([the names file](usb-names.md#the-names-file)).

| Board | Lines | In order |
|---|---|---|
| PocketBeagle 2 | 80 | per input port: 8 input names, the two "Loopback In"; then per output port: 8 output names, the two "Loopback Out" |
| SK-AM62B-P1 | 83 | the same, with "Jack Out L" and "Jack Out R" before the last input port's "Loopback In", and "Jack In" before the last output port's "Loopback Out" |

## Updating to 4.0.4

Updating to 4.0.4 resets the controller settings (names, bindings, formats, maps) once, to factory defaults, because the entity model changes.

The previous settings stay in the earlier model's journal, which 4.0.4 never writes, for a rollback.

| Board | 4.0.2 | 4.0.3 | 4.0.4 |
|---|---|---|---|
| PocketBeagle 2 | `0x024B4C4250420202` | `0x024B4C4250420203` | `0x024B4C4250420204` |
| SK-AM62B-P1 | `0x024B4C534B000102` | `0x024B4C534B000103` | `0x024B4C534B000104` |

What changes for a controller and a computer:

| Item | 4.0.3 | 4.0.4 |
|---|---|---|
| USB input channels | 34: the last two "Loopback 01", "Loopback 02" | 32 |
| Loopback | USB output channels 1 and 2, back to the computer and onto STREAM_PORT_OUTPUT 3 | any stream input channel, onto any stream output channel |
| Clusters per port | inputs 8 (SK input 3: 10); outputs 8, the last 10 (SK: 11) | inputs 10 (SK input 3: 12); outputs 10 (SK output 3: 11), see [Clusters per board](#clusters-per-board): the AUDIO_CLUSTER indices after the first port's move up |
| USB device revision (`bcdDevice`) | `0x4003` | `0x4004`: it differs from 4.0.3's, so a computer that knew 4.0.3 should read the descriptors afresh (not yet seen on a real computer). Every 4.0.4 release candidate has `0x4004`: a computer that knew another 4.0.4 candidate keeps its cached descriptors until the device is removed on it |

At its first start on the new model, milan-ctrld starts on the model's defaults in a new journal of its own, and saves as usual from then on.

It logs one warning naming each earlier model's journal. It never changes, renames or deletes those files, so a rollback to the other slot finds its settings.

A provisioned bridge's journals are treated the same way: the new model saves to `journal-soc-<id>-<model>.bin` beside the earlier ones.

On a board first started on the new model, milan-ctrld creates blank journals for the two earlier models, so a rollback to either image starts there on its defaults.

milan-ctrld starts whatever saved state it finds: when it cannot read or import it, it logs why and starts on the model's defaults.

The first boot after the update has no names file for the new model, so USB shows the default names until a controller renames them.

## What does not change

- The streams, their formats and their default maps.
- The "AVB In" and "AVB Out" clusters' cluster offsets, and the SK's jack clusters' cluster offsets.
- Stream priority and class A traffic, USB visibility without an Ethernet link, and the usb0 rate cap.

## For integrators

| Item | Value | Source |
|---|---|---|
| Model | every `listeners` and `talkers` entry has `clusters: 10` (the SK's last ones 12 and 11); `cluster_names` lists every cluster in order | [`endstation_pb2_bridge.yaml`](../milan-linux/config/endstation_pb2_bridge.yaml), [`endstation_sk_am62b_bridge.yaml`](../milan-linux/config/sk-am62b/endstation_sk_am62b_bridge.yaml) |
| Data path | one line per loopback channel, indexed by media clock frame. The listener writes each received frame at its presentation time; the talker reads the frame 96 earlier in every 125 us slot. Neither waits for the other, and neither takes a lock | [`loopback.h`](../milan-linux/src/loopback.h) |
| Placement | a talker tap anchored at the last two clusters of every STREAM_PORT_OUTPUT; milan-ctrld publishes each port's cluster count in the datapath block | [`talker_tap.h`](../milan-linux/src/talker_tap.h) `from_end`, `all_ports`; [`datapath.h`](../milan-linux/src/datapath.h) |
| One source | milan-ctrld refuses the mapping while it validates the command, before any map changes | [`milan_ctrld.c`](../milan-linux/src/milan_ctrld.c) `loop_in_free` |
| CPU | about 85 ns per received PDU with both channels mapped, and about 20 ns per 125 us talker slot that carries both channels (15 ns one that carries none), under 0.1 % of a slot, measured on an x86 build host, not on a board | [`test_loopback.c`](../milan-linux/tests/test_loopback.c) |
| Counters | milan-mediad logs, per loopback channel, the frames written, those written after the talker read their place (`late`, a lower bound: a read during the write is not always counted), the cuts and the frames sent | [`loopback.h`](../milan-linux/src/loopback.h) |
| Gadget names | `TDM8_CHANNEL_NAMES_PORT_CHANNELS=8`, `TDM8_CHANNEL_NAMES_PORT_EXTRA=2`: after every 8 names of a direction, the names file has 2 lines no USB channel takes | [`uac2-milan.env`](../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env), [`tdm8-uac2.sh`](../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) |
| Journal | a new model starts on its defaults; the earlier models' journals are named in a warning and left as they are | [`model_update.c`](../milan-linux/src/model_update.c) |

Tested on a host:

| Target | Checks |
|---|---|
| `make check` | [`run-netns-loopback-map.sh`](../milan-linux/tests/run-netns-loopback-map.sh) `pb2`: the loopback fed from every STREAM_PORT_INPUT in turn, in alternate rounds from another port's stream, and sent from every STREAM_PORT_OUTPUT; the samples bit-exact, 96 frames and one presentation time offset late, the same on all 16 pairs; silence while unmapped; a second source refused; Loopback In moved to another channel of the same stream: silence between the two, nothing of the first after it; the feeding stream dropped and back at the same delay; the maps kept across a milan-ctrld restart |
| `make check` | `run-netns-loopback-map.sh` `pb2-mic`: the same with a microphone tap configured |
| `make check` | [`test_loopback.c`](../milan-linux/tests/test_loopback.c): the line alone, written and read by two threads at once; a talker step back sends nothing twice; the generation wrap brings no old frame back |
| `make check` | [`test_listener_rx.c`](../milan-linux/tests/test_listener_rx.c): the listener's own code; nothing written before the input locks; the old source silent in the very next slot after the listener takes a map that removes or moves it, its stream's mr toggle, a timestamp jump, an unbind or an interruption; the other loopback channel plays on |
| `make check` | [`run-netns-model-change.sh`](../milan-linux/tests/run-netns-model-change.sh): beside the 4.0.3 model's journal, milan-ctrld starts on defaults, warns once, saves a renamed entity across a restart, and leaves the previous files byte for byte; the 4.0.3 milan-ctrld then starts on them |
| `make check-sk-jack` | the same on the SK model, without and with the "Jack In" tap |
| `make check` | [`aecp.py`](../milan-linux/tests/aecp.py): the cluster counts and names, `SET_NAME` and `GET_NAME`, the maps, an offset past the last cluster refused |

Not measured on a board: the loopback's CPU on the Cortex-A53, and the delay on real streams.
