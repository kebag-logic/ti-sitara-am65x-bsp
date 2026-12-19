#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""flexptpd as the image builds it: the pinned flexPTP fork with this tree's patches.

Usage: python3 tools/test_flexptp.py FLEXPTP_TREE NEWDIR

FLEXPTP_TREE is a clone of the fork that holds the pinned revision
(docs/developer/offline-tests.md). NEWDIR must not exist; the test keeps the
two source trees, the binaries and the replay traces there.

1. The fork's unit tests run on the patched source. Among them,
   test_servo_windup (patches 0035 and 0036): a new grandmaster up to 150 ms
   off, on a PHC limited to +-488281 ppb, stepped to or slewed, and a tuning
   held past that limit; it runs first, and every line but its PASS lines is
   printed, a failing one too.
2. The servo is replayed against the oscillator of a PocketBeagle 2 through
   five load onsets (servo-replay/load-onsets.txt): with the patches, flexptpd
   stays locked through every onset, with a peak time error below 80 ns.
   That is the pass condition.
3. For comparison, the same replay runs at the pin, and the test prints both:
   the onsets, and in the quiet stretches between them the time error, the
   PHC's frequency error against the grandmaster and the Sync-to-Sync jitter
   of the tuning. The pin's figures are a note, not a condition: once the fork
   takes the patches, they match.
"""
from pathlib import Path
import random
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'br2-external/package/flexptp-gptp'
REPLAY = ROOT / 'tools/servo-replay'
SYNC_PERIOD_S = 0.125
WARMUP_SYNCS = 480       # 60 s at the first rate before the record
SMOOTHING_SYNCS = 16     # the oscillator rate is averaged over 2 s
NOISE_SEED = 7
ONSET_WINDOW_S = 120     # 60 s of load, then 60 s without
PEAK_LIMIT_NS = 80


def pinned_revision():
    for line in (PACKAGE / 'flexptp.pin').read_text().splitlines():
        if line.startswith('FLEXPTP_REV='):
            return line.split('=', 1)[1]
    raise SystemExit('no FLEXPTP_REV in flexptp.pin')


def export(tree, revision, dest):
    """The pinned revision's files, whatever the clone has checked out."""
    dest.mkdir()
    archive = subprocess.run(['git', '-C', str(tree), 'archive', revision],
                             check=True, capture_output=True).stdout
    subprocess.run(['tar', '-x', '-C', str(dest)], input=archive, check=True)


def apply_series(dest):
    """Buildroot's way: every package patch in name order, none may fail."""
    for patch in sorted(PACKAGE.glob('*.patch')):
        subprocess.run(['patch', '-g0', '-p1', '-E', '--no-backup-if-mismatch', '-t', '-N',
                        '-s', '-d', str(dest), '-i', str(patch)], check=True)
        print('applied', patch.name)


def build_replay(src, binary):
    """The replay harness linked with the tree's servo and the daemon's options."""
    subprocess.run(['cc', '-std=gnu11', '-O2', '-D_GNU_SOURCE=1',
                    f'-I{src}/src', f'-I{src}/linux', '-o', str(binary),
                    str(REPLAY / 'replay.c'), f'{src}/src/flexptp/servo/kalman_filter.c',
                    f'{src}/linux/cli/cli.c', f'{src}/linux/flexptpd_print.c', '-lm'],
                   check=True)


def load_record():
    """Onset times and, per Sync, (time s, time error ns, tuning ppb)."""
    onsets, syncs = [], []
    for line in (REPLAY / 'load-onsets.txt').read_text().splitlines():
        if not line or line.startswith('#'):
            continue
        fields = line.split()
        if fields[0] == 'onset':
            onsets.append(float(fields[1]))
        else:
            syncs.append((float(fields[0]), int(fields[1]), float(fields[2])))
    for k, (t, _, _) in enumerate(syncs):
        assert abs(t - k * SYNC_PERIOD_S) < 1e-6, f'the record misses a Sync before {t} s'
    return onsets, syncs


def trajectory(syncs):
    """The oscillator's rate against the grandmaster, and timestamp noise, per Sync.

    Between two Syncs the phase moves by the oscillator's rate plus the tuning
    then applied: rate = dte/dt - tuning (1 ppb = 1 ns/s). The rate is averaged
    over SMOOTHING_SYNCS so that the record's timestamp noise is not replayed
    twice; white noise with the record's own scatter is added instead.
    """
    rate = [(b[1] - a[1]) / SYNC_PERIOD_S - a[2] for a, b in zip(syncs, syncs[1:])]
    half = SMOOTHING_SYNCS // 2
    smooth = [statistics.mean(rate[max(0, i - half):i + half + 1]) for i in range(len(rate))]
    te = [s[1] for s in syncs[:200]]
    second_differences = [te[i + 1] - 2 * te[i] + te[i - 1] for i in range(1, len(te) - 1)]
    sigma = statistics.pstdev(second_differences) / 6 ** 0.5
    noise = random.Random(NOISE_SEED)
    return [(r, round(noise.gauss(0, sigma), 2)) for r in smooth], sigma


