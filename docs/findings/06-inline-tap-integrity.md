# Finding 6: an inline tap can damage frames after renegotiation

> Test method finding. No product change. Observed in in-house qualification.

## Symptom

Bit-exact audio checks failed on a healthy board. The tap's own capture looked clean.

## Sequence

![Inline tap](../diagrams/f06-tap.svg)

*Figure 1: damage can occur after the capture point.*

## Root cause

| Where | What happened |
|---|---|
| The inline network tap | it regenerates the link on each side |
| After a renegotiation | some frames reached the board damaged |
| The capture | it records the frame before the damage |

The effect depended on which side became 1000BASE-T master.

That dependence is unverified for other tap models.

## The method

Gate every bit-exact run on the board's receive error counters.

| Step | Command | Pass |
|---|---|---|
| Read the counters | `ethtool -S eth0 \| grep -E 'crc\|align\|error'` | note each value |
| Wait | 20 s with traffic flowing | |
| Read again | the same command | every delta is 0 |

A non-zero delta voids the run. Renegotiate the link, then repeat.

## Regression test

None. The counter gate is the method itself.

## Spec references

| Document | Clause |
|---|---|
| IEEE 802.3 | 40.5.2, unverified against the text |

## References

| Source |
|---|
| [Link check fixture: the counter name](../../validation/pb2-tsn/test-link-check.sh#L80) |
| [Upstream driver statistics](https://github.com/torvalds/linux/blob/v7.1/drivers/net/ethernet/ti/am65-cpsw-ethtool.c#L280) |
| [Validation guide](../../README.tdm8-validation.md) |
| [Findings index](README.md) |
