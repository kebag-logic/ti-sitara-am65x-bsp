# CPU frequency: fixed at 1.4 GHz

Both boards hold one fixed CPU speed.

No power steering: the same performance all the time.

## What is fixed

From 4.0.4, both boards run their four Cortex-A53 cores at one fixed 1.4 GHz.

The speed holds from the first boot step to power-off.

The owner set this rule on 2026-12-15.

The owner rules live in [invariants](invariants.md).

| Board | Before 4.0.4 | From 4.0.4 |
|---|---|---|
| PocketBeagle 2 | 1.25 GHz | 1.4 GHz |
| SK-AM62B-P1 | 1.4 GHz | 1.4 GHz |

The PocketBeagle 2 mainline device tree stops at 1.25 GHz.

The SK-AM62B-P1 already ran at 1.4 GHz.

Both boards now run at 1.4 GHz.

## Why the clock is fixed

Real-time work runs on these four cores:

- the USB audio service, every 125 us
- the AAF talkers, 8000 frames per second per stream
- the gPTP servo

A frequency change moves every service time.

Each change takes time itself: the OPP table gives 6 ms clock latency.

Audio and gPTP timing are measured at one fixed clock.

The timing holds only at that clock.

## How it is enforced

Four layers enforce the fixed clock.

| Layer | File | Check |
|---|---|---|
| Kernel | [kl-pb2-am62.config](../../res/kl-pb2-am62.config) | The build stops on a wrong symbol: `config_require_cpu_lock` in [board-build.sh](../../scripts/lib/board-build.sh) |
| Device tree | [k3-am62-pocketbeagle2-opp1400.dtsi](../../res/tdm8-pb2/k3-am62-pocketbeagle2-opp1400.dtsi) | [check-cpu-dtb.sh](../../res/tdm8-pb2/check-cpu-dtb.sh) refuses a wrong tree |
| Boot | [S01cpu-lock](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S01cpu-lock) runs [cpu-lock.sh](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/cpu-lock.sh) | The kernel log gets `cpu-lock: PASS` or `cpu-lock: FAIL` |
| Data path | `cpu-lock.sh` sets `power/control = on` on each device | `cpu-lock.sh check` and [board-cpu-check.sh](../../validation/pb2-tsn/board-cpu-check.sh) verify it |

### Kernel

Only the performance governor is built.

No other governor can be chosen.

There is no cpuidle.

An idle core waits in WFI and nothing deeper.

A deeper state would cost a wake-up latency the 125 us USB service cannot absorb.

cpufreq and thermal statistics are on.

The build stops if one of these symbols is wrong.

### Device tree

The 1.4 GHz operating point is `opp-1400000000`.

The SK-AM62B-P1 has it from mainline.

The PocketBeagle 2 gets the same point from the dtsi above.

It needs speed grade T silicon and VDD_CORE fixed at 0.85 V.

Both boards have both.

`check-cpu-dtb.sh` refuses a built tree without the operating point.

It also refuses VDD_CORE not fixed at 0.85 V.

### Boot

The first rcS step, `S01cpu-lock`, runs `cpu-lock.sh pin`.

It sets `scaling_min_freq = scaling_max_freq = 1400000 kHz` on every CPU.

Then it checks the setting.

It writes `cpu-lock: PASS` or `cpu-lock: FAIL <reason>` to the kernel log.

A FAIL does not stop the boot.

Nothing else in the root file system writes cpufreq settings.

### Data path

Runtime power management stays on: `power/control = on`.

It covers the Ethernet switch (CPSW and its time stamping).

It covers McASP, the USB controllers and the DMA engines.

None of them powers down between uses.

## Thermal protection

Thermal protection stays as the last resort.

The AM625 has two thermal trips.

| Trip | Temperature | Action |
|---|---|---|
| passive | 95 C | The kernel's step_wise governor lowers the CPU clock to cool the chip |
| critical | 105 C | The board shuts down |

The lower operating points stay in the table only for this protection.

## Reading a throttle FAIL

A throttle is a FAIL.

The board check counts every throttle since boot.

Any throttle means the chip reached 95 C.

The chip then ran slower than 1.4 GHz.

The real-time margins no longer held during it.

Audio glitches or gPTP errors are possible during a throttle.

The cause is cooling: enclosure, airflow, ambient temperature.

Never disable the thermal protection to hide a throttle.

## Temperature margin

The board check prints each thermal zone's temperature.

It prints the margin to the 95 C trip.

It prints a WARN at 85 C or more.

That is 10 C or less of margin.

A soak logs the maximum temperature.

Keep the worst-case maximum below 85 C.

Do this at the highest ambient temperature the installation sees.

## Board check

On the board, run:

```text
cpu-lock.sh check
```

Exit 0 means PASS.

The last line reads `RESULT: PASS` or `RESULT: FAIL`.

From the bench, run [board-cpu-check.sh](../../validation/pb2-tsn/board-cpu-check.sh) over ssh into the bridge:

```text
ssh bridge 'sh -s' < validation/pb2-tsn/board-cpu-check.sh
```

It also checks the boot's verdict, the kernel log and that the booted tree has `opp-1400000000`.

During a soak, watch the board for two hours:

```text
cpu-lock.sh watch --interval 10 --count 720
```

That samples every 10 s for 2 h.

It ends with the maximum temperature and the check.

For the soak routine, see [USB-SOAK.md](../../validation/pb2-tsn/USB-SOAK.md).

The check verifies all of this:

- the governor is `performance`, and no other governor is offered
- current, minimum and maximum frequency 1400000 kHz on every CPU
- no cpufreq transition, no time below 1.4 GHz since the boot pin
- no idle state beyond WFI
- each cooling device at state 0, and never moved since boot
- each thermal zone enabled with a passive trip
- the data path's runtime power management is on

## Stock fallback boot entry

The PocketBeagle 2 has a stock fallback boot entry.

Its label is `notdm8`, and it uses the mainline device tree.

That entry runs at 1.25 GHz.

Its boot pin reports FAIL.

That is expected.

The entry is for recovery only.

## Cost

The cores never slow down when idle.

So the board draws more power and runs warmer than with frequency scaling.

VDD_CORE is unchanged on both boards, fixed at 0.85 V.

Only the clock rises: 1.25 to 1.4 GHz on the PocketBeagle 2.

## References

| Source |
|---|
| [Kernel configuration](../../res/kl-pb2-am62.config) |
| [Build gate: config_require_cpu_lock](../../scripts/lib/board-build.sh) |
| [Operating point dtsi for the PocketBeagle 2](../../res/tdm8-pb2/k3-am62-pocketbeagle2-opp1400.dtsi) |
| [Device tree check](../../res/tdm8-pb2/check-cpu-dtb.sh) |
| [Boot script S01cpu-lock](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S01cpu-lock) |
| [cpu-lock.sh](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/cpu-lock.sh) |
| [Board check](../../validation/pb2-tsn/board-cpu-check.sh) |
| [USB soak](../../validation/pb2-tsn/USB-SOAK.md) |
| [Owner invariants](invariants.md) |