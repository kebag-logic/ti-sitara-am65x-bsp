// SPDX-License-Identifier: Apache-2.0
/*
 * Closed-loop replay of flexptpd's servo against a recorded oscillator.
 *
 * Built against a flexPTP tree, so the servo under test is that tree's
 * src/flexptp/servo/kalman_filter.c with the daemon's options
 * (linux/flexptp_options.h).
 *
 * usage: replay WARMUP_SYNCS < trajectory
 *
 * stdin: one line per Sync, 125 ms apart: the oscillator's rate offset from
 * the grandmaster (ppb) and the timestamp noise of that Sync (ns). The first
 * rate is held for WARMUP_SYNCS Syncs before the record, so the servo starts
 * settled.
 *
 * stdout: one line per recorded Sync: the measured time error (ns), the
 * frequency tuning (ppb) and the locked state (0 or 1).
 *
 * The plant is flexptpd's on Linux (HLT interface, slave.c): each Sync adds
 * the servo's output to the PHC's frequency adjustment, and the phase moves
 * by the oscillator's rate plus that adjustment (1 ppb = 1 ns/s). The locked
 * state is stats.c's: a 0.1 Hz low-pass of |time error| below
 * PTP_ACCURACY_LIMIT_NS, starting from 100 times that limit.
 */

#include <flexptp/ptp_defs.h>
#include <flexptp/servo/kalman_filter.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#define SYNC_PERIOD_NS (125000000)
#define SYNC_PERIOD_S (SYNC_PERIOD_NS * 1E-09)
#define LOCK_FILTER_HZ (0.1)
#define MAX_SYNCS (100000)

static double rate_ppb[MAX_SYNCS], noise_ns[MAX_SYNCS];

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: %s WARMUP_SYNCS < trajectory\n", argv[0]);
        return 2;
    }
    int warmup = atoi(argv[1]);
    int n = 0;
    while (n < MAX_SYNCS && scanf("%lf %lf", &rate_ppb[n], &noise_ns[n]) == 2) {
        n++;
    }
    if (n == 0) {
        fprintf(stderr, "no trajectory on stdin\n");
        return 2;
    }

    PtpServoAuxInput sync = {.logMsgPeriod = -3, .msgPeriodMs = 125, .measSyncPeriodNs = SYNC_PERIOD_NS};
    double a = exp(-LOCK_FILTER_HZ * 2 * M_PI * SYNC_PERIOD_S);
    double phase = 0, tuning = -rate_ppb[0], filtered = 100 * PTP_ACCURACY_LIMIT_NS;
    kalman_filter_init();

    for (int k = -warmup; k < n; k++) {
        int i = k < 0 ? 0 : k;
        double measured = phase + noise_ns[k < 0 ? (k + warmup) % n : k];
        float correction = kalman_filter_run((int32_t)llround(measured), &sync);
        if (isfinite(correction)) {
            tuning += correction;
        }
        filtered = a * filtered + (1 - a) * fabs(measured);
        if (k >= 0) {
            printf("%.1f %.1f %d\n", measured, tuning, filtered < PTP_ACCURACY_LIMIT_NS);
        }
        phase += (rate_ppb[i] + tuning) * SYNC_PERIOD_S;
    }
    return 0;
}
