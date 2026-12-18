#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""What held CPU 1 before a talker skip, from a buffer frozen by trace-skip.sh.

Reads the saved trace (text, gzip or not) of the trace kernel's events
(trace-skip.sh setup). Finds the skip: the talker's longest wait to run in
the SEARCH_MS before the trigger's marker (woken, or preempted, until it is
switched in). Prints the timeline of the talker's CPU in the WINDOW_US before
the talker ran, then the work that CPU did in that window, by time on the CPU:
each softirq, IRQ handler, IPI, hrtimer callback, workqueue item and thread
slice, its own time (nested work subtracted), and names the longest one that
is not the talker's own run.

With --timerlat it reads a timerlat save instead: the anchor is the largest
thread latency of the timerlat thread, the wait its latency.

Times are microseconds; t = 0 is when the talker (or the timerlat thread) ran.
"""
import argparse
import gzip
import re
import sys
from collections import Counter

PREFIX = re.compile(r'^\s*(?P<comm>.*?)-(?P<pid>\d+)\s+(?:\(\s*[-\d]+\)\s+)?\[(?P<cpu>\d+)\]\s+'
                    r'(?:(?P<flags>[^\s:]+)\s+)?(?P<ts>\d+)\.(?P<frac>\d+):\s+(?P<rest>.*)$')
EVENT = re.compile(r'^(?P<name>\w+):\s?(?P<body>.*)$')
TIMERLAT = re.compile(r'^#(?P<seq>\d+)\s+context\s+(?P<ctx>irq|thread)\s+timer_latency\s+(?P<ns>\d+) ns')
SWITCH = re.compile(r'prev_comm=(?P<pc>.*?) prev_pid=(?P<pp>\d+) prev_prio=(?P<ppr>\d+) prev_state=(?P<ps>\S+) '
                    r'==> next_comm=(?P<nc>.*?) next_pid=(?P<np>\d+) next_prio=(?P<npr>\d+)')
WAKEUP = re.compile(r'comm=(?P<c>.*?) pid=(?P<p>\d+) prio=(?P<pr>\d+)(?: target_cpu=(?P<t>\d+))?')
IRQ_ENTRY = re.compile(r'irq=(?P<irq>\d+) name=(?P<name>.*)$')
IRQ_EXIT = re.compile(r'irq=(?P<irq>\d+) ret=')
SOFTIRQ = re.compile(r'vec=(?P<vec>\d+) \[action=(?P<name>\w+)\]')
HRTIMER = re.compile(r'hrtimer=(?P<ptr>\S+)(?: function=(?P<fn>\S+))?')
IPI = re.compile(r'\((?P<reason>.*)\)')
WORK = re.compile(r'work struct (?P<ptr>\S+): function (?P<fn>\S+)')
MARKER = 'trace-skip-trigger:'


class Event:
    __slots__ = ('ts', 'cpu', 'pid', 'comm', 'flags', 'name', 'body', 'line')

    def __init__(self, ts, cpu, pid, comm, flags, name, body, line):
        self.ts, self.cpu, self.pid, self.comm = ts, cpu, pid, comm
        self.flags, self.name, self.body, self.line = flags, name, body, line

    @property
    def hard(self):
        """Recorded in hard interrupt context (the flags' hardirq/softirq column)."""
        return self.flags is not None and len(self.flags) > 2 and self.flags[2] in 'hHzZ'


def read_events(path):
    opener = gzip.open if path.endswith('.gz') else open
    events = []
    with opener(path, 'rt', errors='replace') as f:
        for line in f:
            m = PREFIX.match(line)
            if not m:
                continue
            ts = int(m['ts']) * 1_000_000_000 + int((m['frac'] + '000000000')[:9])
            rest = m['rest']
            t = TIMERLAT.match(rest)
            e = EVENT.match(rest)
            if t:
                name, body = 'timerlat', rest
            elif e:
                name, body = e['name'], e['body']
            else:
                continue
            events.append(Event(ts, int(m['cpu']), int(m['pid']), m['comm'], m['flags'], name, body,
                                line.rstrip('\n')))
    events.sort(key=lambda ev: ev.ts)
    return events


def prio_text(prio):
    if prio is None:
        return '?'
    return f'FIFO {99 - prio}' if prio < 100 else f'nice {prio - 120}'


class Item:
    """One piece of work on the CPU: a thread slice or something nested in it."""

    def __init__(self, kind, label, key, pid, comm, start):
        self.kind, self.label, self.key = kind, label, key
        self.pid, self.comm, self.start, self.end = pid, comm, start, None
        self.self_ns = {}

    def add(self, window, ns):
        if ns > 0:
            self.self_ns[window] = self.self_ns.get(window, 0) + ns


def overlap(a, b, w):
    return max(0, min(b, w[1]) - max(a, w[0]))


def sweep(cpu_events, end, windows, prio):
    """Attribute the CPU's time up to END to the work running, per window.

    Hard-interrupt work nests on a per-CPU stack; softirqs, threaded handlers,
    soft hrtimers and workqueue items nest on their thread's own stack, so a
    softirq preempted on PREEMPT_RT stays with the thread that serves it.
    """
    items = []
    hard = []
    stacks = {}
    cur = None
    last = None

    def thread_item(ev_pid, comm, ts):
        it = Item('thread', comm, ev_pid, ev_pid, comm, ts)
        items.append(it)
        return it

    def active():
        if hard:
            return hard[-1]
        st = stacks.get(cur.pid) if cur else None
        return st[-1] if st else cur

    def push(stack, kind, label, key, ev):
        it = Item(kind, label, key, cur.pid if cur else ev.pid, cur.comm if cur else ev.comm, ev.ts)
        items.append(it)
        stack.append(it)

    def pop(stack, kind, key, ts):
        for i in range(len(stack) - 1, -1, -1):
            if stack[i].kind == kind and stack[i].key == key:
                stack[i].end = ts
                del stack[i:]
                return

    for ev in cpu_events:
        if ev.ts > end:
            break
        if cur is None:
            cur = thread_item(ev.pid, ev.comm, ev.ts)
        if last is not None:
            a = active()
            for w in windows:
                a.add(w, overlap(last, ev.ts, w))
        last = ev.ts
        own = stacks.setdefault(cur.pid, [])
        n = ev.name
        if n == 'sched_switch':
            m = SWITCH.search(ev.body)
            if not m:
                continue
            prio[int(m['pp'])] = int(m['ppr'])
            prio[int(m['np'])] = int(m['npr'])
            cur.end = ev.ts
            cur = thread_item(int(m['np']), m['nc'], ev.ts)
        elif n == 'irq_handler_entry':
            m = IRQ_ENTRY.search(ev.body)
            if m:
                push(hard if ev.hard else own, 'irq', f'{m["irq"]} {m["name"]}', m['irq'], ev)
        elif n == 'irq_handler_exit':
            m = IRQ_EXIT.search(ev.body)
            if m:
                pop(hard if ev.hard else own, 'irq', m['irq'], ev.ts)
        elif n == 'softirq_entry':
            m = SOFTIRQ.search(ev.body)
            if m:
                push(own, 'softirq', f'{m["name"]} (vec {m["vec"]})', m['vec'], ev)
        elif n == 'softirq_exit':
            m = SOFTIRQ.search(ev.body)
            if m:
                pop(own, 'softirq', m['vec'], ev.ts)
        elif n == 'hrtimer_expire_entry':
            m = HRTIMER.search(ev.body)
            if m:
                push(hard if ev.hard else own, 'hrtimer', m['fn'] or m['ptr'], m['ptr'], ev)
        elif n == 'hrtimer_expire_exit':
            m = HRTIMER.search(ev.body)
            if m:
                pop(hard if ev.hard else own, 'hrtimer', m['ptr'], ev.ts)
        elif n == 'ipi_entry':
            m = IPI.search(ev.body)
            push(hard, 'ipi', m['reason'] if m else ev.body, 'ipi', ev)
        elif n == 'ipi_exit':
            pop(hard, 'ipi', 'ipi', ev.ts)
        elif n == 'workqueue_execute_start':
            m = WORK.search(ev.body)
            if m:
                push(own, 'work', m['fn'], m['ptr'], ev)
        elif n == 'workqueue_execute_end':
            m = WORK.search(ev.body)
            if m:
                pop(own, 'work', m['ptr'], ev.ts)
        elif n == 'sched_wakeup':
            m = WAKEUP.search(ev.body)
            if m:
                prio[int(m['p'])] = int(m['pr'])
    if last is not None and cur is not None:
        a = active()
        for w in windows:
            a.add(w, overlap(last, end, w))
    for it in items:
        if it.end is None:
            it.end = end
    return items


def talker_waits(events, cpu, pids, lo, hi):
    """(woken or preempted at, switched in at, pid) of the talker threads on CPU, switched in within [lo, hi].

    A wakeup is recorded on the CPU that wakes the thread; its target_cpu says where it will run.
    """
    runnable = {}
    waits = []
    for ev in events:
        if ev.ts > hi:
            break
        if ev.name == 'sched_wakeup':
            m = WAKEUP.search(ev.body)
            if m and int(m['p']) in pids and int(m['t'] if m['t'] is not None else ev.cpu) == cpu:
                runnable.setdefault(int(m['p']), ev.ts)
        elif ev.name == 'sched_switch' and ev.cpu == cpu:
            m = SWITCH.search(ev.body)
            if not m:
                continue
            pp, np = int(m['pp']), int(m['np'])
            if pp in pids and m['ps'].startswith('R'):
                runnable[pp] = ev.ts
            if np in pids:
                t0 = runnable.pop(np, None)
                if t0 is not None and ev.ts >= lo:
                    waits.append((t0, ev.ts, np))
    return waits


def us(ns):
    return ns / 1000.0


def describe(it, prio):
    """The work, and for nested work the thread that ran it."""
    if it.kind == 'thread':
        return 'idle' if it.pid == 0 else f'thread {it.label} (pid {it.pid}, {prio_text(prio.get(it.pid))})'
    if it.pid == 0:
        return f'{it.kind} {it.label}, on idle'
    return f'{it.kind} {it.label}, run by {it.comm} (pid {it.pid}, {prio_text(prio.get(it.pid))})'


def report(events, args, out):
    talker_pids = set()
    for ev in events:
        if ev.name == 'sched_switch':
            m = SWITCH.search(ev.body)
            if m:
                for c, p in ((m['pc'], m['pp']), (m['nc'], m['np'])):
                    if c == args.talker_comm:
                        talker_pids.add(int(p))
    marker = next((ev for ev in reversed(events) if ev.name == 'tracing_mark_write' and MARKER in ev.body), None)
    print(f'trace: {args.trace} ({len(events)} events)', file=out)
    if marker:
        print(f'marker: {marker.body.strip()} (at {marker.ts / 1e9:.6f})', file=out)
    if args.timerlat:
        return report_timerlat(events, args, out)
    who, tag, longest = 'the talker', 'skip', 'Longest non-talker work'
    if args.pid:
        # another thread as the anchor, e.g. the class A TX NAPI thread for late PDUs without a skip
        talker_pids = set(args.pid)
        comms = {int(m['np']): m['nc'] for m in (SWITCH.search(ev.body) for ev in events
                                                  if ev.name == 'sched_switch') if m}
        who = ', '.join(f'{comms.get(p, "?")} (pid {p})' for p in sorted(talker_pids))
        tag, longest = 'hold', f'Longest work besides {who}'
    elif not talker_pids:
        print(f'no thread named {args.talker_comm} in the trace', file=out)
        return 1
    cpus = Counter(ev.cpu for ev in events if ev.name == 'sched_switch' and ev.pid in talker_pids)
    cpu = args.cpu if args.cpu is not None else (cpus.most_common(1)[0][0] if cpus else 1)
    cpu_events = [ev for ev in events if ev.cpu == cpu]
    if not cpu_events:
        print(f'no events on CPU {cpu}', file=out)
        return 1
    hi = marker.ts if marker else cpu_events[-1].ts
    lo = hi - args.search_ms * 1_000_000
    print(f'coverage: CPU {cpu} from {cpu_events[0].ts / 1e9:.6f} to {cpu_events[-1].ts / 1e9:.6f} '
          f'({us(cpu_events[-1].ts - cpu_events[0].ts) / 1e6:.3f} s)', file=out)
    pids = '' if args.pid else f', pid {", ".join(map(str, sorted(talker_pids)))}'
    print(f'anchor: {who}{pids}, on CPU {cpu}', file=out)
    waits = sorted(talker_waits(events, cpu, talker_pids, lo, hi), key=lambda w: w[1] - w[0], reverse=True)
    # the other way a talker is late: it serves softirq (or other) work itself, inline (B1R section 3)
    span = (lo, hi)
    inline = sorted((it for it in sweep(cpu_events, hi, [span], {}) if it.pid in talker_pids
                     and it.kind != 'thread' and it.end >= lo), key=lambda it: it.self_ns.get(span, 0), reverse=True)
    if not waits and not inline:
        print(f'no wake of {who} in the {args.search_ms} ms before the marker', file=out)
        return 1
    wait_ns = waits[0][1] - waits[0][0] if waits else -1
    held = [w for w in waits if w[1] - w[0] >= args.hold_us * 1000]
    if inline and inline[0].self_ns.get(span, 0) > wait_ns:
        it = inline[0]
        w0, run = it.start, it.end
        print(f'{tag}: {who} ran {it.kind} {it.label} itself for {us(it.self_ns[span]):.1f} us on CPU {cpu}, '
              f'from {w0 / 1e9:.6f} to {run / 1e9:.6f} (more than its longest wait to run, '
              f'{us(max(wait_ns, 0)):.1f} us)', file=out)
    else:
        w0, run, _ = waits[0]
        nxt = f'; next largest {us(waits[1][1] - waits[1][0]):.1f} us' if len(waits) > 1 else ''
        print(f'{tag}: {who} waited {us(run - w0):.1f} us to run on CPU {cpu}: runnable at {w0 / 1e9:.6f}, '
              f'ran at {run / 1e9:.6f} (the largest of {len(waits)} waits in the {args.search_ms} ms before '
              f'the marker{nxt})', file=out)
    print(f'waits of {args.hold_us} us or more in that span: {len(held)}', file=out)
    return analyse_window(events, cpu, cpu_events, w0, run, args, out, talker_pids, who, longest)


def report_timerlat(events, args, out):
    lat = [(int(TIMERLAT.match(ev.body)['ns']), TIMERLAT.match(ev.body)['ctx'], ev) for ev in events
           if ev.name == 'timerlat']
    if not lat:
        print('no timerlat events', file=out)
        return 1
    for ctx in ('irq', 'thread'):
        vals = sorted(v for v, c, _ in lat if c == ctx)
        if vals:
            p99 = vals[min(len(vals) - 1, int(len(vals) * 0.99))]
            print(f'timerlat {ctx}: {len(vals)} samples, max {vals[-1] / 1000:.1f} us, p99 {p99 / 1000:.1f} us',
                  file=out)
    thread = [x for x in lat if x[1] == 'thread']
    if not thread:
        return 1
    ns, _, ev = max(thread, key=lambda x: x[0])
    cpu = ev.cpu
    cpu_events = [e for e in events if e.cpu == cpu]
    print(f'anchor: the timerlat thread on CPU {cpu} ran {ns / 1000:.1f} us late at {ev.ts / 1e9:.6f}', file=out)
    return analyse_window(events, cpu, cpu_events, ev.ts - ns, ev.ts, args, out, {ev.pid}, 'the timerlat thread',
                          'Longest non-talker work')


def analyse_window(events, cpu, cpu_events, w0, run, args, out, own_pids, own_name, longest):
    win = (run - args.window_us * 1000, run)
    hold = (w0, run)
    prio = {}
    items = sweep(cpu_events, run, [win, hold], prio)
    print(f'\nCPU {cpu}, the {args.window_us} us before {own_name} ran (t = 0 at {run / 1e9:.6f}; '
          f'{own_name} runnable from {us(w0 - run):.1f} us):', file=out)
    for ev in cpu_events:
        if win[0] <= ev.ts <= win[1]:
            print(f'{us(ev.ts - run):9.1f}  {ev.line.strip()}', file=out)
    own = [it for it in items if it.kind == 'thread' and it.pid in own_pids]
    rows = [it for it in items if it.self_ns.get(win, 0) > 0 and it not in own]
    rows.sort(key=lambda it: it.self_ns.get(win, 0), reverse=True)
    print(f'\nWork on CPU {cpu} in the window, by time on the CPU ({own_name}\'s own run left out):', file=out)
    print(f'{"on CPU us":>9} {"wall us":>8} {"from":>8} {"to":>8}  work', file=out)
    for it in rows[:args.top]:
        wall = overlap(it.start, it.end, win)
        print(f'{us(it.self_ns[win]):9.1f} {us(wall):8.1f} {us(max(it.start, win[0]) - run):8.1f} '
              f'{us(min(it.end, win[1]) - run):8.1f}  {describe(it, prio)}', file=out)
    print(f'{us(sum(it.self_ns.get(win, 0) for it in own)):9.1f} {"":>8} {"":>8} {"":>8}  {own_name}\'s own run',
          file=out)
    work = [it for it in rows if not (it.kind == 'thread' and it.pid == 0)]
    if not work:
        print(f'\nno work on CPU {cpu} in the window but {own_name}\'s own run and idle', file=out)
        return 0
    top = work[0]
    print(f'\n{longest}: {describe(top, prio)}: {us(top.self_ns[win]):.1f} us on CPU {cpu} '
          f'(from {us(max(top.start, win[0]) - run):.1f} to {us(min(top.end, win[1]) - run):.1f} us)', file=out)
    during = sorted((it for it in items if it.self_ns.get(hold, 0) > 0 and it not in own),
                    key=lambda it: it.self_ns[hold], reverse=True)
    parts = [f'{describe(it, prio)} {us(it.self_ns[hold]):.1f} us' for it in during[:5]]
    print(f'In the hold ({us(run - w0):.1f} us before {own_name} ran), CPU {cpu} ran: '
          f'{"; ".join(parts) or "nothing"}', file=out)
    for c in args.context_cpus:
        ctx = [ev for ev in events if ev.cpu == c and win[0] <= ev.ts <= win[1]]
        counts = Counter(ev.name for ev in ctx)
        print(f'CPU {c} in the window: {len(ctx)} events'
              + (': ' + ', '.join(f'{n} {k}' for n, k in counts.most_common()) if ctx else ''), file=out)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('trace', help='skip-N.trace.gz or timerlat-*.trace.gz (or the text)')
    p.add_argument('--cpu', type=int, help="the CPU to analyse (default: the talker's)")
    p.add_argument('--window-us', type=int, default=500, help='timeline before the talker ran (500)')
    p.add_argument('--search-ms', type=int, default=200, help='where to look for the skip before the marker (200)')
    p.add_argument('--hold-us', type=int, default=100, help='waits counted as holds (100)')
    p.add_argument('--talker-comm', default='milan-talker')
    p.add_argument('--pid', type=int, action='append',
                   help='anchor on this thread instead of the talker (repeatable), e.g. the class A TX NAPI thread')
    p.add_argument('--top', type=int, default=15, help='rows of the work table (15)')
    p.add_argument('--context-cpus', type=lambda s: [int(x) for x in s.split(',') if x], default=[0, 2],
                   help='CPUs summarised for context (0,2)')
    p.add_argument('--timerlat', action='store_true', help='a timerlat save')
    args = p.parse_args(argv)
    return report(read_events(args.trace), args, sys.stdout)


if __name__ == '__main__':
    sys.exit(main())
