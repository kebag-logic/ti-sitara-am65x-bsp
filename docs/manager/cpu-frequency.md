# CPU speed: fixed at 1.4 GHz

Since 4.0.4, both boards (PocketBeagle 2 and SK-AM62B-P1) hold their four cores at 1.4 GHz.

The speed never changes, from the first boot step to power-off.

A speed change would shift the timings the audio and clock services depend on.

So the board never changes speed.

## What PASS looks like

A passing board check ends with the line `RESULT: PASS`.

PASS means every core runs at 1.4 GHz.

It means no core ever slowed down since boot.

It means the heat protection is present and idle.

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