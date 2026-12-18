#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""Unit tests for trace-skip-analyze.py built from synthetic ftrace traces.

Covers the skip report (softirq hold, hard IRQ, preempting thread, the talker
serving a softirq itself), marker-less and gzipped traces, timerlat mode, a
trace with no talker and an anchor on another thread. Standard library only.
"""
import contextlib
import gzip
import importlib.util
import io
import os
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tsa', os.path.join(_HERE, 'trace-skip-analyze.py'))
tsa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tsa)

T300 = 10_037_500  # us, the skipped slot's base time
TALKER = ('milan-talker', 456, 29)
IDLE = ('<idle>', 0)
NAPI = ('napi/eth0-tx3', 412, 28)
HOG = ('milan-hog', 777, 19)
TIMERLAT = ('timerlat/1', 1034, 4)


def line(comm, pid, cpu, flags, t_us, rest):
    """One ftrace line; t_us is microseconds, rest is "EVENT: BODY" or timerlat text."""
    return (f'{comm + "-" + str(pid):>24} [{cpu:03d}] {flags} '
            f'{t_us // 1_000_000}.{t_us % 1_000_000:06d}: {rest}')


def sw(pc, pp, ppr, ps, nc, np, npr):
    return (f'sched_switch: prev_comm={pc} prev_pid={pp} prev_prio={ppr} '
            f'prev_state={ps} ==> next_comm={nc} next_pid={np} next_prio={npr}')


def wk(c, p, pr):
    return f'sched_wakeup: comm={c} pid={p} prio={pr} target_cpu=001'


def hr_in():
    return 'hrtimer_expire_entry: hrtimer=00000000aa function=hrtimer_wakeup now=1'


def hr_out():
    return 'hrtimer_expire_exit: hrtimer=00000000aa'


def background(skip_slots):
    """The talker's periodic slots on CPU 1, minus skip_slots, as (t_us, line) pairs."""
    out = []
    ic, ip = IDLE
    tc, tp, tpr = TALKER
    for k in range(400):
        if k in skip_slots:
            continue
        t = 10_000_000 + 125 * k
        out.append((t, line(ic, ip, 1, 'd.h1.', t, hr_in())))
        out.append((t + 1, line(ic, ip, 1, 'd.h2.', t + 1, wk(tc, tp, tpr))))
        out.append((t + 2, line(ic, ip, 1, 'd.h1.', t + 2, hr_out())))
        out.append((t + 3, line(ic, ip, 1, 'd..2.', t + 3, sw('swapper/1', 0, 120, 'R', tc, tp, tpr))))
        out.append((t + 33, line(tc, tp, 1, 'd..2.', t + 33, sw(tc, tp, tpr, 'S', 'swapper/1', 0, 120))))
    return out


def marker(t_us):
    """The trace-skip trigger marker on CPU 0 at t_us + 20000."""
    t = t_us + 20_000
    return (t, line('trace-skip-trig', 900, 0, '.....', t,
                    'tracing_mark_write: trace-skip-trigger: talker=0 skipped=0->1 '
                    'detect_mono_ns=1 late_last_ns=1'))


def case_a(with_marker=True):
    """Softirq NET_RX held CPU 1: IPI, then napi serves the softirq across the skip."""
    t = T300
    ic, ip = IDLE
    nc, np, nprio = NAPI
    tc, tp, tpr = TALKER
    entries = background({300, 301})
    entries += [
        (t - 40, line(ic, ip, 1, 'd.h1.', t - 40, 'ipi_entry: (Function call interrupts)')),
        (t - 39, line(ic, ip, 1, 'd.h2.', t - 39, wk(nc, np, nprio))),
        (t - 38, line(ic, ip, 1, 'd.h1.', t - 38, 'ipi_exit: (Function call interrupts)')),
        (t - 37, line(ic, ip, 1, 'd..2.', t - 37, sw('swapper/1', 0, 120, 'R', nc, np, nprio))),
        (t - 30, line(nc, np, 1, 'b...1', t - 30, 'softirq_raise: vec=3 [action=NET_RX]')),
        (t - 25, line(nc, np, 1, 'b.s.1', t - 25, 'softirq_entry: vec=3 [action=NET_RX]')),
        (t, line(nc, np, 1, 'd.H.1', t, hr_in())),
        (t + 1, line(nc, np, 1, 'd.H2.', t + 1, wk(tc, tp, tpr))),
        (t + 2, line(nc, np, 1, 'd.H.1', t + 2, hr_out())),
        (t + 120, line(nc, np, 1, 'b.s.1', t + 120, 'softirq_exit: vec=3 [action=NET_RX]')),
        (t + 125, line(nc, np, 1, 'd..2.', t + 125, sw(nc, np, nprio, 'S', tc, tp, tpr))),
        (t + 155, line(tc, tp, 1, 'd..2.', t + 155, sw(tc, tp, tpr, 'S', 'swapper/1', 0, 120))),
    ]
    if with_marker:
        entries.append(marker(t))
    return entries


