# Runtime diagnostics

Diagnostics are off by default. Run `avb-diag on` and reboot to enable them. Run `avb-diag off` and reboot to restore release operation.

The helper writes `DIAG=1` or `DIAG=0` to `etc/avb/diag.env` on the persistent partition. A missing file selects release operation. The setting persists across reboots and slot updates.

For qualification, run `validation/pb2-tsn/with-board-diagnostics.sh HOST COMMAND [ARG ...]` while holding exclusive access. It waits for a new healthy boot before running the command, then restores release operation.

| Component | Work enabled for qualification |
| --- | --- |
| Boot scripts | Record start and completion times in the boot event log. |
| AVB trace | Run cyclic scheduling probes, sample scheduler delay (developer kernel) and blocked threads, follow logs, persist summaries and frozen observer captures. |
| Outside observer | Load the PRU and M4F recorder through remoteproc and start the per-core context-switch publisher (developer kernel). |
| Media daemon | Record AAF and CRF receive histories, timestamp discontinuities, tag playout frames, and report queue and timing measurements. |
| USB audio | Allocate completion-error tables at bind and publish timestamped results through debugfs (developer kernel). |
| Controller | Collect saved-state and binding-write timings and report shutdown phases. |
| Time synchronization | Apply the configured diagnostic logging settings. |

A developer kernel is built with [`KL_DEVELOPER=1`](build/config-map.md#kernel-configuration). A release kernel has no perf events, debugfs or `schedstat`, so it leaves those probes out.

Protocol counters, presentation timestamps, servo inputs, retries, admission checks, the watchdog and boot health checks run in both modes.

The image contains no dashboard server, reverse proxy, or standalone metrics exporter. 