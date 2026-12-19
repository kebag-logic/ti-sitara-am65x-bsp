# Tools and logs

Each observability tool in the image, with its command.

## Overview

| Tool or log | Shows | Command | Needs DIAG | Source |
|---|---|---|---|---|
| `S95avb status` | interrupts, shaper, traffic order, link, gPTP, stack and a [log request](#request-a-daemon-log-snapshot) | `/etc/init.d/S95avb status` | no | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L240) |
| Boot state | where the AVB start is | `cat /run/avb.boot` | no | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L10) |
| udev events | each port reopen to admit | `udevadm monitor --kernel --property --subsystem-match=net` | no | [`81-avb-resume.rules`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/udev/rules.d/81-avb-resume.rules) |
| `milan-dp` | control-to-media handover, stream state, counters | `milan-dp` | no | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L179) |
| `milan-dp -g` | gPTP status block | `milan-dp -g` | no | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L52) |
| `flexptpd-status` | the same block, flexPTP's names | `flexptpd-status flexptpd.eth0` | no | [flexptpd README](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/README.md#the-status-block) |
| flexptpd log | lock changes, grandmaster changes | `tail -f /var/log/flexptpd.log` | no | [`AVB_GPTP_LOG`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L24), [`flexptpd.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/flexptpd.conf) |
| `milan-gptp-watch` | PHC offset judged from the wire | `milan-gptp-watch -i eth0` | no | [`gptp_watch.c`](../../milan-linux/src/gptp_watch.c#L246) |
| syslog | `S95avb` refusals and stops | `grep S95avb /var/log/messages` | no | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L377) |
| Slot verdict | `good`, `unhealthy` or `uncommitted` | `cat /run/bootgood` | no | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |
| `avb-trace.sh` | persistent record across reboots | `tail -f /var/lib/avb-trace/trace.log` | yes | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| Media diagnostics | `MEDIA_DIAG` rows, `DIAG_CLOCK` | `milan-dp` | yes | [Media diagnostics](../media-diagnostics.md) |
| UAC2 completions (developer kernel) | USB request errors | `cat /sys/kernel/debug/uac2-card*/completions` | yes | [Media diagnostics](../media-diagnostics.md) |
| `milan-obs` | outside view of the A53 cores | `milan-obs summary`, `milan-obs dump` | yes | [milan-obs README](../../milan-obs/README.md) |

## Request a daemon log snapshot

Both commands send SIGUSR1 through [milan-bridge.sh](../../milan-linux/scripts/milan-bridge.sh) to request syslog output. Choose one once per incident. Skip both during passive monitoring.

| Board command | Example output | Normal | Investigate |
|---|---|---|---|
| `milan-bridge.sh status` | `milan-mediad: running` | Both daemons running. Requests a syslog snapshot from each via SIGUSR1. | `milan-ctrld: not running` or missing media process. |
| `/etc/init.d/S95avb status` | `--- gPTP ---` | Admitted link, time service and stack present. Includes the bridge request. | Missing port or stopped service. Check the first failed section. |

## Boot state: `/run/avb.boot`

| Value | Meaning | Written by |
|---|---|---|
| `deferred` | eth0 waits for its ifup | [`S05avb-link`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S05avb-link) |
| `prepared` | queues, classifiers and PHY policy set; training | [`S95avb prepare-boot`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L157) |
| `admitted` | the port admitted before the stack started | [`S07avb-early`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S07avb-early) |
| `starting`, `started` | early stack start in progress, done | [`S07avb-early`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S07avb-early) |
| `ifup`, `manual-ifup` | an ifup stanza owns the port | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L288) |
| `failed` | a step failed; see the boot log | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L157) |
| file absent | `S95avb start` completed | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L10) |

Beside it, `/run/avb.stopped` marks a deliberate `S95avb stop`.

`/run/avb.admit` is the admission lock.

## udev: `AVB_OPEN_ID` events

The patched driver raises a `change` event on each held reopen.

The rule runs `S95avb resume-port` for it.

```text
KERNEL[512.034] change   /devices/platform/bus@f0000/8000000.ethernet/net/eth0 (net)
ACTION=change
SUBSYSTEM=net
AVB_OPEN_ID=7
```

Values are made up. Each reopen raises the ID by one.

Sources: [kernel patch 0037](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L312) and [the udev rule](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/udev/rules.d/81-avb-resume.rules).

## `milan-dp`: the media handover

| Field | Meaning | Source |
|---|---|---|
| `link_up`, `gm_id` | what `milan-ctrld` told the media plane | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L99) |
| `source<k>=`, `sink<k>=` | each stream's ID, address, VLAN, state | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L99) |
| `clock_source`, `clock_locked` | the media clock and its lock | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L179) |
| `talker_*`, `listener_*`, `crf_*` | stream health counters | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L179) |
| `talker_late_worst_ns`, `_late_worst_wake_ns`, `_late_last_ns` | with diagnostics on: the worst send delay since start, that slot's late wake, the time of the last late slot | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L191) |
| `milan_stream_input<k>=` | counters as GET_COUNTERS serves them | [Milan counters](../manager/milan-counters.md) |

## `milan-dp -g` and `flexptpd-status`

| `milan-dp -g` | `flexptpd-status` | Meaning |
|---|---|---|
| `port_state` | `portState` | `SLAVE`, `MASTER`, `DISABLED` and others |
| `as_capable` | `asCapable` | the neighbour runs gPTP |
| `locked` | `locked` | filtered absolute error under 100 ns, with a grandmaster |
| `gm_identity` | `gmIdentity` | the grandmaster's clock identity |
| `gm_changes` | `gmChanges` | grandmaster changes since start |
| `time_error_ns` | `timeError_ns` | the last measured error |
| `sync_timeouts` | `syncTimeouts` | Syncs not received in time |
| (none) | `steps` | clock steps since start |

Sources: [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L52), [`flexptpd_status.c`](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/flexptpd_status.c#L58), [lock limit](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/ptp_defs.h#L144).

## `avb-trace.sh`: the persistent record

Each line holds the uptime, a kind and the text.

| Kind | Records | Source |
|---|---|---|
| `gptp` | each change of port state, lock, grandmaster, steps | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L184) |
| `wait` | a daemon thread runnable but not run for over 20 ms | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| `probe` | worst `cyclictest` wake latency per 10 s | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| `daemon` | a daemon's PID change: restart or stop | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| `log` | syslog and flexptpd lines | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| `clock` | the wall clock at each flush | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| `obs` | the observer summary and saved recordings | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |

Lines are flushed every 5 s to `/var/lib/avb-trace/trace.log`.

A reboot loses at most the last 5 s.

See [Debug audio](audio-debug.md) for examples and fault isolation.

## Saved state

`milan-ctrld` keeps bindings in a journal on the data partition.

Sources: [the journal setting](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L91) and [saved state](../../milan-linux/README.md#saved-state-13).

## References

| Source |
|---|
| [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L240) |
| [`avb-trace.sh` header](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| [milan-dp source](../../milan-linux/src/milan_dp.c#L179) |
| [flexptpd README: the status block](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/README.md#the-status-block) |
| [kernel patch 0037: open IDs and events](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L312) |
| [Runtime diagnostics](../runtime-diagnostics.md) |
| [USB discontinuity diagnostics](../media-diagnostics.md) |
| [milan-obs README](../../milan-obs/README.md) |
