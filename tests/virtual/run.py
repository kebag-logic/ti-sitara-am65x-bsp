#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Boot a built BSP bundle or image under QEMU and run the control-plane smoke set.

usage: run.py smoke INPUT [--work DIR] [--report DIR] [--boot-timeout S] [--require CHECK,...]
       run.py boot INPUT [--work DIR]        an interactive root console (Ctrl-A X quits)
       run.py prepare INPUT [--work DIR]     only make the root disk and kernel

INPUT is a RAUC bundle, a root file system tarball or an SD card image (see
image.py). smoke exits 0 when no check FAILs, 1 when one does, 2 when the
input or QEMU cannot give a guest; prepare exits 2 the same way. boot exits
0 when QEMU ends normally (Ctrl-A X, or the guest powers off) and 2 when it
cannot start, exits with an error status or is killed by a signal. Every
exit 2 prints one line of reason; a usage error, an unknown --require name
included, exits 2 before anything is prepared. A SKIP names what the image lacks, or the earlier check
whose FAIL it waits on; --require turns the named checks' SKIP into FAIL (all:
every check).
docs/virtual-testing.md says what a PASS here proves and what it cannot
(requirements VT-1 and VT-2 there).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # the checkout stays free of generated files
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import checks  # noqa: E402  (after the path above)
import image  # noqa: E402
import machine  # noqa: E402

CHECKS = checks.SmokeSet.CHECKS


def report(results: list[checks.Result], out: Path, meta: dict) -> None:
    """smoke.json and smoke.md in out, and the table on stdout.

    A detail can quote guest output, so it passes the console log's redaction.
    """
    for r in results:
        r.detail = machine.redact(r.detail.encode()).decode()
    rows = [f"| {r.name} | {r.verdict} | {r.detail.splitlines()[0] if r.detail else ''} |"
            for r in results]
    table = "\n".join(["| check | verdict | detail |", "|---|---|---|", *rows])
    (out / "smoke.json").write_text(json.dumps(
        {**meta, "results": [r.__dict__ for r in results]}, indent=1) + "\n")
    lines = [f"# Virtual smoke set: {meta['input']}", "",
             f"Input sha256 `{meta['input_sha256']}`, kernel {meta['kernel_source']}, "
             f"release `{meta.get('release', '?')}`.", "", table, ""]
    for r in results:
        if r.verdict == "FAIL" and "\n" in r.detail:
            lines += [f"## {r.name}", "", "```text", r.detail, "```", ""]
    (out / "smoke.md").write_text("\n".join(lines))
    print(table)


def required(spec: str) -> set[str]:
    """The checks --require names ('all' is every check).

    argparse calls it on the argument, so an unknown name is a usage error
    (exit 2) before any input is prepared.
    """
    names = set(CHECKS) if spec == "all" else {n for n in spec.split(",") if n}
    unknown = names - set(CHECKS)
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown checks {sorted(unknown)}; known: {', '.join(CHECKS)}")
    return names


def smoke(args, guest: image.Guest) -> int:
    """Boot the guest, run every check, write the report; the exit status (module docstring)."""
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.report) if args.report else guest.root_disk.parent / f"smoke-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    meta = {"input": Path(args.input).name, "input_sha256": image.sha256_file(Path(args.input)),
            "kind": guest.kind, "kernel_source": guest.kernel_source}
    try:
        vm = machine.Machine(guest, out, args.append)
        vm.start()
    except (machine.MachineError, OSError) as error:
        print(f"smoke: {error}", file=sys.stderr)
        return 2
    with vm:
        try:
            meta["release"] = vm.wait_ready(args.boot_timeout)
        except machine.MachineError as error:
            print(f"smoke: the guest never became ready: {error}", file=sys.stderr)
            return 2
        results = checks.SmokeSet(vm).run()
    for r in results:
        if r.verdict == "SKIP" and r.name in args.require:
            r.verdict, r.detail = "FAIL", f"required, but skipped: {r.detail}"
    report(results, out, meta)
    print(f"report: {out}")
    return 1 if any(r.verdict == "FAIL" for r in results) else 0


def main() -> int:
    """The command line; the exit status (module docstring)."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("smoke", "boot", "prepare"))
    parser.add_argument("input", help="RAUC bundle, root file system tarball or SD card image")
    parser.add_argument("--work", default=os.environ.get("VIRTUAL_TEST_WORK", str(HERE / "work")),
                        help="where prepared guests are kept (default tests/virtual/work)")
    parser.add_argument("--report", help="smoke report directory (default: beside the prepared guest)")
    parser.add_argument("--boot-timeout", type=float, default=300.0,
                        help="seconds from QEMU's start to the end of the guest's rcS")
    parser.add_argument("--require", default=set(), type=required,
                        help="comma-separated checks whose SKIP is a FAIL, or 'all'")
    parser.add_argument("--append", default=machine.DEFAULT_APPEND, help="the kernel command line")
    args = parser.parse_args()

    try:
        guest = image.prepare(Path(args.input), Path(args.work))
    except (image.InputError, OSError) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 2
    print(f"guest: {guest.root_disk} with kernel {guest.kernel_source}")
    if args.command == "prepare":
        return 0
    if args.command == "boot":
        try:
            vm = machine.Machine(guest, guest.root_disk.parent / "boot", args.append, interactive=True)
            vm.start()
        except (machine.MachineError, OSError) as error:
            print(f"boot: {error}", file=sys.stderr)
            return 2
        with vm:
            status = vm.process.wait()
        # Popen's status is negative for a process a signal ended.
        if status:
            ended = (f"was killed by signal {-status}" if status < 0
                     else f"exited with status {status} ({vm.qemu_output()})")
            print(f"boot: QEMU {ended}", file=sys.stderr)
            return 2
        return 0
    return smoke(args, guest)


if __name__ == "__main__":
    raise SystemExit(main())
