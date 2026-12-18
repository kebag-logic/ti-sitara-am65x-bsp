# CPU frequency: fixed at 1.4 GHz

Both boards hold one fixed CPU speed.

No power steering: the same performance all the time.

## What is fixed

From 4.0.4, both boards run their four Cortex-A53 cores at one fixed 1.4 GHz.

The fixed speed starts at the boot pin, the first rcS step, and holds to power-off.

Before it, the boot loader and the kernel run at the boot clock, 1.25 GHz on the PocketBeagle 2.

cpufreq then switches once to 1.4 GHz, before user space starts.

So `stats/total_trans` already reads 1 at the pin: that switch, not a throttle.

The pin keeps that count, and any change after it is a FAIL.

This is a requirement, with two exceptions only.

The thermal protection may lower the clock as a last resort, and any such throttle is a FAIL.

The stock fallback boot entry runs slower, for recovery only.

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

The PocketBeagle 2 tree fixes VDD_CORE at 0.85 V.

The SK-AM62B-P1 tree does not describe VDD_CORE: its PMIC sets the voltage.

So for the SK the build checks only a VDD_CORE the tree describes.

The SK's 0.85 V rests on its PMIC defaults, as in every release before.

On other silicon grades the 1.4 GHz point is not offered.

Grade S tops at 1 GHz, grade K at 800 MHz, and the boot pin then reports FAIL.

`check-cpu-dtb.sh` refuses a built tree without the operating point.

It also refuses VDD_CORE not fixed at 0.85 V.

It also refuses a tree without the lower operating points.

It also refuses a thermal zone without its 95 C passive trip mapped to all four cores, with room to cool.

### Boot

The first rcS step, `S01cpu-lock`, runs `cpu-lock.sh pin`.

It sets `scaling_min_freq = scaling_max_freq = 1400000 kHz` on every CPU.

Then it checks the setting.

It writes `cpu-lock: PASS` or `cpu-lock: FAIL <reason>` to the kernel log.

It writes its verdict to `/run/cpu-lock/verdict` and keeps the boot's counters in `/run/cpu-lock/boot`.

A verdict it cannot write is a FAIL in the kernel log.

A FAIL does not stop the boot.

Nothing else in the root file system writes cpufreq settings.

### Data path

Runtime power management stays on: `power/control = on`.

It covers the Ethernet switch (CPSW and its time stamping).

It covers McASP, the USB controllers and the DMA engines.

None of them powers down between uses.

Once the modules are loaded, `cpu-lock.sh rpm` sets this again and reads it back.

It lists each enabled data-path node in the booted device tree.

Each must be a bound device, held on and active.

The DMA engines' driver has no runtime power management, so they read `unsupported`.

Its verdict goes to `/run/cpu-lock/rpm-verdict`.

A driver rebind can reset `power/control` to `auto`.

`cpu-lock.sh check` is the guard for that: it fails on any device left at `auto`.

## Thermal protection

Thermal protection stays as the last resort.

The AM625 has two thermal trips.

| Trip | Temperature | Action |
|---|---|---|
| passive | 95 C | The kernel's step_wise governor lowers the CPU clock to cool the chip |
| critical | 95, 105 or 125 C, by temperature grade | The board shuts down |

The lower operating points stay in the table only for this protection.

The device tree sets the critical trip at 105 C.

The boot loader then rewrites it from the chip's temperature grade, read from the eFuse.

That is U-Boot's AM625 fixup, `ft_system_setup` in `arch/arm/mach-k3/am62x/am625_fdt.c`.

| Temperature grade | Critical trip |
|---|---|
| commercial | 95 C |
| industrial | 105 C |
| automotive | 125 C |

The tested PocketBeagle 2 reads 125 C, an automotive grade part.

Linux cannot read the grade, so the check accepts any of the three, the same in both zones.

Any other value is a FAIL.

On a commercial part the critical trip equals the passive one, and the check prints a WARN.

The 95 C passive trip is the one that matters for the lock: it is the same on every grade.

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

The target: a worst-case maximum below 85 C, at the highest ambient temperature the installation sees.

A frequency PASS with a WARN means the clock held, but the margin is under 10 C.

That is not proof of enough cooling.

### Measured on a PocketBeagle 2

One PocketBeagle 2 ran at 1.4 GHz for 1 h, with no heatsink, at bench ambient.

The load kept all four cores about 100 % busy.

The ambient temperature was not recorded.

| Item | Result |
|---|---|
| Frequency | 1.4 GHz in every sample, no transition during the hour |
| Throttle | none |
| Maximum temperature | 87.0 C |
| Margin to the 95 C passive trip | 8.0 C |
| Against the 85 C WARN | above it |

That run used the 1.4 GHz device tree on a development image.

It did not run `cpu-lock.sh`, so it does not test the pin or the cooling counters.

There is no loaded baseline at 1.25 GHz with the same load.

So the temperature cost of the 1.4 GHz step is not measured yet.

On a PocketBeagle 2 under a sustained high CPU load, about 8 C is left for enclosure and ambient.

A warmer installation needs a heatsink or airflow, or the chip will throttle, and a throttle is a FAIL.

Whether the board needs cooling is the owner's decision.

Record the bench ambient in every soak report.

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

During a soak, start the watch before the load and end it after:

```text
cpu-lock.sh watch --interval 10 --count 735
```

That samples every 10 s for 2 h and 2 min.

The count is required.

It ends with the start and end times, the maximum temperature and the check.

A run cut short, a sample with a missing value or any throttle is a FAIL.

For the soak routine, see [USB-SOAK.md](../../validation/pb2-tsn/USB-SOAK.md).

The check verifies all of this:

- both boot verdicts are PASS: the pin and the data path's runtime power management
- the four CPUs are online and share one policy
- the governor is `performance`, and no other governor is offered
- current, minimum and maximum frequency 1400000 kHz on every CPU
- the cpufreq statistics are complete: 1.4 GHz and the lower points
- no cpufreq transition, no time below 1.4 GHz since the boot pin
- no idle state beyond WFI
- the CPU cooling device is present, at state 0, and never moved since boot
- both thermal zones are enabled with step_wise and a 95 C passive trip
- one critical trip per zone, at a temperature grade's value, the same in both zones
- the CPU cooling device is bound to each zone's passive trip
- each enabled data-path device is bound, held on and active

## Stock fallback boot entry

The PocketBeagle 2 has a stock fallback boot entry.

Its label is `notdm8`, and it uses the mainline device tree.

That entry runs at 1.25 GHz.

Its boot pin reports FAIL.

That is expected.

The entry is for recovery only.

## Cost

Release 4.0.3 already ran the performance governor, so the cores already never slowed down.

The SK-AM62B-P1 is unchanged.

On the PocketBeagle 2 only the clock rises, from 1.25 to 1.4 GHz.

VDD_CORE stays at 0.85 V, so the cores' dynamic power rises about 12 %.

That figure is an estimate, at equal activity, from the clock ratio alone.

The PocketBeagle 2 has no heatsink.

So compare its temperature with a 4.0.3 baseline at the same load and ambient.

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