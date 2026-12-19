# Finding 9: the gPTP servo wound up past the clock's frequency limit

> Fixed in 4.0.3. Product defect in the gPTP daemon.
>
> Since 4.0.4 a new grandmaster more than 100 us off is stepped to, not slewed: [A step onto a new grandmaster](#a-step-onto-a-new-grandmaster).

## Symptom

Seen on an SK-AM62B-P1 while 4.0.3 was tested.

A new grandmaster whose time was a few ms from the board's was slewed, not stepped. The offset was under the 20 ms coarse threshold.

The commanded tuning, `tuning_ppb` in the status block, reached 15.9 M ppb at 5 ms and 59 M ppb at 8.8 ms. The PHC's limit is +-488281 ppb.

The PHC sat at the limit. The time error crossed zero and overshot: +3.7 ms after a -5.0 ms start.

The lock came after 57.5 s at 5 ms.

At 8.8 ms there was no lock within 60 s, and the clock oscillated.

The control at 50 ms was over the threshold. The clock was stepped and locked in 10.1 s. The tuning was at most 28.6 k ppb.

## Sequence

![Servo windup on a slew](../diagrams/f09-servo-windup.svg)

*Figure 1: the tuning, the clock's limit and what the servo is told.*

## Root cause

| Where | What happened |
|---|---|
| The servo's proportional term | asks for far more than the clock can do (8 M ppb for 5 ms at 8 Sync/s) |
| The driver, `linux_adjust_clock` | clamps at the PHC's limit (`PTP_CLOCK_GETCAPS` `max_adj`), as the kernel would refuse more |
| The core, `ptp_tune_clock` in `slave.c` | kept adding every correction to the tuning, past the limit |
| The Kalman filter | predicted the next Sync with the tuning it asked for, not the one the clock took, so it believed in a skew the clock never had and asked for more |
| The result | when the time error crossed zero, the tuning had to unwind from millions of ppb before the clock left the limit, so the time overshot by about as much as it started off |
| A grandmaster change while SLAVE, `set_grandmaster` in `gptp_bmca.c` | the servo kept its state against the previous grandmaster; its first skew spanned the step between the two times, and the time overshot by about a third of the step |

## Fix

The changes below are in [flexPTP patch 0035](../../br2-external/package/flexptp-gptp/0035-servo-anti-windup.patch).

| Change | Where |
|---|---|
| The tuning stays within the limit the driver reports | `slave.c` `ptp_tune_clock`, `PTP_HW_MAX_TUNING_PPB` |
| The driver reports its limit: the PHC's `max_adj`; none for the software-timestamp virtual clock | `nsd_linux.c` `linux_max_tuning_ppb` |
| The servo learns the tuning the clock took, when the limit cut it short (back-calculation of the filter's control input) | `kalman_filter.c` `kalman_filter_applied`, `PTP_SERVO_APPLIED` |
| On the first Sync after a grandmaster change, if its time error moved more than 1 us, the servo and the Sync cycles start afresh, keeping the tuning | `slave.c` `ptp_slave_master_changed`, `PTP_GM_CHANGE_RESTART_NS`; the call in `gptp_bmca.c` `set_grandmaster` |

Within the limit, and at a grandmaster change under 1 us, nothing changes: same tuning Sync for Sync.

## The coarse threshold

The coarse threshold stays at 20 ms.

This project's rule: no new step in normal tracking or in a clean handover.

A lower coarse threshold would break it: it also applies while one grandmaster is tracked.

Since 4.0.4 a new grandmaster has a threshold of its own, 100 us ([below](#a-step-onto-a-new-grandmaster)).

No standard sets either threshold. IEEE 802.1AS defines the synchronized time, not how a local clock is steered to it.

The command `ptp coarse NS` in flexptpd's configuration file sets it per board if an integrator prefers steps.

The lock takes the slew at the limit: 2.2 s per ms of offset at 460 ppm. About 15 s is added for the lock filter.

At 19.9 ms, the worst case under the threshold, the lock takes 53 to 58 s.

## A grandmaster change while tracking

A grandmaster change while the port stays SLAVE goes through `set_grandmaster` in `gptp_bmca.c`.

The change reset the lock. The servo kept its state: the time error, the skew and their covariances against the previous grandmaster, and the previous Sync's time error.

The first skew measured against the new grandmaster spans the step between the two grandmasters' times. A 1 ms step over a 125 ms Sync reads as 8000 ppm.

With that state carried over, the time overshot by about a third of the step. The windup fix alone does not change this.

Host figures before this fix, with the windup fix in place:

| step | overshoot | zero crossings | first lock |
|---|---|---|---|
| 0.5 ms | 166 to 174 us | 2 | 15.9 s |
| 1 ms | 127 to 168 us | 2 | 16.9 to 17.0 s |
| 2.5 ms | 1.1 to 1.2 us | 1 | 19.4 to 19.8 s |
| 5 ms and more | 4 ns | 0 | as a first acquisition |
| 1 us | 320 to 324 ns | | |
| 5 us | 1.8 us | | |
| 10 us | 3.6 us | | |

The fix is a restart. It triggers when the time error moved more than 1 us from the previous grandmaster's last one.

The check is made once, on the first Sync that reaches the servo after `set_grandmaster`. If it moved more than 1 us, the servo and the Sync cycles start afresh.

That Sync may still carry the previous grandmaster's time. Then no restart comes.

The tuning stays: the clock's frequency. This is what the coarse correction already does over 20 ms.

Code: `slave.c` `ptp_slave_master_changed`, `PTP_GM_CHANGE_RESTART_NS`. The call is in `gptp_bmca.c` `set_grandmaster`.

Under 1 us the handover is clean. The servo carries on as before. Started afresh, it would read its first skew from one Sync's timestamp noise.

That would be 82 ns of time error for a handover with no step, against 4 ns.

Host figures after the change, with the new time arriving with the first Sync after `set_grandmaster`, 8 Sync/s:

| step | overshoot | first lock |
|---|---|---|
| 0.5 ms | 4 ns at most | 13.6 to 13.8 s |
| 1 ms | 4 ns at most | 15.6 to 15.8 s |
| 2.5 ms | 4 ns at most | 19.4 to 19.9 s |
| 5 ms | 4 ns at most | 24.5 to 25.5 s |
| 8.8 ms | 4 ns at most | 31.9 to 33.9 s |
| 19.9 ms | 4 ns at most | 53.4 to 58.0 s |
| +-2, 5 and 10 us | 4 ns at most | |
| 0 to 500 ns, carried | 4 to 150 ns | 7.4 to 7.9 s |
| -1 us, carried | 324 ns | |
| +1 us, restarted | 4 ns | |

The figures for 0.5 ms to 19.9 ms are for both signs. No zero crossing outside +-1 us.

Handovers of 0 to 500 ns are identical to before.

At the threshold, the check compares the measured change, timestamp noise included. -1 us is carried over and +1 us restarts. Both stay within the 1 us bound.

The cost, stated: a step of 1 to 10 us is corrected with the acquisition gain. The largest Sync-to-Sync tuning step grows.

At 10 us the tuning step is 16 k ppb instead of 4.5 k ppb.

There is no overshoot and the lock comes earlier: 9.0 s instead of 9.6 s.

Lock times after a grandmaster change are informational, not a requirement. No standard defines the lock, as [finding 5](05-lock-across-gm-change.md) says.

The bound the test holds is no overshoot past 1 us.

## A step onto a new grandmaster

A slew is slow: at the PHC's limit, 12 ms take 26 to 29 s. Meanwhile every media stream runs off the new grandmaster's rate.

Nothing marks it either. A step is marked: tu, then one media clock restart.

[flexPTP patch 0036](../../br2-external/package/flexptp-gptp/0036-servo-step-on-grandmaster-change.patch) steps the clock once after a grandmaster change, when the time error is over 100 us.

| Rule | Why |
|---|---|
| The first Sync over 100 us steps the clock, at most once per grandmaster change | the time is right at once |
| The servo and the Sync cycles start afresh, keeping the tuning | the new grandmaster's rate is close to the previous one's |
| Eight Syncs within 100 us end the wait for a step | a bridge may relay a Sync or two of the previous grandmaster after the new one's Announce |
| Up to 100 us nothing changes: the restart past 1 us, the clean handover | a clean handover gets no step |
| The same grandmaster moving its own time is slewed, up to the coarse threshold | no grandmaster change |

`ptp gmstep NS` in flexptpd's configuration file sets the threshold. Anything but a decimal number is refused.

0 turns the step off, and the figures of the section above apply up to 20 ms.

Host figures, a grandmaster change while SLAVE:

| time error | what happens | first lock | overshoot |
|---|---|---|---|
| +-0.05 and 0.099 ms | slewed | 10.4 to 11.3 s | 4 ns |
| +-0.101 to 150 ms | one step, tuning unchanged | 7.6 s | 96 ns at most |
| +-12 ms, 1 or 7 Syncs of the old time first | one step | 7.6 s | 69 ns at most |
| +-12 ms, 8 Syncs of the old time first | slewed | 38.8 to 41.5 s | 4 ns |
| +-12 ms, the same grandmaster | slewed | 37.9 to 40.5 s | 4 ns |

The talker's part is in the [bridge's README](../../milan-linux/README.md): one mr toggle per stream for each step.

## Not covered: other grandmaster-change orderings

Three cases bypass the restart past 1 us. The servo then carries its state across the step, as before the fix.

Then 0.5 to 2.5 ms overshoot up to 174 us, with 2 zero crossings.

Since 4.0.4 the step covers the first and the last case over 100 us. The second, the same grandmaster, is as it was.

| Case | Why the check misses it |
|---|---|
| The new time arrives 1 or more Syncs after `set_grandmaster` | the first Sync, with the old time, consumes the check |
| The same grandmaster steps its time while tracked | `set_grandmaster` is not called |
| A short gap between the two grandmasters' Syncs, so the master timestamp does not advance | that Sync is rejected before the check, and its time error replaces the previous one |

The anti-windup clamp holds in all three: the tuning stays within the limit, and the lock comes.

Issue [#83](https://github.com/kebag-logic/ti-sitara-am65x-bsp/issues/83) records the host figures, two code proposals and the tests to add.

## Regression test

The test is `test_servo_windup`.

In flexPTP with the patches, the command is `make -C tests/linux unit`.

In the BSP, the command is `python3 tools/test_flexptp.py FLEXPTP_DIR NEWDIR` ([test_flexptp.py](../../tools/test_flexptp.py)); it prints the lines.

Without the patch, the test fails every slewed case.

The held row starts from a tuning a board kept after a slew under the old code.

The core cuts it back before the servo has produced a tuning, so the servo ignores that cut.

Host results: a simulated PHC (limit 488281 ppb, 28.6 ppm fast when free-running), with the real `slave.c`, Kalman servo and `stats.c`:

| offset | before: max tuning, first lock | after: max tuning, first lock, overshoot |
|---|---|---|
| 1 ms | 1.6 M ppb, 17.4 to 18.1 s, overshoot 0.19 to 0.25 ms | 488281 ppb, 15.5 to 15.8 s, 4 ns |
| 5 ms | 17.2 to 19.6 M ppb, 60.5 to 62.1 s, 4.0 to 4.1 ms | 488281 ppb, 24.5 to 25.5 s, 4 ns |
| 8.8 ms | 55.6 to 63.0 M ppb, none in 90 s, 7.8 to 7.9 ms | 488281 ppb, 31.9 to 33.8 s, 4 ns |
| 19.9 ms | (not run before) | 488281 ppb, 53.4 to 58.0 s, 4 ns |
| 27.7 and 50 ms | stepped: 28679 ppb, 8.6 s | unchanged: 28679 ppb, 8.6 s |
| clean handover 500 ns | 8.0 s | identical tuning at every Sync |
| -10.7 M ppb held, 500 ns and 8.8 ms | not run before | 488281 ppb from the first tuning, 11.1 s and 32.1 to 33.5 s, at most one zero crossing |
| grandmaster change while SLAVE, 0.5 to 19.9 ms, new time with the first Sync after the change, 60 s warm-up, lock confirmed at the change | 0.5 to 2.5 ms: overshoot 1.1 to 174 us, 1 or 2 zero crossings | 4 ns, no crossing outside +-1 us, lock 13.6 to 58.0 s |
| handover while SLAVE, 1 to 10 us, same ordering | overshoot 320 ns to 3.6 us | 2 to 10 us: 4 ns; -1 us: 324 ns; +1 us: 4 ns |

The test replays the board's -5 ms case closely.

The tuning reached 11.0 M ppb at +3 s (board 10.0 M). The peak was 17.2 M (board 15.9 M).

The overshoot was +3.9 ms (board +3.7 ms).

## Spec references

| Document | Clause |
|---|---|
| IEEE 802.1AS-2011 | B.1.1 |
| Milan v1.2 | Annex B.1.1 |

B.1.1 is the LocalClock frequency accuracy, +-100 ppm. Two conformant clocks differ by at most 200 ppm, so the 488 ppm limit is never reached in tracking.

Annex B.1.1 is the clean handover the talker holds tu 0.25 s for.

No standard sets the coarse threshold or the servo. These are cited for the bounds around it.

## References

| Source |
|---|
| [flexPTP patch 0035](../../br2-external/package/flexptp-gptp/0035-servo-anti-windup.patch) |
| [flexPTP patch 0036](../../br2-external/package/flexptp-gptp/0036-servo-step-on-grandmaster-change.patch) |
| [test_flexptp.py](../../tools/test_flexptp.py) |
| [Offline tests](../developer/offline-tests.md) |
| [Changelog, 4.0.3](../../CHANGELOG.md#403) and [4.0.4](../../CHANGELOG.md#404) |
| [Findings index](README.md) |

The test source `test_servo_windup.c` is inside the patches.