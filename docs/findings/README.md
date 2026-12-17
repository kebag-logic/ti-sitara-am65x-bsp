# Findings

One page per lesson learned. Each page has the same sections.

## Index

| # | Finding | Kind | Fixed in |
|---|---|---|---|
| 1 | [A software link restart left the port without link](01-link-restart-admission.md) | product defect | 3.96.39 |
| 2 | [No announcement at link-up, and the late far side](02-adp-at-link-up.md) | product defect | 3.96.39 |
| 3 | [The relay copied the host's traffic for the board onto Ethernet](03-relay-board-frames.md) | product defect | 3.96.39 |
| 4 | [Overlapping reopen events stopped the AVB services](04-rapid-reopen.md) | product defect | 3.96.39 |
| 5 | [The gPTP lock carried over a grandmaster change](05-lock-across-gm-change.md) | product defect | 3.96.39 |
| 6 | [An inline tap can damage frames after renegotiation](06-inline-tap-integrity.md) | test method | not a product change |
| 7 | [Harnesses that mix two clocks misjudge reply order](07-two-clocks-harness.md) | test method | not a product change |
| 8 | [The grandmaster frequency-change field](08-gm-freq-change-field.md) | informational | refined in 3.96.7 |
| 9 | [The gPTP servo wound up past the clock's frequency limit](09-servo-windup.md) | product defect | 4.0.3 |

## Page sections

| Section | Holds |
|---|---|
| Symptom | what a user or tester saw |
| Sequence | a timing or block diagram of the failing and fixed order |
| Root cause | where it broke, with file references |
| Fix | each change and its file |
| Regression test | the test that fails on the old code |
| Spec references | clause numbers only |
| References | every source for the page |

Method findings replace the fix with the method.

## Who reads this

| Reader | Start with |
|---|---|
| Developer | [Reproducing the classic issues](../developer/classic-issues.md) |
| Integrator | [Invariants](../integrator/invariants.md) |
| Manager | [Live numbers](../manager/live-numbers.md) |

## References

| Source |
|---|
| [Changelog](../../CHANGELOG.md) |
| [Latest release](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest) |
| [Offline tests](../developer/offline-tests.md) |
| [Documentation index](../README.md) |
