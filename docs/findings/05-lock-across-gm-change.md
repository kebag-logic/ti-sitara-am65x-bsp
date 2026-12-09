# Finding 5: the gPTP lock carried over a grandmaster change

> Fixed in 3.96.39. Product defect in the gPTP daemon.

## Symptom

`locked=1` stayed set right after a new grandmaster won. The clock had not yet settled on it.

## Sequence

![Lock across a grandmaster change](../diagrams/f05-lock-gm-change.svg)

*Figure 1: a link flap with a grandmaster change.*

![Lock across a grandmaster change, detail](../diagrams/gm-change-lock.svg)

*Figure 2: the lock now ends at the change.*

## Root cause

| Where | What happened |
|---|---|
| The lock | the filtered absolute error must be under 100 ns |
| A grandmaster change | nothing reset the lock or the error filter |
| The result | the old low error held `locked` at 1 |

## Fix

| Change | Where |
|---|---|
| A grandmaster change calls the lock reset | [flexPTP, the call](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp_bmca.c#L145) |
| The reset clears the lock and the filter | [flexPTP, the reset](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/stats.c#L62) |
| The lock is earned again from measurements | [flexPTP, the start value](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/stats.c#L18) |

## Regression test

| Test | Proves | Command |
|---|---|---|
| `test_lock_gm_change` | no lock carried over; none before the error settles | `make -C tests/linux unit` in flexPTP |

A passing run prints the relock time for two flaps:

```text
loaded flap: locked 8.4 s after entering SLAVE
quiet flap: locked 7.6 s after entering SLAVE
```

## Spec references

| Document | Clause |
|---|---|
| IEEE 802.1AS-2011 | 10.2.3; 10.2.4.1; 10.2.6; 10.2.12 |
| IEEE 1722-2016 | 4.4.4.7 |
| IEEE 1722.1-2021 | Table 7-154 |
| Milan v1.2 | 5.4.2.25 |

No standard defines the lock itself. These are cited from the patch comment.

## References

| Source |
|---|
| [flexPTP: the lock test](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/tests/linux/test_lock_gm_change.c#L182) |
| [Lock limit in the pinned flexPTP](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/ptp_defs.h#L144) |
| [Offline tests](../developer/offline-tests.md) |
| [Live numbers](../manager/live-numbers.md) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Findings index](README.md) |
