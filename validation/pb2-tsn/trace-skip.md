# Tracing a talker skip

What holds the talker's CPU for more than 100 us when a talker skips a slot, read from the kernel's own trace.

It needs the [trace kernel](../../docs/developer/trace-kernel.md), a developer build that is never released.

## The tools

| File | Runs on | Does |
|---|---|---|
| [`trace-skip-capture.sh`](trace-skip-capture.sh) | the host | builds the trigger, installs, starts and stops runs over ssh, fetches and analyses the saves |
| [`trace-skip.sh`](trace-skip.sh) | the board | sets up the ring buffers and events, runs the skip loop or timerlat, puts everything back |
| [`trace-skip-trigger.c`](trace-skip-trigger.c) | the board, CPU 0 | polls the talkers' skip counts (or late-PDU counts) every 10 ms, writes a marker and freezes the buffer on the first rise |
| [`trace-skip-analyze.py`](trace-skip-analyze.py) | the host | prints CPU 1's timeline before the skip and names the longest work that was not the talker |

`trace-skip-capture.sh -n` and `trace-skip.sh -n` print every command and tracefs write instead of doing it.

## What a save holds

| Item | Value | Set by |
|---|---|---|
| CPUs recorded | 0, 1 and 2 (`tracing_cpumask` 7) | `trace-skip.sh setup` |
| Ring buffer per CPU | 12 MiB on CPU 0, 24 MiB on CPU 1, 12 MiB on CPU 2, 64 KiB on CPU 3: 48 MiB in all | `BUF_KB_CPU0`, `BUF_KB_CPU1`, `BUF_KB_CPU2`, `BUF_KB_OTHER` |
| Clock | `mono`, the clock of the talkers' `late_last_ns` | `trace-skip.sh setup` |
| Events | `sched_switch`, `sched_wakeup`; `irq_handler_entry`/`exit`; `softirq_raise`/`entry`/`exit`; `ipi_entry`/`exit`; `hrtimer_expire_entry`/`exit`; `napi_poll`; `net_dev_xmit`; `workqueue_execute_start`/`end` | `trace-skip.sh` (`EVENTS`) |
| Freeze | at most one poll period (10 ms) plus CPU 0's scheduling after the skip count rises | [`trace-skip-trigger.c`](trace-skip-trigger.c) |
| Files | `skip-N.trace.gz` (the buffer as text), `skip-N.info` (the trigger's line), `skip-N.stats-cpuC` (each CPU's buffer statistics: `oldest event ts` gives the span kept) | `trace-skip.sh skips` |

The trigger runs at `SCHED_OTHER` on CPU 0, below every real-time thread; the board script runs there at nice 10 and compresses a save at nice 19.

## Before the runs

| Step | Command | Expect |
|---|---|---|
| Build the image | `PB2_KERNEL_TRACE=1 tools/in-container.sh make kernel rootfs bundle` | `uname -r` of the image: `7.1.0-tdm8-pb2-rt-trace` |
| Install | the bundle into the board's inactive slot, by its operator | the board boots the trace kernel |
| Build the trigger | `CC=BR_OUT/host/bin/aarch64-buildroot-linux-gnu-gcc trace-skip-capture.sh build` | `./trace-skip-trigger`, built against this checkout's `media.h` |
| Install the tools | `trace-skip-capture.sh BOARD install` | `md5sum` of both files on the board |
| Check | `trace-skip-capture.sh BOARD preflight` | the trace kernel; `MemAvailable` above 150 MiB; `tracing: off`; the talkers active and their `skipped` counts |

## The runs

Each run uses the same streams, load and host ramp as the check whose skips it explains; only the tracing differs.

| Run | Board setting | Command | Length |
|---|---|---|---|
| 0. Overhead, tracing off | as the check | none (`preflight` shows `tracing: off`) | 20 min; its skip and late-PDU rates must match the release kernel's within run-to-run spread |
| 1. Skips | as the check | `trace-skip-capture.sh BOARD skips 3 MAX_S` | until 3 saves or `MAX_S` |
| 2. Late PDUs | the class A TX NAPI thread back at the NAPI priority (`AVB_NAPI_A_TX_PRIO` empty) | `trace-skip-capture.sh BOARD skips 3 MAX_S late` | until 3 saves or `MAX_S`; each save is frozen on a talker's first late PDU |
| 3. timerlat, CPU 1 | as the check | `trace-skip-capture.sh BOARD timerlat MAX_S [PRIO]` | until the first latency above 125 us (thread) or 100 us (IRQ), or `MAX_S` |

- Run 3 adds a real-time thread on CPU 1 (FIFO 95 by default; `PRIO` 70 gives the talker's level), so it runs on its own, never during run 1 or 2.
- `trace-skip-capture.sh BOARD status` shows a run's progress; `teardown` stops it and puts tracing back as found.
- Run 2 has no skips: the talker preempts the class A TX NAPI thread, and what is late is that thread's push.
- Anchor run 2's analysis on that thread with `trace-skip-analyze.py --pid PID SAVE`. The thread's pid is on the `tx 3` line of `milan-napi eth0`, which `preflight` prints.

## Read a save

```sh
trace-skip-capture.sh BOARD fetch LOCAL_DIR
trace-skip-capture.sh analyze LOCAL_DIR      # one .txt next to each save
trace-skip-analyze.py LOCAL_DIR/trace-skip/skip-0.trace.gz --window-us 1000
```

| Output line | Meaning |
|---|---|
| `coverage:` | the span CPU 1's buffer kept; below 2 s, raise `BUF_KB_CPU1` |
| `skip:` (`hold:` with `--pid`) | the anchor: the thread's longest wait to run in the 200 ms before the marker, or a softirq (or other) item it ran itself, if longer |
| timeline | every CPU 1 event in the 500 us before the talker ran, t = 0 when it ran |
| work table | each item's time on the CPU (its own time, nested items subtracted), wall time, and span |
| `Longest non-talker work:` | the item with the most time on CPU 1 in the window, not the talker's own run and not idle |
| `In the hold` | what CPU 1 ran between the talker becoming runnable and running |

A softirq is charged to the thread that served it: on `PREEMPT_RT` a thread that re-enables bottom halves runs the pending softirq handlers itself, at its own priority.

## Limits

| Limit | Consequence |
|---|---|
| The trace adds events on every CPU 1 wakeup | run 0 bounds the change; a run with a different skip rate says so |
| The anchor is a scheduler wait, not the talker's own clock | `late_last_ns` in the marker (the talkers' clock) is printed for comparison |
| One save per freeze; the next arms after the save | skips while a save is written are counted but not traced |
| A full 48 MiB buffer is over a million events: up to about 20 MiB per save, compressed, and a minute or more to write | check the room in `OUT_DIR` (default `/data/trace-skip`) before a long run |

## References

| Source |
|---|
| [Trace kernel](../../docs/developer/trace-kernel.md) |
| [Talker skip](../../milan-linux/src/talker.c) |
| [The media status block](../../milan-linux/src/media.h) |
| [Validation kit README](README.md) |
