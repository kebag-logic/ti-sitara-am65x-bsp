# PocketBeagle 2 host and board checks

Start with [audio debugging](../../docs/developer/audio-debug.md), [traffic priority](../../docs/traffic-priority.md) or the [USB ramp procedure](USB-SOAK.md). Use a bench board for load generators.

## Samples

Run from the repository root. [selftest.sh](selftest.sh) gives the exact arguments and expected exit status for each fixture in [samples](samples).

| Command | What it checks |
|---|---|
| `sh validation/pb2-tsn/selftest.sh --skip-v13` | Host models, board startup scripts, network policy, parser success and failure cases |
| `sh validation/pb2-tsn/selftest.sh` | Includes a generated ten-minute ramp with known defects |
| `sh validation/pb2-tsn/test-cushion.sh` | Talker buffering across simulated host gaps at the configured `AVB_TALKER_LEVEL` |
| `python3 validation/pb2-tsn/test-cpsw-prio-default.py KERNEL_DIR` | Default CPSW classifier with a register stub. Use the patched kernel tree. |
| `python3 validation/pb2-tsn/test-avb-policy.py KERNEL_DIR NEWDIR` | Admission and address table behavior against a patched kernel, writing into a new directory |

[Offline tests](../../docs/developer/offline-tests.md) cover the full branch. The [CI script](../../tools/local-ci.sh) lists additional driver and relay checks.

## On the board

Copy the needed scripts to a scratch directory. Keep [check-prio.sh](check-prio.sh) and [check-q8-regs.awk](check-q8-regs.awk) together there. Run from that directory with the matching signal or traffic present. Read the usage header for thresholds and dependencies.

| Command | Inspect |
|---|---|
| `sh check-rt.sh` | Scheduling latency under load. Allow an hour at the default duration. |
| `sh check-gptp.sh --role slave --window 600` | Follower state, then ten minutes of wire offsets, with an external grandmaster. Without `--window` it checks the state only. |
| `sh check-prio.sh --expect-class-a` | Traffic classes, the class A shaper, queue counters and steering while class A streams run |
| `sh check-usbnet.sh` | Placement of the USB network receive thread |

For packet analysis, use [aaf-analyze.py](aaf-analyze.py) with a capture that preserves VLAN tags. For latency use [latency-peer.py](latency-peer.py) with synchronized hardware receive timestamps.

Keep captures, logs and device identities private.
