# Finding 1: a software link restart left the port without link

> Fixed in 3.96.39. Product defect in the kernel driver and the init script.

## Symptom

`ip link set eth0 down; ip link set eth0 up` left `eth0` without carrier. Only a reboot brought the link back.

## Sequence

![Software link restart](../diagrams/f01-link-restart.svg)

*Figure 1: before the fix, the reopen raised no event.*

## Root cause

| Where | What happened |
|---|---|
| The strict CPSW driver | every open holds the port until userspace admits it |
| Boot, `ifup` and PM resume | each path admits its own open |
| A plain reopen | no path asked for admission, so the hold stayed |

The gate behaved as designed. Nothing was asking it to open.

## Fix

| Change | Where |
|---|---|
| An admitted close marks the port for re-admission | [patch 0037, close](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L177) |
| The next open raises a `change` event with `AVB_OPEN_ID` | [patch 0037, open](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L308) |
| A successful admission clears the mark | [patch 0037, admit](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L259) |
| udev runs `S95avb resume-port` for the event | [the udev rule](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/udev/rules.d/81-avb-resume.rules) |
| `resume-port` places IRQs, sets PHY policy, admits | [S95avb](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L274) |

## Regression test

| Test | Proves | Command |
|---|---|---|
| Driver admission model | one event per admitted reopen; none for boot, fault, PM | `python3 validation/pb2-tsn/test-avb-policy.py DIR NEWDIR` |

The model compiles the driver's code from a patched tree.

The image build runs it too.

## Spec references

None. This is Linux driver and init behaviour.

## References

| Source |
|---|
| [Model test: the reopen check](../../validation/pb2-tsn/test-avb-policy.c#L301) |
| [Image build: runs the model test](../../build-tdm8-uac2-pb2.sh#L179) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Reproducing the classic issues](../developer/classic-issues.md) |
| [Integrator invariants](../integrator/invariants.md) |
| [Findings index](README.md) |
