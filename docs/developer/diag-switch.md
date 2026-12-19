# The DIAG switch

One persistent setting turns qualification diagnostics on.

Release images ship with it off.

## Commands

Schedule an interruption. Record the initial setting. The setters are silent on success. Check after reboot, then restore and verify the original mode after the trial.

| Task | Command | Source |
|---|---|---|
| Read the setting | `avb-diag enabled && echo on \|\| echo off` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| Turn it on | `avb-diag on && reboot` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| Turn it off | `avb-diag off && reboot` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| Run one command with it on | `validation/pb2-tsn/with-board-diagnostics.sh HOST COMMAND` | [Runtime diagnostics](../runtime-diagnostics.md) |

Consumers read it at startup; reboot after a change.

## Where it lives

| Item | Value | Source |
|---|---|---|
| File | `etc/avb/diag.env` on the persistent partition, holding `DIAG=1` or `DIAG=0` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| Missing file | release operation, diagnostics off | [Runtime diagnostics](../runtime-diagnostics.md) |
| Override for tests | `AVB_DIAG_FILE` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| Survives | reboots and slot updates | [Runtime diagnostics](../runtime-diagnostics.md) |

It survives updates; turn it off before shipping.

## What it turns on, and what it costs

| Component | Turned on | Cost | Source |
|---|---|---|---|
| Boot scripts | start and end times in the boot event log | a few log lines | [Runtime diagnostics](../runtime-diagnostics.md) |
| `avb-trace.sh` | the persistent trace record | nice 19, idle I/O; two files of at most 4096 KiB | [`avb-trace.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| `milan-obs` | PRU and M4F observer (rcS loads the M4F's remoteproc driver), per-core task publisher (developer kernel only) | PRU and M4F cores; a publisher on CPU 0 | [milan-obs README](../../milan-obs/README.md) |
| `milan-mediad` | AAF and CRF receive histories, `MEDIA_DIAG` rows | 32 KiB of ring tags | [Media diagnostics](../media-diagnostics.md) |
| UAC2 gadget | completion-error tables in debugfs (developer kernel only) | about 192 KiB | [Media diagnostics](../media-diagnostics.md) |
| `milan-ctrld` | saved-state and binding timings | log lines | [Runtime diagnostics](../runtime-diagnostics.md) |

A developer kernel is built with [`KL_DEVELOPER=1`](../build/config-map.md#kernel-configuration). A release kernel has no perf events, debugfs or `schedstat`: `avb-trace.sh` then records no scheduler delays.

Protocol counters, servos and admission checks run in both modes.

See [Runtime diagnostics](../runtime-diagnostics.md).

## Safe use

| Do | Why |
|---|---|
| Turn it on only for a qualification run | it adds load and writes to the card |
| Check `avb-diag enabled` before a release test | release tests measure the release mode |
| Restore the initial mode and reboot after a change | the setting outlives slot updates |

## References

| Source |
|---|
| [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| [`avb-trace.sh` header](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh#L6) |
| [Runtime diagnostics](../runtime-diagnostics.md) |
| [USB discontinuity diagnostics](../media-diagnostics.md) |
| [milan-obs README](../../milan-obs/README.md) |
