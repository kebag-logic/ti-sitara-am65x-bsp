#!/usr/bin/env python3
"""Rank built-in initcalls and device probes in one PB2 initcall_debug dmesg."""
import argparse
import re
from collections import Counter
from pathlib import Path

STAMP = re.compile(r"\[\s*(\d+\.\d+)\]")
RESULT = re.compile(r"\b(initcall|probe of) (\S+) returned (-?\d+) after (\d+) usecs\b")


def report(lines, limit):
    rows = []
    kernels = 0
    init = None
    for line in lines:
        stamp = STAMP.search(line)
        if not stamp:
            continue
        message = line[stamp.end():]
        when = float(stamp[1])
        if "Linux version " in message:
            kernels += 1
        if "Run /sbin/init as init process" in message:
            if init is not None:
                raise ValueError("multiple /sbin/init markers")
            init = when
        match = RESULT.search(message)
        if match and init is None:
            kind, name, rc, usec = match.groups()
            rows.append((kind, name, int(rc), int(usec), when))
    if kernels != 1 or init is None or not any(r[0] == "initcall" for r in rows):
        raise ValueError("need one complete timestamped boot with initcall_debug through /sbin/init")
    print(f"Run /sbin/init at k{init:.6f} s")
    for kind in ("initcall", "probe of"):
        group = [r for r in rows if r[0] == kind]
        print(f"\n{kind} ({len(group)} returns), longest first")
        print("   end_k_s   elapsed_ms    rc  symbol/device")
        for _, name, rc, usec, when in sorted(group, key=lambda r: -r[3])[:limit]:
            print(f"{when:10.6f} {usec / 1000:12.3f} {rc:5d}  {name}")
    deferred = Counter(name for kind, name, rc, _, _ in rows
                       if kind == "probe of" and abs(rc) == 517)
    print("\nObserved EPROBE_DEFER returns (device, count)")
    for name, count in deferred.most_common():
        print(name, count)
    if not deferred:
        print("none logged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dmesg", type=Path)
    parser.add_argument("--top", type=int, default=25)
    args = parser.parse_args()
    if args.top < 1:
        parser.error("--top must be positive")
    try:
        with args.dmesg.open(errors="replace") as stream:
            report(stream, args.top)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
