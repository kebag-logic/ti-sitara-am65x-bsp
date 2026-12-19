# USB audio names

The bridge names its USB audio streams and every USB channel. The channel names are the AVDECC channel names: the same text, in the same order.

## What a computer sees

| USB item | Name | Direction |
|---|---|---|
| Input stream (terminal and interface) | `AVB In` | network to computer |
| Output stream (terminal and interface) | `AVB Out` | computer to network |
| Input channels 1 to 32 | `AVB In 01` to `AVB In 32` | network to computer |
| Input channels 33 and 34 | `Loopback 01`, `Loopback 02` | computer to computer: the USB loopback |
| Output channels 1 to 32 | `AVB Out 01` to `AVB Out 32` | computer to network |
| Network-side terminals | `AVB In Network`, `AVB Out Network` | board side |
| Clocks | `AVB In Clock`, `AVB Out Clock` | per direction |

No `Inactive` or `Active` string is left in the descriptors. Both settings of each streaming interface carry the stream's name.

## The USB loopback

Every board has 34 input channels and 32 output channels on USB. Input channels 33 and 34 carry back what the computer plays on output channels 1 and 2:

| Input channel | Name | Carries |
|---|---|---|
| 33 | `Loopback 01` | output channel 1, `AVB Out 01` |
| 34 | `Loopback 02` | output channel 2, `AVB Out 02` |

- The samples come back bit for bit: nothing is mixed, converted or resampled.
- The latency is constant while the bridge runs. It is the talker's queue (`AVB_TALKER_LEVEL`, 3 ms), the presentation time offset (`AVB_PTO_NS`, 2 ms) and the playout's USB delay (1 ms).

  That is about 6 ms by design, not yet measured on a board.
- When the computer plays nothing, the loopback channels are silent.
- The loopback works with or without Milan streams.

Each loopback channel is also an AVDECC `AUDIO_CLUSTER`, so a controller can rename it and map it onto a Talker stream ([the USB loopback as a Talker source](usb-loopback-map.md)).

`TDM8_LOOPBACK_CHANNELS=0` in `etc/avb/local.env` on the persistent partition turns the loopback off at the next boot: the bridge is then 32 × 32.

## iPhone and iPad

For 32 × 32 on PB2 or SK, set `TDM8_USB_PROFILE=ios` in `etc/avb/local.env` on the persistent partition and reboot. Remove any conflicting loopback override first.

The [bridge profile](../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env) defaults to zero loopback channels in this mode. The [gadget builder](../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) handles the channel mask and clock requests.

## The AVDECC side

The table gives PB2 indices. On SK, Jack Out L and R occupy 32 and 33. AVB Out moves to 34 through 65.

Jack In takes index 66 on SK. [Loopback 01 and 02](usb-loopback-map.md#clusters-per-board) follow at 67 and 68.

| AVDECC object | Default names | USB counterpart |
|---|---|---|
| `STREAM_INPUT` 0 to 3 | `AVB In 01-08` to `AVB In 25-32` | input channels, 8 per stream |
| `AUDIO_CLUSTER` 0 to 31 | `AVB In 01` to `AVB In 32` | input channel n is cluster n−1 |
| `STREAM_OUTPUT` 0 to 3 | `AVB Out 01-08` to `AVB Out 25-32` | output channels, 8 per stream |
| `AUDIO_CLUSTER` 32 to 63 | `AVB Out 01` to `AVB Out 32` | output channel n is cluster 31+n |
| `AUDIO_CLUSTER` 64 and 65 | `Loopback 01`, `Loopback 02` | input channels 33 and 34 |
| `STREAM_INPUT` 4, `STREAM_OUTPUT` 4 | `CRF In`, `CRF Out` | none: clock reference only |

The defaults come from `milan-linux/config/endstation_pb2_bridge.yaml` (`cluster_names`, the stream names, `crf_sink_name`, `crf_output`). The milan-fpga builder patch `0020-builder-cluster-names` reads them.

## Renaming a channel

A controller renames a channel with `SET_NAME` on its `AUDIO_CLUSTER`. milan-ctrld saves the name in its journal on the persistent partition, as it saves every name.

The new name reaches USB at the next boot of the bridge. Until then the computer keeps the name it read at enumeration.

| Step | When | What happens |
|---|---|---|
| 1 | `SET_NAME` | AVDECC controllers see the new name at once |
| 2 | about 1 s later | the journal saves it; milan-ctrld writes `/var/lib/milan/cluster-names-<model>` |
| 3 | next boot, early | `tdm8-uac2.sh` builds the gadget with that file's names |
| 4 | enumeration | the computer reads the new names, unless it serves them from its cache |

The gadget is never rebuilt while the bridge runs. Rebuilding it would drop the computer's audio and network, so a rename waits for the boot.

Wait a few seconds after a rename before rebooting. A name saved only by the store's last write at shutdown is kept, but reaches USB one boot later.

## The names file

| Item | Value |
|---|---|
| Path | `/var/lib/milan/cluster-names-<model>`, as `milan-bridge.sh cluster-names-path` prints it |
| Written by | milan-ctrld `-C` (`milan-linux/src/cluster_names.c`), at start and after each saved name |
| Read by | `tdm8-uac2.sh` with `TDM8_CHANNEL_NAMES=milan` (`uac2-milan.env`) |
| Format | 66 lines in cluster order: 32 input names, 32 output names, then the loopback's two (`TDM8_CHANNEL_NAMES_LOOPBACK=2`, `uac2-milan.env`), which name input channels 33 and 34. The SK-AM62B-P1's model has 69: the jack's "Jack Out L" and "Jack Out R" after the inputs', its microphone, "Jack In", after the outputs', then the loopback's two. No USB channel takes the jack's three (`TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2`, `TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS=1`, set by the SK post-build) |
| Writes | a new file, synced, renamed over the old one |

Rules on reading:

- No file means the defaults. The first boot, and the first boot after updating from 4.0.1, have none.
- A file with another line count is another model's: the defaults, with a warning on the console.
- An empty line, or one over 64 octets, keeps that channel's default.
- If f_uac2 refuses the names, that direction gets the defaults; the gadget still comes up.

The file is per entity model, as the journal is. A slot with another model never takes these names.

## Computers and cached names

The descriptors keep the vendor and product. A rename changes strings only.

The device revision (`bcdDevice`) follows the release, so a computer reads the new release's descriptors afresh, the loopback's 34 input channels included.

A computer may keep the names it read for that device and revision. Whether macOS and Windows read them again after a bridge reboot alone is not yet measured.

- On Windows, the [cached-descriptor steps](windows-hosts.md#cached-descriptors) make it enumerate afresh.
- On Linux, ALSA does not show these names; `lsusb -v -d 1d6b:0104` reads them from the device.

## Check on a board

```sh
milan-bridge.sh cluster-names-path
cat "$(milan-bridge.sh cluster-names-path)"
tdm8-uac2.sh status | grep ch_names
```

On a Linux computer, `lsusb -v -d 1d6b:0104` shows each terminal's `iChannelNames` and the first channel's name. The input terminal points at `AVB In 01`, the output at `AVB Out 01`.
