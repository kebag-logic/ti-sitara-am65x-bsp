# Finding 8: the grandmaster frequency-change field

> Informational. Requirement and accuracy are separate questions.

## Context

The board can lose its grandmaster and become grandmaster itself. Its Follow_Up then announces a new time base.

## Sequence

![Frequency change field](../diagrams/f08-gm-freq.svg)

*Figure 1: the board reports the old grandmaster's rate.*

## What the standard requires

| Item | Requirement | Clause |
|---|---|---|
| Time base indicator | a new value at the change | IEEE 802.1AS-2011 10.2.8.2.1 j |
| Phase change | the phase step against the old grandmaster | IEEE 802.1AS-2011 10.2.8.2.1 k |
| Frequency change | the rate step against the old grandmaster | IEEE 802.1AS-2011 10.2.8.2.1 l |
| Field encoding | the scaled value in the Follow_Up TLV | IEEE 802.1AS-2011 11.4.4.3.9 |

The field is scaled by 2 to the power 41.

## How accurate the board is

| Step | Method | Source |
|---|---|---|
| Rate estimate | slope at the last Sync, from a parabola fit | [flexPTP, the fit](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp.c#L160) |
| Tuning timing | uses when each tuning took effect | [flexPTP, history](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/slave.c#L276) |
| Bad history | cleared after a step or a stale Sync | [flexPTP, history](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp.c#L126) |
| Encoding | signed, floored | [Changelog](../../CHANGELOG.md#3967) |

The patch estimates the error under 1 ppb rms.

That figure assumes hardware timestamps.

## Version

| Step | Version |
|---|---|
| Field written at the change | the flexPTP fork's gptp branch |
| Tuning time and encoding refined | 3.96.7 |

## References

| Source |
|---|
| [flexPTP: the time base change](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp.h#L293) |
| [flexPTP: the scale](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp.c#L153) |
| [flexPTP: the estimate](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp.c#L160) |
| [Changelog, 3.96.7](../../CHANGELOG.md#3967) |
| [Findings index](README.md) |
