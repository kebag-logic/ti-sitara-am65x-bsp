# Finding 2: no announcement at link-up, and the late far side

> Fixed in 3.96.39. Product defect in the discovery stack.
>
> The service-restart case was fixed in 4.0.0.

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
| A service restart | its start brings the carrier up before milan-ctrld, so ADP took the startup path: a random 0 to 2 s delay |

## Fix

| Change | Where |
|---|---|
| Announce at the link-up transition itself | [patch 0019](../../milan-linux/patches/milan-fpga/0019-adp-announce-at-link-up.patch#L55) |
| Repeat: 13 frames, 500 ms apart | [patch 0019, the burst](../../milan-linux/patches/milan-fpga/0019-adp-announce-at-link-up.patch#L17) |
| Startup keeps its random delay | [patch 0019, startup](../../milan-linux/patches/milan-fpga/0019-adp-announce-at-link-up.patch#L47) |
| A start that opened the port says so | [S95avb, `AVB_PORT_OPENED`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L153) |
| milan-ctrld `-A` then announces a link already up as a link-up | [`milan_ctrld.c`](../../milan-linux/src/milan_ctrld.c#L414) |
| Then the periodic schedule resumes unchanged | [patch 0019, the end](../../milan-linux/patches/milan-fpga/0019-adp-announce-at-link-up.patch#L63) |

It covers a far side up to 6 s late.

Its first frame then arrives within 500 ms.

## Regression test

| Test | Proves | Command |
|---|---|---|
| ADP link return | an announcement within 500 ms of a far side up to 6 s late | `make check-adp-link-return` in `milan-linux` |

No host test covers the restart hand-off yet.

On the board, run `/etc/init.d/S95avb restart`: the first ADP frame follows the first frame on the wire.

## Spec references

| Document | Clause |
|---|---|
| IEEE 1722.1-2021 | Figure 6-3; 6.2.4.2.2 |
| Milan v1.2 | 5.6.3.5.2; 5.6.3.5.3; Table 5.50 |

These are cited from the patch comments.

## References

| Source |
|---|
| [The ADP test](../../milan-linux/tests/test_adp_link_return.c#L241) |
| [milan-linux Makefile: the test target](../../milan-linux/Makefile#L594) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Reproducing the classic issues](../developer/classic-issues.md) |
| [Findings index](README.md) |
