# Finding 2: no announcement at link-up, and the late far side

> Fixed in 3.96.39. Product defect in the discovery stack.
>
> 4.0.3 withdraws the link-up repeats and the service restart's own path: they did not conform to Milan v1.2.

## Symptom

After a link return, controllers saw the entity seconds late. Sometimes they missed a whole announcement period.

## Sequence

![Announcing at link-up](../diagrams/f02-adp-link-up.svg)

*Figure 1: one frame into a dead wire.*

## Root cause

| Where | What happened |
|---|---|
| ADP at link-up | it waited a random 0 to 4 s first |
| The far side | an inline tap or converter can pass frames seconds late |
| The one early frame | it was lost; the next came 5 to 9 s later |
| A service restart | its start brings the carrier up before milan-ctrld, so ADP takes the startup path: a random 0 to 2 s delay, as Milan v1.2 prescribes |

## Fix

| What 4.0.3 does | Where |
|---|---|
| After a link-up, announce once after the random 0 to 4 s LINK_UP draw | Milan v1.2 5.6.3.5.3 |
| At startup with the link already up, a service restart too, announce after the random 0 to 2 s startup draw | Milan v1.2 5.6.3.5.2 |
| Then the periodic schedule: every 5 s plus a 0 to 4 s draw | Milan v1.2 Table 5.50 |
| Answer an ENTITY_DISCOVER within 0 to 4 s | Milan v1.2 5.6.3.5.4 |

3.96.39 to 4.0.2 announced at the link-up transition, then 12 more times 500 ms apart.

4.0.3 drops those repeats: Milan v1.2 prescribes the draw at LINK_UP.

4.0.0 to 4.0.2 also treated a service restart as a link-up. It is a startup: the new milan-ctrld never saw the link down.

With the repeats, one ENTITY_DISCOVER soon after a link-up got 11 to 13 ENTITY_AVAILABLEs in 6 s.

A far side that passes frames seconds after the local carrier (an inline tap, a media converter) sees the entity within one period, at most 9 s, of its return.

A controller that sends ENTITY_DISCOVER sees it within 4 s.

## Regression test

| Test | Proves | Command |
|---|---|---|
| ADP link return | the first ENTITY_AVAILABLE is within the LINK_UP draw (0 to 4 s) or the startup draw (0 to 2 s), then only the periodic 5 to 9 s gaps; an ENTITY_DISCOVER at any time 0 to 20 s after a link-up gets 1 or 2 ENTITY_AVAILABLEs in the next 6 s, the first within 4 s; a far side up to 6 s late sees one within 9 s of its return | `make check-adp-link-return` in `milan-linux` |
| Ethernet ADP | a start with the link up draws 0 to 2 s, a link return 0 to 4 s | `make check-ethernet-adp` in `milan-linux` |
| Command line | a start that opened the port runs milan-ctrld as any other start does | `make check-bridge-args` in `milan-linux` |

On the board, run `/etc/init.d/S95avb restart`: the first ADP frame follows milan-ctrld's start within 2 s, then one every 5 to 9 s.

## Spec references

| Document | Clause |
|---|---|
| IEEE 1722.1-2021 | Figure 6-3; 6.2.4.2.2 |
| Milan v1.2 | 5.6.3.5.2; 5.6.3.5.3; 5.6.3.5.4; Table 5.49; Table 5.50 |

These are cited from the source comments and the tests.

## References

| Source |
|---|
| [The ADP test](../../milan-linux/tests/test_adp_link_return.c) |
| [milan-linux Makefile: the test target](../../milan-linux/Makefile) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Reproducing the classic issues](../developer/classic-issues.md) |
| [Findings index](README.md) |
