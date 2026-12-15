# CPU speed: fixed at 1.4 GHz

Since 4.0.4, both boards (PocketBeagle 2 and SK-AM62B-P1) hold their four cores at 1.4 GHz.

The fixed speed starts early in the boot, when the board's own check sets it, and holds to power-off.

Before that, during the first seconds of the boot, the cores start slower and switch up once.

That switch is expected.

A speed change after it would shift the timings the audio and clock services depend on.

So any later slowdown is a FAIL.

The recovery boot entry is the one exception: it runs slower.

## What PASS looks like

There are two checks, with two different last lines.

On the board, `cpu-lock.sh check` ends with `RESULT: PASS`.

From the bench, the full check ends with `board-cpu-check: PASS`.

The bench check also covers the boot's verdicts and the booted device tree.

PASS means every core runs at 1.4 GHz.

It means no core slowed down since the board's check set the speed.

It means the heat protection is present and idle.

A PASS can come with a WARN line; a temperature WARN means the chip was at 85 C or more.

PASS with WARN means the speed held, but the cooling margin is small.

It does not prove the cooling is enough for a warmer room.

Example of a PASS with WARN:

```text
TEMP thermal_zone1 (main1-thermal): 87.0 C, passive trip 95.0 C, margin 8.0 C
WARN thermal_zone1 (main1-thermal): 87.0 C, within 10 C of the passive trip
RESULT: PASS
```

Report every WARN to the Integrator with the room temperature.

## What a throttle FAIL means

A throttle means the chip reached 95 C and ran slower.

Audio glitches or network clock errors are possible during it.

Call the Integrator.

The cause is cooling: the enclosure, the airflow, or the room temperature.

Never disable the heat protection to hide a throttle.

## The temperature number to watch

Watch the margin: how far the temperature still is from 95 C.

A WARN appears at 85 C or more.

During a soak, keep the worst maximum below 85 C.

Do this at the warmest temperature the installation sees.

This is a target, not something the board meets by default.

A PocketBeagle 2 without a heatsink reached 87 C at bench room temperature, under a full CPU load for one hour.

That left 8 C before the board slows itself down.

The owner decides whether the board needs extra cooling.

## Words used

| Word | Meaning |
|---|---|
| GHz | The speed unit of the processor cores. This board is fixed at 1.4 GHz. |
| throttle | The board slowing itself down to cool. A throttle is always a FAIL. |
| passive trip | The heat level, 95 C, at which the board slows itself down. |
| margin | How far the temperature still is from 95 C. 10 C or less gives a WARN. |

## References

| Source |
|---|
| [CPU frequency: fixed at 1.4 GHz, integrator page](../integrator/cpu-frequency.md) |
| [The board's live numbers](live-numbers.md) |