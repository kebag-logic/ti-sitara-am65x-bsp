# Finding 7: harnesses that mix two clocks misjudge reply order

> Test method finding. No product change. Observed in in-house qualification.

## Symptom

A harness reported replies before their commands. It then dropped correct replies as unrelated.

## Sequence

![Two clocks](../diagrams/f07-two-clocks.svg)

*Figure 1: A mixes clocks; B uses one clock.*

## Root cause

| Where | What happened |
|---|---|
| The command time | taken from the test machine's wall clock |
| The reply time | taken from the capture's timestamps |
| The comparison | two clocks with an unknown offset and drift |

A few milliseconds of offset reverse a fast reply.

## The method

Take every time in one comparison from the same clock.

| Do | Do not |
|---|---|
| find the command frame in the capture and use its timestamp | compare a wall-clock send time with a capture time |
| compare capture time with capture time | assume the capture host's clock matches the test machine |
| report order from one clock only | correct by a fixed offset measured once |

## Regression test

None. A harness self-test should replay a known order.

## Spec references

None. This is a measurement rule.

## References

| Source |
|---|
| [Developer tools: timestamps in the trace](../developer/tools.md#avb-tracesh-the-persistent-record) |
| [Validation guide](../../README.tdm8-validation.md) |
| [Findings index](README.md) |
