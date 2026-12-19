# USB audio names

The bridge names its USB audio streams and every USB channel. The channel names are the AVDECC channel names: the same text, in the same order.

## What a computer sees

| USB item | Name | Direction |
|---|---|---|
| Input stream (terminal and interface) | `AVB In` | network to computer |
| Output stream (terminal and interface) | `AVB Out` | computer to network |
| Input channels 1 to 32 | `AVB In 01` to `AVB In 32` | network to computer |
| Output channels 1 to 32 | `AVB Out 01` to `AVB Out 32` | computer to network |
| Network-side terminals | `AVB In Network`, `AVB Out Network` | board side |
| Clocks | `AVB In Clock`, `AVB Out Clock` | per direction |

No `Inactive` or `Active` string is left in the descriptors. Both settings of each streaming interface carry the stream's name.

## The loopback

The bridge is 32 × 32 on USB. Its loopback is between its AVB streams, not on USB ([the AVB stream-port loopback](avb-loopback.md)).

A controller maps a received stream channel onto "Loopback In", and "Loopback Out" onto a sent one.

4.0.3 had a USB loopback instead: input channels 33 and 34, "Loopback 01" and "Loopback 02". From 4.0.4 the computer has 32 input channels.

## iPhone and iPad

For 32 × 32 on PB2 or SK, set `TDM8_USB_PROFILE=ios` in `etc/avb/local.env` on the persistent partition and reboot.

The [gadget builder](../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) handles the channel mask and clock requests.

## The AVDECC side

The table gives PB2 indices. On SK, Jack Out L and R occupy 38 and 39, so every output cluster's index is 2 higher. Jack In takes 80.

The [loopback's clusters](avb-loopback.md#clusters-per-board) are the last two of every port on both boards.

| AVDECC object | Default names | USB counterpart |
|---|---|---|
| `STREAM_INPUT` 0 to 3 | `AVB In 01-08` to `AVB In 25-32` | input channels, 8 per stream |
| `AUDIO_CLUSTER` 0 to 39, 10 per `STREAM_PORT_INPUT` | 8 of `AVB In 01` to `AVB In 32`, then `Loopback In 01`, `Loopback In 02` | input channels, 8 per port; none for the loopback's |
| `STREAM_OUTPUT` 0 to 3 | `AVB Out 01-08` to `AVB Out 25-32` | output channels, 8 per stream |
| `AUDIO_CLUSTER` 40 to 79, 10 per `STREAM_PORT_OUTPUT` | 8 of `AVB Out 01` to `AVB Out 32`, then `Loopback Out 01`, `Loopback Out 02` | output channels, 8 per port; none for the loopback's |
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
| Format | 80 lines in cluster order: per input port 8 input names and the loopback's two, then per output port 8 output names and the loopback's two. No USB channel takes the loopback's lines (`TDM8_CHANNEL_NAMES_PORT_CHANNELS=8`, `TDM8_CHANNEL_NAMES_PORT_EXTRA=2`, `uac2-milan.env`). The SK-AM62B-P1's model has 83: "Jack Out L" and "Jack Out R" before the last input port's loopback names, "Jack In" before the last output port's. No USB channel takes the jack's three either (`TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2`, `TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS=1`, set by the SK post-build) |
| Writes | a new file, synced, renamed over the old one |

Rules on reading:

- No file means the defaults. The first boot, and the first boot after updating from 4.0.1, have none.
- A file with another line count is another model's: the defaults, with a warning on the console.
- An empty line, or one over 64 octets, keeps that channel's default.
- If f_uac2 refuses the names, that direction gets the defaults; the gadget still comes up.

The file is per entity model, as the journal is. A slot with another model never takes these names.

## Computers and cached names

The descriptors keep the vendor and product. A rename changes strings only.

The device revision (`bcdDevice`) follows the release, so a computer reads the new release's descriptors afresh: 32 input channels from 4.0.4, where 4.0.3 had 34.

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
