# Finding 9: the gPTP servo wound up past the clock's frequency limit

> Fixed in 4.0.3. Product defect in the gPTP daemon.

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

## Fix

All changes are in [flexPTP patch 0035](../../br2-external/package/flexptp-gptp/0035-servo-anti-windup.patch).

| Change | Where |
|---|---|
| The tuning stays within the limit the driver reports | `slave.c` `ptp_tune_clock`, `PTP_HW_MAX_TUNING_PPB` |
| The driver reports its limit: the PHC's `max_adj`; none for the software-timestamp virtual clock | `nsd_linux.c` `linux_max_tuning_ppb` |
| The servo learns the tuning the clock took, when the limit cut it short (back-calculation of the filter's control input) | `kalman_filter.c` `kalman_filter_applied`, `PTP_SERVO_APPLIED` |

Within the limit nothing changes: same tuning Sync for Sync.

## The coarse threshold

The coarse threshold stays at 20 ms.

A lower threshold would step the clock where it slews today. That includes a handover from one grandmaster to another whose times differ by a few ms.

This project's rule: no new step in normal tracking or in a clean handover.

No standard sets the threshold. IEEE 802.1AS defines the synchronized time, not how a local clock is steered to it.

The command `ptp coarse NS` in flexptpd's configuration file sets it per board if an integrator prefers steps.

The lock takes the slew at the limit: 2.2 s per ms of offset at 460 ppm. About 15 s is added for the lock filter.

At 19.9 ms, the worst case under the threshold, the lock takes 53 to 58 s.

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
| [test_flexptp.py](../../tools/test_flexptp.py) |
| [Offline tests](../developer/offline-tests.md) |
| [Changelog, 4.0.3](../../CHANGELOG.md#403) |
| [Findings index](README.md) |

The test source `test_servo_windup.c` is inside the patch.