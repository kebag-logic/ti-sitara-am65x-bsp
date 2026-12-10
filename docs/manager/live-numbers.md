# The board's live numbers

Six numbers tell you if a board is healthy.

Commands run on the board, logged in as root.

## At a glance

| Number | One-line meaning | Where to read | Normal | Bad means | Call |
|---|---|---|---|---|---|
| Entity visible time | seconds from power-on until a controller app lists the board | controller app and a stopwatch | under 20 s; 10.6 s median in release tests | over 20 s or never: boot or cabling problem | integrator, then network administrator |
| gPTP lock | `1` when the board's clock follows the network clock | `milan-dp -g`, field `locked` | `1` about 14 s after the link comes up | `0` for minutes: no usable grandmaster | network administrator |
| Time error | distance to the grandmaster's clock, in ns | `milan-dp -g`, field `time_error_ns` | between -100 and 100 | hundreds, steadily | developer |
| Audio health | stream counters that should stay still | `milan-dp`, fields below | counts do not grow | a count grows during playback | developer |
| CPU load | how busy the four processor cores are | `htop` | 65 to 67 % mean in the release load test | near 100 % for minutes | developer |
| usb0 traffic | bytes over the USB control link | `ip -s link show usb0` | far below 50 Mbit/s | near 50 Mbit/s: usb0 used for bulk data | integrator |

Sources: [release v3.96.39](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39), [milan-dp source](../../milan-linux/src/milan_dp.c), [usb0 cap](../integrator/invariants.md).

## gPTP: worked example

Run `milan-dp -g`.

The values below are made up but realistic.

```text
port_state=SLAVE
link_up=1
as_capable=1
gm_present=1
locked=1
gm_identity=0200aafffe000001
gm_changes=1
time_error_ns=-23
sync_timeouts=0
announce_timeouts=0
```

| Field | Meaning | This example |
|---|---|---|
| `port_state` | `SLAVE`: following a grandmaster | good |
| `link_up`, `as_capable` | the cable works; the neighbour speaks gPTP | good |
| `locked` | `1`: within 100 ns after filtering | good |
| `gm_identity` | which device is the grandmaster | note it; it should not change often |
| `gm_changes` | how many times the grandmaster changed | `1` since start: good |
| `time_error_ns` | the current distance, signed | 23 ns: good |
| `sync_timeouts`, `announce_timeouts` | missed time messages | `0`: good |

After every grandmaster change, `locked` drops to `0` first.

It returns to `1` once the clock settles.

See [finding 5](../findings/05-lock-across-gm-change.md).

## Audio health: worked example

Run `milan-dp` and look at these lines.

```text
listener_locked=1
listener_seq_mismatch=0
listener_stream_interrupted=0
listener_underruns=0
talker_locked=1
talker_underruns=0
crf_locked=1
```

| Field | Meaning | Normal |
|---|---|---|
| `listener_locked`, `talker_locked`, `crf_locked` | the stream follows its media clock | `1` while streaming |
| `listener_seq_mismatch` | packets missing or out of order | does not grow |
| `listener_stream_interrupted` | the incoming stream paused | does not grow |
| `listener_underruns`, `talker_underruns` | audio arrived too late to play | does not grow |
| `talker_late`, `talker_late_worst_ns` | with diagnostics on: slots sent over 50 us late, and the worst delay since start, in ns | does not grow; worst under 50 000 |

Streams 1 to 3 use `listener1_`, `listener2_`, `listener3_` prefixes.

Read the numbers twice, a minute apart.

A count that grows during playback is the signal.

## usb0 traffic: worked example

Run `ip -s link show usb0` twice, 10 s apart.

| Reading | RX bytes | TX bytes |
|---|---|---|
| first | 1 200 000 | 900 000 |
| 10 s later | 1 450 000 | 1 100 000 |
| difference | 250 000 | 200 000 |
| rate | 0.2 Mbit/s | 0.16 Mbit/s |

Rate: the byte difference times 8, over 10 s.

Both are far below the 50 Mbit/s cap: normal.

## References

| Source |
|---|
| [milan-dp source: gPTP fields](../../milan-linux/src/milan_dp.c#L52) |
| [milan-dp source: stream fields](../../milan-linux/src/milan_dp.c#L179) |
| [flexPTP lock limit, 100 ns](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/ptp_defs.h#L144) |
| [Lock rule after a grandmaster change, flexPTP](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/stats.c#L62) |
| [NCM bandwidth cap, patch 0004](../../res/tdm8-pb2/ncm-patches/0004-usb-gadget-ncm-pace-bulk-requests.patch) |
| [Release v3.96.39 page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39): boot times, CPU, known issues |
| IEEE 802.1AS-2011 10.2.3 and 10.2.12: grandmaster and slave synchronization, cited in the flexPTP lock reset |
