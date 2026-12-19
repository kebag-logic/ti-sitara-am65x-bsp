# milan-obs: outside observer for the PocketBeagle 2's A53s

The A53 cores are watched from outside, by other cores on the SoC:

- PRU0 samples each A53's pending timer and IPI interrupts at the GIC.
- PRU1 samples the USB path (the DWC3 event backlog and its interrupt) and McASP0.
- The M4F puts both PRUs' records on Linux's clock (GTC = CNTVCT_EL0). It keeps a 32768-record flight recorder that freezes on a trigger and keeps running through a Linux stall.

Everything is loaded through remoteproc. There is no kernel driver and no boot change. With DIAG on, rcS loads the M4F's remoteproc driver; udev leaves it out (`/etc/modprobe.d/milan-m4f.conf`), so a release boot does not try to load an M4F firmware. `start` leaves out a PRU1 channel whose device is runtime-suspended, or could suspend (`control=auto`) unless `--allow-auto` is given, and the timer channels unless the arch timer is PPI 30.

The observer and its per-core task publisher start in qualification mode. The publisher runs on CPU 0 by default and needs a `KL_DEVELOPER=1` kernel, as a release kernel has no perf events. [Runtime diagnostics](../docs/runtime-diagnostics.md)

| path | what |
|---|---|
| `include/milan_obs.h` | the shared-memory ABI (region layout, PRU and M4F command blocks, records) |
| `fw/pru/obs_pru.S` | PRU sampler, one source for both PRUs (`--defsym PRU_ID=0/1`), GNU as for pru-elf |
| `fw/m4f/collect.c` | the collector: drains the rings, converts time, runs the recorder and the triggers. Portable and host-tested. |
| `fw/m4f/obs_m4f.c` | the M4F's hardware shell (RAT, GTC, fault record, paced loop) |
| `tools/` | `milan-obs`: start/stop, summary, dump, trigger, rearm, cpustated, tasks, channels |
| `dts/` | optional overlay that gives the 2 MiB region its own reserved-memory node; not applied |
| `init/` | `S97milan-obs` and its defaults |
| `tests/` | host tests (`make test`); `tests/board/` holds on-board measurement helpers (load, echo, MMIO latency, A/B comparison, block order), not installed |

Build and test:

```
make O=build fw tools PRU_PREFIX=pru-elf- M4_PREFIX=arm-none-eabi- CC=<target cc>
make O=build test        # collector (ASan/UBSan), start guards, region readers, ABI offsets vs
                         # the PRU source, mem*() list, A/B comparison, block order, overlay, init
```

In the BSP this is built by `br2-external/package/milan-obs` (`BR2_PACKAGE_MILAN_OBS`). That package also builds the `host-pru-binutils` host package and uses Buildroot's `host-arm-gnu-toolchain`.

Reading it:
- `milan-obs summary` prints per-channel run statistics (count, max, mean, p99/p999 bounds) and the ring and recorder health. `drops`, `anchor_lost`, `unsynced`, `missed` and the M4F `faults` are all 0 on a healthy run.
- `milan-obs dump` prints the recorder around the last trigger, with the task snapshot of every core and the stints logged in that window. The trigger time is on CLOCK_MONOTONIC_RAW.
- `avb-trace` with the `obs` kind does both: it writes the summary periodically and saves a frozen recorder (one save a minute at most; the rest are re-armed and counted).