def replay(binary, oscillator, trace):
    text = ''.join(f'{rate:.3f} {noise:.2f}\n' for rate, noise in oscillator)
    out = subprocess.run([str(binary), str(WARMUP_SYNCS)], input=text,
                         check=True, capture_output=True, text=True).stdout
    trace.write_text(out)
    return [(float(te), float(tuning), locked == '1')
            for te, tuning, locked in (line.split() for line in out.splitlines())]


def per_onset(result, onsets):
    """For each onset, to the next one: non-locked seconds and peak |time error|."""
    rows = []
    for i, start in enumerate(onsets):
        end = onsets[i + 1] if i + 1 < len(onsets) else start + ONSET_WINDOW_S
        window = [r for k, r in enumerate(result) if start <= k * SYNC_PERIOD_S < end]
        rows.append((sum(not locked for _, _, locked in window) * SYNC_PERIOD_S,
                     max(abs(te) for te, _, _ in window)))
    return rows


def rms(values):
    return (sum(x * x for x in values) / len(values)) ** 0.5


def quiet(result, oscillator, onsets):
    """The stretches without load: before the first onset, and the last 30 s
    before each later one. RMS time error, RMS frequency error of the PHC
    against the grandmaster (the oscillator's rate plus the tuning), and the
    standard deviation of the tuning's Sync-to-Sync steps within a stretch."""
    stretches = [(0, onsets[0] - 1)] + [(t - 30, t - 1) for t in onsets[1:]]
    te, frequency, steps = [], [], []
    for start, end in stretches:
        part = [k for k in range(len(result)) if start <= k * SYNC_PERIOD_S < end]
        te += [result[k][0] for k in part]
        frequency += [oscillator[k][0] + result[k][1] for k in part]
        steps += [result[b][1] - result[a][1] for a, b in zip(part, part[1:])]
    return rms(te), rms(frequency), statistics.pstdev(steps)


def report(name, rows, quiet_figures):
    print(f'{name}: non-locked s / peak |te| ns per onset:',
          ', '.join(f'{s:.1f}/{p:.0f}' for s, p in rows))
    print(f'{name}: quiet stretches: rms te {quiet_figures[0]:.1f} ns, rms frequency error '
          f'{quiet_figures[1]:.2f} ppb, tuning step sd {quiet_figures[2]:.2f} ppb')


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    tree, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    work.mkdir()
    revision = pinned_revision()
    pinned, patched = work / 'pinned', work / 'patched'
    export(tree, revision, pinned)
    export(tree, revision, patched)
    apply_series(patched)

    # The windup test first, on its own: every line but its PASS lines is printed, a FAIL line included, before
    # its result is asserted (the unit run below keeps its output to itself).
    windup = work / 'unit/test_servo_windup'
    subprocess.run(['make', '--no-print-directory', '-C', str(patched / 'tests/linux'), str(windup),
                    f'O={work / "unit"}'], check=True, stdout=subprocess.DEVNULL)
    result = subprocess.run([str(windup)], capture_output=True, text=True)
    for line in result.stdout.splitlines():
        if not line.startswith('PASS '):
            print('windup:', line.strip())
    assert result.returncode == 0, f'test_servo_windup failed (rc {result.returncode}), lines above'

    subprocess.run(['make', '--no-print-directory', '-C', str(patched / 'tests/linux'), 'unit',
                    f'O={work / "unit"}'], check=True, stdout=subprocess.DEVNULL)
    print('PASS the fork\'s unit tests on the patched source')

    onsets, syncs = load_record()
    oscillator, sigma = trajectory(syncs)
    print(f'record: {len(syncs)} Syncs, {len(onsets)} onsets, timestamp noise sigma {sigma:.1f} ns')
    results = {}
    for name, src in (('pinned', pinned), ('patched', patched)):
        build_replay(src, work / f'replay-{name}')
        result = replay(work / f'replay-{name}', oscillator, work / f'trace-{name}.txt')
        results[name] = (per_onset(result, onsets), quiet(result, oscillator, onsets))
        report(name, *results[name])

    onsets_after, quiet_after = results['patched']
    for i, (seconds, peak) in enumerate(onsets_after, 1):
        assert seconds == 0 and peak < PEAK_LIMIT_NS, \
            f'onset {i}: {seconds:.1f} s not locked, peak {peak:.0f} ns (limit 0 s, {PEAK_LIMIT_NS} ns)'
    print(f'PASS with the patches: locked through all {len(onsets)} onsets, peak below {PEAK_LIMIT_NS} ns')
    te_before, frequency_before, steps_before = results['pinned'][1]
    te_after, frequency_after, steps_after = quiet_after
    print(f'note, quiet stretches from the pin to the patches: rms te {te_before:.1f} -> {te_after:.1f} ns, '
          f'rms frequency error {frequency_before:.2f} -> {frequency_after:.2f} ppb, '
          f'tuning step sd {steps_before:.2f} -> {steps_after:.2f} ppb')

if __name__ == '__main__':
    main()
