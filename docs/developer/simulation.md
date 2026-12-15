# Run the bridge without a board

Run `make sim` from the BSP root on a Linux host. The default exercise sends a 32-channel ramp through one bridge and checks the recording bit for bit.

These are native Linux processes in network namespaces. No QEMU or emulated AM62x is involved. On x86 the compiler builds x86 programs.

## First run

Install a C compiler, make, ALSA development headers, Python 3, iproute2 with tc, curl, tar and patch. The kernel must allow unprivileged user and network namespaces and veth pairs.

```sh
unshare -rn true
make sim
```

The [fetcher](../../milan-linux/tools/fetch-milan-fpga.sh) checks the pinned archives and applies the BSP patches. The native binaries land in `milan-linux/build`. First-run download and compilation take extra time.

The [loop runner](../../milan-linux/tests/run-netns-loop.sh) waits up to 30 seconds for lock and measures for 10 seconds. Allow about a minute on a prepared host.

```text
 private user and network namespace
 simulated USB host (+80 ppm) -> milan-mediad -> veth0 ==== veth1
           ^                         ^              |         |
           |                      shared state      |   tc returns tagged
           +---- recorded playout    |              |   frames only
                                 milan-ctrld        +---------+
```

The control daemon runs without a gPTP daemon here. Media falls back to the host’s `CLOCK_TAI`. No hardware timestamps or physical USB traffic enter the loop.

Read the first `[FAIL]` line before the final verdict. A clean run ends with `RESULT: PASS` from the ramp checker and `loop: PASS`. Inspect the command exit status too.

Expect four AAF inputs near 8000 packets per second each, CRF near 500 and stable lock. Sequence errors, jumps or corrupted samples need investigation.

A namespace permission error means setup failed. Missing qdiscs or filters can stop tc. On a busy host check scheduling stalls before interpreting an underrun. Save stdout and stderr together.

## Choose a scenario

Run from the root after `make sim`. Runners create private links and normally remove temporary recordings on exit.

| Command | What changes |
|---|---|
| `milan-linux/tests/run-netns-4x4.sh milan-linux/build 10` | Two bridges across veth. Four eight-channel streams and CRF, separate simulated USB clocks. Ten seconds of measurements plus setup. |
| `milan-linux/tests/run-netns-clock.sh milan-linux/build` | Controller and slow peer change the selected media clock. Inspect lock and source transitions. |
| `make -C milan-linux check-adp-ready` | Talker, Listener and controller on a private switch. Checks startup, late arrival, contention and flap. |
| `sh validation/pb2-tsn/test-prio-netns.sh` | Packet classification and modeled receive policy |
| `bash validation/pb2-tsn/test-avb-egress.sh` | gPTP packet priority, relay filters and queue counters |
| `sh validation/pb2-tsn/test-milan-napi.sh` | Queue and NAPI thread discovery and restoration on veth |
| `sudo unshare -nm python3 validation/control-relay/test_netns.py --output NEWDIR` | Separate Ethernet and USB network peers. Needs nft and root. Use a new directory and check `result.json` for an empty failures list. |

For broader coverage, follow the [host setup](offline-tests.md#preparing-the-two-external-trees) including generator submodules and retain Git history. Run `make -C milan-linux check`. Budget minutes, depending on scheduler load.

The [Makefile](../../milan-linux/Makefile) supplies each runner's arguments, model and helper binaries. Use these suffixes to find `run-netns-*.sh` in [tests](../../milan-linux/tests).

| Question | Runners and purpose |
|---|---|
| Can a controller see and configure the entity? | `run-netns.sh` exercises the peer. `adp`, `aecp`, `identify`, `inventory`, `entity-strings`, `cluster-names` cover discovery, descriptors, controls and names. |
| Does state survive changes? | `nvm`, `nvm-board`, `nvm-slow`, `model-change` exercise journals, recovery and model transitions. `wallclock` tests unavailable time status. |
| Are bindings and reservations correct? | `acmp-bind-probe`, `acmp-stall`, `maap-reprobe`, `maap-stall`, `srp`, `srp-unbound`, `srp-leaveall`, `srp-redeclare` exercise replacement, stalls and declarations. |
| What happens under load? | `aecp-storm`, `aecp-mrp-storm`, `softfab`, `backpressure` stress control ordering and queues. `shaper` checks software CBS configuration. |
| Is the media path healthy? | `talker`, `talker-stop`, `talker-ring`, `listener`, `rxfail`, `counters`, `medialock`, `clock`, `tu` cover transport, failures, timestamps and lock. |
| Did the samples arrive in order? | `loop`, `4x4`, `roundtrip`, `maps`, `usb-loopback`, `loopback-map` check returns and routing. `jack` and `jack-in` simulate the SK codec clocks. |

Additional targets cover [controller interoperability](../../milan-linux/tests/milan-compat/README.md), privileged `check-xdp` for veth steering and `check-milan-roundtrip` for shorter playout queues.

The [ifup fixture](../../validation/pb2-tsn/test-avb-ifup.sh) needs the patched host BusyBox. [Offline checks](offline-tests.md) cover the clock servo, startup scripts, driver models and gadget descriptors separately.

## What still needs hardware?

Use a board for PHC and CPTS timestamps, hardware CBS shaping, USB gadget enumeration and UAC2 feedback, McASP, analogue audio, real PHY and link behavior, boot and timing limits.

The loop allows a 50 ms presentation offset and a 20 ms playout queue. A successful host run cannot establish real-time performance on a board.
