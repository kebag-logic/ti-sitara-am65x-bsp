# Reproducing the classic issues

Four sequences broke the stack before 3.96.39. Each recipe replays one on a bench board.

Run them from the serial console or USB network. Both stay up while `eth0` restarts.

## Before you start

| Step | Command | Why |
|---|---|---|
| Turn diagnostics on | `avb-diag on && reboot` | the trace keeps every change across reboots |
| Follow the trace | `tail -f /var/lib/avb-trace/trace.log` | one line per gPTP or daemon change |
| Note the start state | `milan-dp -g` | `locked=1` and `gm_changes` before the test |

See [The DIAG switch](diag-switch.md) and [Tools and logs](tools.md).

## The four sequences

| Issue | Trigger | Good result | Finding |
|---|---|---|---|
| Cable link flap | unplug the cable, wait 10 s, plug it back | lock returns; the entity is announced | [ADP at link-up](../findings/02-adp-at-link-up.md) |
| Software link restart | `ip link set eth0 down; sleep 2; ip link set eth0 up` | the port is admitted again | [Link restart](../findings/01-link-restart-admission.md) |
| Grandmaster change | make another grandmaster win on the test peer | `locked` drops, then returns | [Lock across a grandmaster change](../findings/05-lock-across-gm-change.md) |
| Rapid reopen | five down and up pairs, no pause | the AVB services keep running | [Rapid reopen](../findings/04-rapid-reopen.md) |

## Link flap and software restart

![Link-up order](../diagrams/link-up.svg)

*Figure 1: the order of events after port up.*

The gate holds the port until `S95avb` admits it. Carrier follows, then gPTP and the announcements.

| Check | Command | Good reading |
|---|---|---|
| The reopen was seen | `udevadm monitor --kernel --property --subsystem-match=net` | one `AVB_OPEN_ID` per reopen |
| The port is admitted | `/usr/sbin/avb-shaper.sh admitted; echo $?` | `0` |
| gPTP is back | `milan-dp -g` | `port_state=SLAVE`, then `locked=1` |
| Nothing was refused | `grep S95avb /var/log/messages` | no `port taken down` line |

The release reports these software restart times:

| Measure | Value |
|---|---|
| gPTP lock after port up | 13.7 to 14.2 s |
| Restarts that recovered | 25 of 25 |

The entity announces itself within 4 s of the carrier's return (Milan v1.2 5.6.3.5.3).

## Grandmaster change

![Lock across a grandmaster change](../diagrams/gm-change-lock.svg)

*Figure 2: the lock ends, then returns once settled.*

Change the grandmaster on the test peer. Lowering its priority1 below the current one is enough.

| Check | Command | Good reading |
|---|---|---|
| The change was seen | `milan-dp -g` | `gm_changes` up by one; new `gm_identity` |
| The lock ended | `grep ' gptp ' /var/lib/avb-trace/trace.log` | `locked 1 -> 0` at the change |
| The lock returned | the same trace | `locked 0 -> 1` a few seconds later |

The unit test replays this offline. See [Offline tests](offline-tests.md).

## Rapid reopen

![Rapid reopen](../diagrams/f04-rapid-reopen.svg)

*Figure 3: only the newest reopen is admitted.*

```sh
for i in 1 2 3 4 5; do ip link set eth0 down; ip link set eth0 up; done
```

| Check | Command | Good reading |
|---|---|---|
| The services survived | `grep ' daemon ' /var/lib/avb-trace/trace.log` | no new line |
| The last open is admitted | `/usr/sbin/avb-shaper.sh admitted; echo $?` | `0` |
| The stack is complete | `/etc/init.d/S95avb status` | the same output as before the test |

The offline burst test replays this sequence with faked tools.

## References

| Source |
|---|
| [S95avb: resume-port and the open check](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L326) |
| [S95avb: the refusal message](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L377) |
| [The udev rule](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/udev/rules.d/81-avb-resume.rules) |
| [Kernel patch 0037: the open ID event](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L312) |
| [flexPTP: the lock ends with the grandmaster](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/stats.c#L62) |
| [The burst test](../../validation/pb2-tsn/test-avb-resume-burst.sh) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Latest release: measured recovery times](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest) |
| [Findings index](../findings/README.md) |
