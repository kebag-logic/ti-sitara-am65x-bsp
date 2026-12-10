# Finding 4: overlapping reopen events stopped the AVB services

> Fixed in 3.96.39. Product defect in the init script.

## Symptom

Several quick `eth0` restarts in a row stopped every AVB daemon. The port came back up with no stack behind it.

## Sequence

![Rapid reopen](../diagrams/f04-rapid-reopen.svg)

*Figure 1: an older event failed and stopped the stack.*

## Root cause

| Where | What happened |
|---|---|
| Each reopen | a new open ID and its own udev event |
| Several events | their `resume-port` runs overlapped |
| An older run | its open was gone, so its admission failed |
| The failure path | it stopped the whole AVB stack |

The failure was stale. A newer event was already queued to admit.

## Fix

| Change | Where |
|---|---|
| One lock serialises admission, start, stop and `ifup` | [S95avb, the lock](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L303) |
| A run whose open ID is stale leaves quietly | [S95avb, open check](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L293) |
| A deliberate stop is remembered and respected | [S95avb, stop marker](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L13) |
| A real refusal takes the port down; the stack stays | [S95avb, refusal](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L320) |

## Regression test

| Test | Proves | Command |
|---|---|---|
| Resume burst | superseded events leave quietly; the stack never stops | `sh validation/pb2-tsn/selftest.sh` |

A reopen or close lands in each admission step. Tools are faked.

## Spec references

None. This is init script behaviour.

## References

| Source |
|---|
| [The burst test](../../validation/pb2-tsn/test-avb-resume-burst.sh) |
| [Self-test: the burst line](../../validation/pb2-tsn/selftest.sh#L80) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Reproducing the classic issues](../developer/classic-issues.md#rapid-reopen) |
| [Findings index](README.md) |