def case_b():
    """Hard IRQ 45 dma-tx on idle holds CPU 1 across the skip."""
    t = T300
    ic, ip = IDLE
    tc, tp, tpr = TALKER
    entries = background({300, 301})
    entries += [
        (t, line(ic, ip, 1, 'd.h1.', t, hr_in())),
        (t + 1, line(ic, ip, 1, 'd.h2.', t + 1, wk(tc, tp, tpr))),
        (t + 2, line(ic, ip, 1, 'd.h1.', t + 2, hr_out())),
        (t + 2, line(ic, ip, 1, 'd.h1.', t + 2, 'irq_handler_entry: irq=45 name=dma-tx')),
        (t + 132, line(ic, ip, 1, 'd.h1.', t + 132, 'irq_handler_exit: irq=45 ret=handled')),
        (t + 133, line(ic, ip, 1, 'd..2.', t + 133, sw('swapper/1', 0, 120, 'R', tc, tp, tpr))),
        (t + 160, line(tc, tp, 1, 'd..2.', t + 160, sw(tc, tp, tpr, 'S', 'swapper/1', 0, 120))),
    ]
    entries.append(marker(t))
    return entries


def case_c():
    """milan-hog (FIFO 80) preempts idle and holds CPU 1 across the skip."""
    t = T300
    ic, ip = IDLE
    tc, tp, tpr = TALKER
    hc, hp, hprio = HOG
    entries = background({300, 301})
    entries += [
        (t - 10, line(ic, ip, 1, 'd..2.', t - 10, sw('swapper/1', 0, 120, 'R', hc, hp, hprio))),
        (t, line(hc, hp, 1, 'd.h1.', t, hr_in())),
        (t + 1, line(hc, hp, 1, 'd.h2.', t + 1, wk(tc, tp, tpr))),
        (t + 2, line(hc, hp, 1, 'd.h1.', t + 2, hr_out())),
        (t + 111, line(hc, hp, 1, 'd..2.', t + 111, sw(hc, hp, hprio, 'S', tc, tp, tpr))),
        (t + 140, line(tc, tp, 1, 'd..2.', t + 140, sw(tc, tp, tpr, 'S', 'swapper/1', 0, 120))),
    ]
    entries.append(marker(t))
    return entries


def case_d():
    """The talker serves a TIMER softirq itself; its inline work beats its wait."""
    t = T300
    ic, ip = IDLE
    tc, tp, tpr = TALKER
    entries = background({300, 301})
    entries += [
        (t, line(ic, ip, 1, 'd.h1.', t, hr_in())),
        (t + 1, line(ic, ip, 1, 'd.h2.', t + 1, wk(tc, tp, tpr))),
        (t + 2, line(ic, ip, 1, 'd.h1.', t + 2, hr_out())),
        (t + 3, line(ic, ip, 1, 'd..2.', t + 3, sw('swapper/1', 0, 120, 'R', tc, tp, tpr))),
        (t + 10, line(tc, tp, 1, 'b.s.1', t + 10, 'softirq_entry: vec=1 [action=TIMER]')),
        (t + 150, line(tc, tp, 1, 'b.s.1', t + 150, 'softirq_exit: vec=1 [action=TIMER]')),
        (t + 160, line(tc, tp, 1, 'd..2.', t + 160, sw(tc, tp, tpr, 'S', 'swapper/1', 0, 120))),
    ]
    entries.append(marker(t))
    return entries


def case_g():
    """A timerlat save: two thread samples, the last one 151 us late."""
    lc, lp, lprio = TIMERLAT
    return [
        (19_999_000, line(IDLE[0], IDLE[1], 1, 'd..2.', 19_999_000,
                          sw('swapper/1', 0, 120, 'R', lc, lp, lprio))),
        (19_999_003, line(lc, lp, 1, '....1', 19_999_003, '#6 context thread timer_latency 3000 ns')),
        (19_999_010, line(lc, lp, 1, 'd..2.', 19_999_010, sw(lc, lp, lprio, 'S', 'swapper/1', 0, 120))),
        (20_000_000, line(IDLE[0], IDLE[1], 1, 'd..2.', 20_000_000,
                          sw('swapper/1', 0, 120, 'R', HOG[0], HOG[1], HOG[2]))),
        (20_000_050, line(HOG[0], HOG[1], 1, 'd.h1.', 20_000_050,
                          '#7 context irq timer_latency 1200 ns')),
        (20_000_200, line(HOG[0], HOG[1], 1, 'd..2.', 20_000_200,
                          sw(HOG[0], HOG[1], HOG[2], 'S', lc, lp, lprio))),
        (20_000_201, line(lc, lp, 1, '....1', 20_000_201, '#7 context thread timer_latency 151000 ns')),
    ]


