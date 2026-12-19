# Finding 3: the relay copied the host's traffic for the board onto Ethernet

> Fixed in 3.96.39. Product defect in the control relay rules.

## Symptom

A USB host's shell session to the board reached `eth0`. The AVB network saw it.

## Sequence

![Relay and board frames](../diagrams/f03-relay.svg)

*Figure 1: frames for the board now stop there.*

## Root cause

| Where | What happened |
|---|---|
| The control relay | it bridges control frames between `usb0` and `eth0` |
| Its rules | nothing matched the board's own unicast addresses |
| A frame for the board | the stack took it, and the relay copied it across |

## Fix

| Change | Where |
|---|---|
| A set of the board's own addresses | [control-relay.nft, set board](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay.nft#L14) |
| Frames to those addresses are dropped by the relay | [control-relay.nft, the rule](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay.nft#L60) |
| The set is filled from `eth0` and `usb0` at start, `usb0` again when it returns | [control-relay.sh](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh#L138) |

The board's own stack still receives the frame. It arrives on its own port.

## Regression test

| Test | Proves | Command |
|---|---|---|
| Board addressed | frames to either board address never cross; others cross once | `sudo unshare -nm python3 validation/control-relay/test_netns.py --output NEWDIR` |

On a board, the rule's counter shows the drops:

```sh
nft list set bridge control_relay board
nft -a list chain bridge control_relay forward | grep @board
```

## Spec references

None. The relay is local policy, not a protocol.

## References

| Source |
|---|
| [Relay test: the board-addressed check](../../validation/control-relay/test_netns.py#L307) |
| [Control relay](../control-relay.md) |
| [Changelog, 3.96.39](../../CHANGELOG.md#39639) |
| [Findings index](README.md) |
