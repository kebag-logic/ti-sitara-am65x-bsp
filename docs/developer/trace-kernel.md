# Trace kernel

A developer build of the PocketBeagle 2 kernel with the kernel tracers, for finding what holds a CPU of the media plane.

It is never a release: release kernels have no tracer.

## Build it

| Step | Command |
|---|---|
| Kernel | `PB2_KERNEL_TRACE=1 make kernel` |
| In the build container | `PB2_KERNEL_TRACE=1 tools/in-container.sh make kernel rootfs bundle` |

`PB2_KERNEL_TRACE=1` merges [`res/kl-pb2-trace.config`](../../res/kl-pb2-trace.config) after the board fragments ([`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh)).

Unset or `0` builds the release kernel; that build stops if its configuration has `CONFIG_FTRACE=y`.

## Tell it from a release

| Where | Trace kernel | Release |
|---|---|---|
| `uname -r` | `7.1.0-tdm8-pb2-rt-trace` | `7.1.0-tdm8-pb2-rt` |
| `/sys/kernel/tracing/available_tracers` | present | absent |
| `BUILD_ID` in `/etc/os-release` | `VERSION+COMMIT` of a developer branch | `VERSION+COMMIT` of the release commit |

The bundle carries the same `VERSION` and USB `bcdDevice` as its base ([Versioning](../versioning.md)); the commit in `BUILD_ID` and the kernel name tell them apart.

## What it has

| Item | Use |
|---|---|
| Event tracing | `sched`, `irq` (with `softirq_raise`, `softirq_entry`, `softirq_exit`), `timer`, `napi`, `net`, `rcu`, `workqueue`, `xdp` |
| Function and function graph tracers | patched in only while selected (`DYNAMIC_FTRACE`) |
| Snapshot buffer | a frozen copy of the ring buffer |
| Histogram triggers, synthetic events | latency histograms and triggers on them |
| `osnoise`, `timerlat` | what else a CPU runs, and a timer thread's wakeup latency per CPU |
| Stack traces | an event's kernel stack (`stacktrace` trigger) |

## What it leaves out, and why

| Item | Why |
|---|---|
| `irqsoff`, `preemptoff` tracers | they hook every interrupt and preemption toggle, a cost on `PREEMPT_RT` even with no tracer running |
| Uprobes, BPF on events | uprobes hook every mmap and fork; nothing here needs them |
| Wakeup, hardware-latency and stack tracers, syscall events | not needed for the hold search |

## Cost with no tracer running

| Item | Cost |
|---|---|
| Each kernel function | four NOP instructions, two before its entry and two at it; functions aligned to 8 bytes instead of 4 |
| Each tracepoint | a patched-out branch |
| Ring buffers | one page per CPU at boot; grown when tracing is first used or `buffer_size_kb` is written |

Measure it before reading a trace: a run with tracing off must give the release's skip and gap rates within run-to-run spread.

## Use it

[Tracing a talker skip](../../validation/pb2-tsn/trace-skip.md) freezes the trace when a talker skips a slot and names the work that held its CPU.

## References

| Source |
|---|
| [`res/kl-pb2-trace.config`](../../res/kl-pb2-trace.config) |
| [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh) |
| [Build-time environment](../build/config-map.md#build-time-environment) |
| [Versioning](../versioning.md) |
| [Tracing a talker skip](../../validation/pb2-tsn/trace-skip.md) |