class TestTraceSkipAnalyze(unittest.TestCase):

    def run_main(self, entries, gz=False, extra=()):
        """Write the trace to a temp dir, run tsa.main on it, return (rc, output)."""
        entries = sorted(entries, key=lambda e: e[0])
        text = '# tracer: nop\n#\n' + '\n'.join(text for _, text in entries)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'skip-1.trace' + ('.gz' if gz else ''))
            if gz:
                with gzip.open(path, 'wt') as f:
                    f.write(text)
            else:
                with open(path, 'w') as f:
                    f.write(text)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = tsa.main(list(extra) + [path])
        return rc, buf.getvalue()

    def test_a_softirq_hold(self):
        rc, out = self.run_main(case_a())
        self.assertEqual(rc, 0)
        self.assertIn('skip: the talker waited 124.0 us', out)
        self.assertIn('Longest non-talker work: softirq NET_RX (vec 3), '
                      'run by napi/eth0-tx3 (pid 412, FIFO 71): 143.0 us', out)
        self.assertIn('softirq NET_RX (vec 3), run by napi/eth0-tx3 (pid 412, FIFO 71) 118.0 us', out)
        self.assertIn('waits of 100 us or more in that span: 1', out)

    def test_b_hard_irq_on_idle(self):
        rc, out = self.run_main(case_b())
        self.assertEqual(rc, 0)
        self.assertIn('skip: the talker waited 132.0 us', out)
        self.assertIn('Longest non-talker work: irq 45 dma-tx, on idle: 130.0 us', out)

    def test_c_higher_priority_thread(self):
        rc, out = self.run_main(case_c())
        self.assertEqual(rc, 0)
        self.assertIn('skip: the talker waited 110.0 us', out)
        self.assertIn('Longest non-talker work: thread milan-hog (pid 777, FIFO 80): 119.0 us', out)

    def test_d_talker_serves_softirq_itself(self):
        rc, out = self.run_main(case_d())
        self.assertEqual(rc, 0)
        self.assertIn('skip: the talker ran softirq TIMER (vec 1) itself for 140.0 us', out)
        self.assertIn('Longest non-talker work: softirq TIMER (vec 1), '
                      'run by milan-talker (pid 456, FIFO 70): 140.0 us', out)

    def test_e_no_marker(self):
        rc, out = self.run_main(case_a(with_marker=False))
        self.assertEqual(rc, 0)
        self.assertIn('skip: the talker waited 124.0 us', out)
        self.assertIn('Longest non-talker work: softirq NET_RX (vec 3), '
                      'run by napi/eth0-tx3 (pid 412, FIFO 71): 143.0 us', out)

    def test_f_gzip(self):
        _, out_a = self.run_main(case_a())
        _, out_f = self.run_main(case_a(), gz=True)
        self.assertEqual(out_f.splitlines()[1:], out_a.splitlines()[1:])

    def test_g_timerlat(self):
        rc, out = self.run_main(case_g(), extra=['--timerlat'])
        self.assertEqual(rc, 0)
        self.assertIn('timerlat thread: 2 samples, max 151.0 us', out)
        self.assertIn('anchor: the timerlat thread on CPU 1 ran 151.0 us late', out)
        self.assertIn('Longest non-talker work: thread milan-hog (pid 777, FIFO 80): 200.0 us', out)

    def test_h_no_talker(self):
        rc, out = self.run_main([case_g()[0]])
        self.assertEqual(rc, 1)
        self.assertIn('no thread named milan-talker', out)

    def test_i_anchor_on_another_thread(self):
        rc, out = self.run_main(case_a(), extra=['--pid', '412'])
        self.assertEqual(rc, 0)
        self.assertIn('hold: napi/eth0-tx3 (pid 412) ran softirq NET_RX (vec 3) itself for 143.0 us', out)
        self.assertIn('Longest work besides napi/eth0-tx3 (pid 412): softirq NET_RX (vec 3)', out)


if __name__ == '__main__':
    unittest.main()