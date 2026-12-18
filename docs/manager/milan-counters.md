# Reading the Milan counters

Every Milan device keeps standard counters.

A controller app reads them with the GET_COUNTERS command.

## Where to read them

| Counters | Controller app | On the board |
|---|---|---|
| Network interface: link and grandmaster | yes | no |
| Clock domain: lock | yes | `milan-dp`, field `clock_locked` |
| Stream inputs and outputs | yes | `milan-dp`, `milan_stream_input<k>` and `milan_stream_output<k>` lines |

Sources: [AECP status](../../milan-linux/AECP-STATUS.md), [milan-dp source](../../milan-linux/src/milan_dp.c#L270).

## Network interface and clock

| Counter | One-line meaning | Normal | Bad means | Call |
|---|---|---|---|---|
| `LINK_UP` | times the Ethernet link came up | equal to `LINK_DOWN`, or one more | grows often: cable or switch port flapping | network administrator |
| `LINK_DOWN` | times the link went down | stays still in service | grows: as above | network administrator |
| `GPTP_GM_CHANGED` | times the network changed grandmaster; the first one after boot, this device or another, is not counted | small, still in service | grows: the clock master is unstable | network administrator |
| `LOCKED` | times the media clock became locked | equal to `UNLOCKED`, or one more | | |
| `UNLOCKED` | times the media clock lost lock | still in service | grows: clock problems | developer |

A grandmaster lost and back adds 2 to `GPTP_GM_CHANGED`: the device is its own grandmaster meanwhile. That happens when the grandmaster's link is pulled, it reboots, or its gPTP stops.

A link flap while the device itself is the grandmaster adds nothing.

With the internal clock source the domain is always locked, the device making that clock itself: from the start `LOCKED` is `1` and `UNLOCKED` `0`.

Switching to a stream's clock that is already locked adds nothing. Switching to one not yet locked adds one `UNLOCKED`, then one `LOCKED` when it locks.

A clock-source stream that is disconnected for less than 5 s adds nothing: the clock holds over. Longer, it adds one `UNLOCKED`, and one `LOCKED` when it is back.

## Stream inputs

On the board, values print in this fixed order.

| Position | Counter | One-line meaning | Normal while streaming |
|---|---|---|---|
| 0 | `MEDIA_LOCKED` | the stream's clock became locked | one per connection, also after a re-patch to another talker |
| 1 | `MEDIA_UNLOCKED` | the stream's clock lost lock | still |
| 2 | `STREAM_INTERRUPTED` | the stream paused | still |
| 3 | `SEQ_NUM_MISMATCH` | packets missing or out of order | still |
| 4 | `MEDIA_RESET` | the sender restarted its media | still |
| 5 | `TIMESTAMP_UNCERTAIN` | the sender's time was unsure | still |
| 8 | `UNSUPPORTED_FORMAT` | packets in a format not accepted | `0` |
| 9 | `LATE_TIMESTAMP` | packets lost, arrived too late to be played | still |
| 10 | `EARLY_TIMESTAMP` | packets arrived far too early | still |
| 11 | `FRAMES_RX` | packets received | grows steadily |

Positions 6 and 7 are not used.

## Stream outputs

| Position | Counter | One-line meaning | Normal |
|---|---|---|---|
| 0 | `STREAM_START` | the output started sending | one per start |
| 1 | `STREAM_STOP` | the output stopped | one per stop |
| 2 | `MEDIA_RESET` | the media restarted | still |
| 3 | `TIMESTAMP_UNCERTAIN` | time was unsure when sending | still |
| 4 | `FRAMES_TX` | packets sent | grows steadily |

## Worked example

The line below is made up but realistic.

```text
milan_stream_input0=valid:f3f binds:1 1 0 0 2 0 0 0 0 0 0 0 384000
```

| Part | Value | Reading |
|---|---|---|
| `milan_stream_input0` | input 0 | the first 8-channel audio input |
| `binds:1` | one connection | connected once since start |
| position 0 | `1` | locked once: good |
| position 3 | `2` | two packets missing or reordered |
| position 11 | `384000` | 48 s of packets at 8000 per second |

Two mismatches in 48 s needs a second reading.

If the count keeps growing, call the network administrator first.

Input counters restart at each new connection.

## References

| Source |
|---|
| Milan v1.2 Table 5.13: network interface counters, cited in [the AECP tests](../../milan-linux/tests/aecp.py) |
| Milan v1.2 Tables 5.16 and 5.17: stream counters, cited in [`media.h`](../../milan-linux/src/media.h#L63) |
| Milan v1.2 5.4.2.25, IEEE 1722.1-2021 Table 7-154: lock counters, cited in [the flexPTP lock reset](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/stats.c#L62) |
| Milan v1.2 5.3.8.10 and Table 5.4: counter reset at binding, cited in [USB entity visibility](../usb-entity-visibility.md#protocol-references) |
| [AECP status](../../milan-linux/AECP-STATUS.md) |
| [milan-dp source](../../milan-linux/src/milan_dp.c#L270) |
