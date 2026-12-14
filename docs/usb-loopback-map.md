# The USB loopback as a Talker source

## What it does

The [USB loopback](usb-names.md#the-usb-loopback) returns output channels 1 and 2 to the computer on input channels 33 and 34, "Loopback 01" and "Loopback 02".

Each loopback channel is also a mono AUDIO_CLUSTER of the last STREAM_PORT_OUTPUT, 3. A controller maps it onto any Talker stream's channel, STREAM_OUTPUT 0 to 3.

The mapped channel carries exactly what input channels 33 and 34 return to the computer: output channels 1 and 2, delayed by the loopback latency, bit for bit.

Nothing is mixed, converted or resampled. The stream then adds its own presentation time offset, as for every channel.

When the computer plays nothing, or USB is unplugged, the mapped channels carry silence, never old samples.

A frame the USB return never plays, such as one it is too late for, is silent on the mapped channel too.

## Clusters per board

| Board | Model ID | STREAM_PORT_OUTPUT 3 clusters | Loopback 01 | Loopback 02 |
|---|---|---|---|---|
| PocketBeagle 2 | `0x024B4C4250420203` | 10: "AVB Out 25" to "AVB Out 32", "Loopback 01", "Loopback 02" | AUDIO_CLUSTER 64, cluster offset 8 | AUDIO_CLUSTER 65, cluster offset 9 |
| SK-AM62B-P1 | `0x024B4C534B000103` | 11: "AVB Out 25" to "AVB Out 32", "Jack In", "Loopback 01", "Loopback 02" | AUDIO_CLUSTER 67, cluster offset 9 | AUDIO_CLUSTER 68, cluster offset 10 |

The loopback clusters come after every other cluster, so no earlier cluster index moves.

They are unmapped at boot: the default map of STREAM_PORT_OUTPUT 3 maps only "AVB Out 25" to "AVB Out 32". Unmapped, they are sent nowhere.

Their offsets are fixed by the model. An SK whose codec is missing, so with no "Jack In" capture, keeps the loopback at offsets 9 and 10.

## Map it from a controller

A stream channel has one source, so the channel it takes must first be freed. The example sends both loopback channels in STREAM_OUTPUT 3's channels 0 and 1.

| # | Step | AVDECC command | Clause |
|---|---|---|---|
| 1 | Free channels 0 and 1 of STREAM_OUTPUT 3: on STREAM_PORT_OUTPUT 3, remove {stream_index = 3, stream_channel = 0, cluster_offset = 0, cluster_channel = 0} and {3, 1, 1, 0} | AECP `REMOVE_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.46; Milan v1.2 5.4.2.28 |
| 2 | Map the loopback into them: add {3, 0, L1, 0} and {3, 1, L2, 0}, with L1 and L2 from the table below | AECP `ADD_AUDIO_MAPPINGS` | IEEE 1722.1-2021 7.4.45; Milan v1.2 5.4.2.27 |
| 3 | Check it | AECP `GET_AUDIO_MAP` of STREAM_PORT_OUTPUT 3 | IEEE 1722.1-2021 7.4.44; Milan v1.2 5.4.2.26 |
| 4 | Undo | `REMOVE_AUDIO_MAPPINGS` of {3, 0, L1, 0} and {3, 1, L2, 0}, then `ADD_AUDIO_MAPPINGS` of {3, 0, 0, 0} and {3, 1, 1, 0} | as above |

| Board | L1, "Loopback 01" | L2, "Loopback 02" |
|---|---|---|
| PocketBeagle 2 | 8 | 9 |
| SK-AM62B-P1 | 9 | 10 |

The bridge answers `BAD_ARGUMENTS` to a cluster offset past the port's last cluster: past 9 on the PocketBeagle 2, past 10 on the SK-AM62B-P1.

A Listener of that stream then receives output channels 1 and 2 in its channels 0 and 1.

## Names

A controller renames a loopback cluster with `SET_NAME` on its AUDIO_CLUSTER: 64 and 65 on the PocketBeagle 2, 67 and 68 on the SK-AM62B-P1.

AVDECC controllers see the new name at once. Input channels 33 and 34 take it on USB at the next boot, as every channel name does ([renaming a channel](usb-names.md#renaming-a-channel)).

| Board | Lines in `/var/lib/milan/cluster-names-<model>` | In order |
|---|---|---|
| PocketBeagle 2 | 66 | 32 input names, 32 output names, the loopback's two |
| SK-AM62B-P1 | 69 | 32 input names, "Jack Out L", "Jack Out R", 32 output names, "Jack In", the loopback's two |

## Updating to 4.0.3

Updating to 4.0.3 resets the controller settings (names, bindings, formats, maps) once because the entity model changes; the previous settings stay on the other slot for a rollback.

The clusters change the entity model, so the model ID changes.

| Board | 4.0.2-rc12 | 4.0.3 |
|---|---|---|
| PocketBeagle 2 | `0x024B4C4250420202` | `0x024B4C4250420203` |
| SK-AM62B-P1 | `0x024B4C534B000102` | `0x024B4C534B000103` |

At its first start on the new model, milan-ctrld starts on the model's defaults in a new journal of its own, and saves as usual from then on.

It logs one warning naming the previous model's journal. It never changes, renames or deletes that file, so a rollback to the other slot finds its settings.

A provisioned bridge's fixed `journal-soc-<id>.bin` is treated the same way: the new model saves to `journal-soc-<id>-<model>.bin` beside it.

On a board first started on the new model, milan-ctrld creates a blank journal for the previous model: `journal-<previous model>.bin`, or the fixed name on a provisioned bridge.

A rollback to the other slot then starts there on its defaults.

Without that journal, the previous image would find the new model's journal and refuse to start.

milan-ctrld starts whatever saved state it finds: when it cannot read or import it, it logs why and starts on the model's defaults.

The first boot after the update has no names file for the new model, so USB shows the default names until a controller renames them.

## What does not change

- The streams, their formats and their default maps.
- Stream priority and class A traffic, USB visibility without an Ethernet link, and the usb0 rate cap.
- The `ios` USB profile and `TDM8_LOOPBACK_CHANNELS=0` have no loopback. The loopback clusters stay in the model; mapped, they carry silence, never the microphone.

## For integrators

| Item | Value | Source |
|---|---|---|
| Gadget names | `TDM8_CHANNEL_NAMES_LOOPBACK=2`: the names file's last two lines name input channels 33 and 34. A missing or empty line gives "Loopback 01" or "Loopback 02" | [`uac2-milan.env`](../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env), [`tdm8-uac2.sh`](../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) |
| Placement | a talker tap anchored at its port's last two clusters; milan-ctrld publishes each STREAM_PORT_OUTPUT's cluster count in the datapath block | [`talker.h`](../milan-linux/src/talker.h) `from_end`, [`datapath.h`](../milan-linux/src/datapath.h) |
| Data path | a delay line the loopback fills every talker slot, as long as the USB return's delay; the tap reads it without waiting | [`loopback.h`](../milan-linux/src/loopback.h) |
| CPU | about 25 ns per 125 us talker slot, measured offline on an x86 build host, not on a board | |
| Journal | a new model starts on its defaults; the previous model's journal is named in a warning and left as it is | [`model_update.c`](../milan-linux/src/model_update.c) |

Tested on a host:

| Target | Checks |
|---|---|
| `make check` | [`run-netns-loopback-map.sh`](../milan-linux/tests/run-netns-loopback-map.sh) `pb2`: a ramp on output channels 1 and 2, mapped onto a Talker stream; the Listener's samples bit-exact at a constant latency; silence once the computer stops, with no old sample |
| `make check` | `run-netns-loopback-map.sh` `pb2-mic`: a PocketBeagle 2 with a microphone tap configured; the loopback keeps offsets 8 and 9 |
| `make check` | [`run-netns-model-change.sh`](../milan-linux/tests/run-netns-model-change.sh): beside the previous model's journal, milan-ctrld starts on defaults, warns once, saves a renamed entity across a restart, and leaves the previous files byte for byte |
| `make check-sk-jack` | the same on the SK model, without and with the "Jack In" tap; the loopback's offsets stay 9 and 10 |
| `make check` | [`aecp.py`](../milan-linux/tests/aecp.py): the cluster counts and names, `SET_NAME` and `GET_NAME`, the map, an offset past the last cluster refused |

Not measured on a board: the tap's CPU on the Cortex-A53, and whether macOS and Windows read the new names after a bridge reboot.
