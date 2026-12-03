#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Parse every tracked shell and Python source of this repository: the syntax half of host-tests.

usage: python3 -I tools/check_syntax.py

Each tracked file's first line is looked up, byte for byte, in SHEBANGS. Nothing is matched against a pattern,
so no word in an option, a setting or a path can choose a parser:
- #!/bin/sh and #!/usr/bin/env sh: sh -n (dash on Debian and Ubuntu) and bash --posix -n, since a board's
  /bin/sh is BusyBox ash, which neither matches exactly;
- #!/bin/bash and #!/usr/bin/env bash: bash -n;
- #!/usr/bin/env python3 and #!/usr/bin/python3: Python's own parser.
Any other first line that starts with #! fails, naming the line: another interpreter, an option, a setting or a
CR line end is added to the table first, or not used. A #! that only a byte-order mark, NUL bytes or white
space precede fails too: the kernel does not read it as a shebang.

A file without a shebang is parsed by its name: .sh as sh, .py as Python. A .sh name whose shebang names
Python, or a .py name whose shebang names a shell, fails. Other files are not sources. A gitlink (a
submodule) and a symbolic link are skipped by their mode in git's index; a link's target is checked where it
is tracked.

Needs git, sh, bash and python3. Exits 0 when every source parses and 1 otherwise, with one line per failure.
A git or a parser that fails or cannot run is a failure, with one line saying so; so is a Python source too
deeply nested for the parser. Every name printed, the shell's path included, holding a control character or
bytes that are not UTF-8 is printed as a Python literal, so each line stays one line and names keep their
bytes. Python's own warnings while parsing (such as SyntaxWarning for an invalid escape) are not failures and
are not printed. Output that the terminal's encoding cannot show is printed as backslash escapes.

Requirements WF-2 and WF-8 of pull request #34, this check's scope record.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

SHEBANGS = {
    b"#!/bin/sh": "sh",
    b"#!/usr/bin/env sh": "sh",
    b"#!/bin/bash": "bash",
    b"#!/usr/bin/env bash": "bash",
    b"#!/usr/bin/env python3": "python",
    b"#!/usr/bin/python3": "python",
}
# The language a name implies without a shebang, and the languages its shebang may name.
BY_NAME = {".sh": ("sh", {"sh", "bash"}), ".py": ("python", {"python"})}
SHELL_PARSERS = {"sh": (("sh", "-n"), ("bash", "--posix", "-n")), "bash": (("bash", "-n"),)}
GITLINK, SYMLINK = b"160000", b"120000"
NOT_A_SHEBANG_START = b"\xef\xbb\xbf\0 \t\r\v\f"  # a byte-order mark, NUL bytes and white space


class Failure(Exception):
    """A command that failed or could not run: the check stops with this one line."""


def run(*argv: str, cwd: Path | None = None, stdin: bytes = b"") -> subprocess.CompletedProcess:
    """Run a program with this input and its output captured; Failure when it cannot run at all."""
    try:
        return subprocess.run(argv, cwd=cwd, input=stdin, capture_output=True)
    except OSError as error:  # missing, not executable, or not a program
        raise Failure(f"{argv[0]} cannot run: {error.strerror}") from None


def first_message(result: subprocess.CompletedProcess) -> str:
    """The first line a failed program printed on stderr (any line break Python knows ends it), or its exit
    status when it printed none; a control character in it is printed as its escape, so it stays one line."""
    lines = result.stderr.decode(errors="replace").strip().splitlines()
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in lines[0]) if lines else \
        f"exit status {result.returncode}"


def shown(name: str) -> str:
    """A name as a line prints it: as it is, or as a Python literal when it holds a control character or a byte
    that is not UTF-8 (a surrogate escape), so it stays on one line and keeps its bytes."""
    return name if name.isprintable() else repr(name)


def git_lines(root: Path, *args: str) -> bytes:
    """A git command's output; Failure, naming the command, when git fails."""
    result = run("git", *args, cwd=root)
    if result.returncode:
        raise Failure(f"git {args[0]} failed: {first_message(result)}")
    return result.stdout


def tracked(root: Path) -> list[tuple[bytes, str]]:
    """Each path in git's index with its mode, from the NUL-separated listing: no quoting, no parsing of names."""
    entries = {}
    for record in git_lines(root, "ls-files", "--stage", "-z").split(b"\0"):
        if record:
            meta, _, path = record.partition(b"\t")  # "<mode> <object> <stage>", then the name as git stores it
            entries.setdefault(os.fsdecode(path), meta.split(b" ", 1)[0])  # a conflicted path lists each stage
    return [(mode, path) for path, mode in entries.items()]


def language(path: str, first: bytes) -> tuple[str | None, str | None]:
    """The language a file is parsed as (None: not a source), or why it fails (the second item)."""
    implied = BY_NAME.get(Path(path).suffix)
    if first.startswith(b"#!"):
        named = SHEBANGS.get(first)
        if named is None:
            return None, f"its shebang {first!r} is not in the table of tools/check_syntax.py"
        if implied and named not in implied[1]:
            return None, f"named {Path(path).suffix}, but its shebang names {named}"
        return named, None
    if first.lstrip(NOT_A_SHEBANG_START).startswith(b"#!"):
        return None, "its first line holds #! after other bytes, which the kernel does not read as a shebang"
    return (implied[0] if implied else None), None


def check(root: Path) -> tuple[list[str], dict[str, int]]:
    """The failures, one line each, and how many files of each language were parsed."""
    failures, parsed = [], {"bash": 0, "sh": 0, "python": 0}
    for mode, path in tracked(root):
        if mode in (GITLINK, SYMLINK):
            continue
        try:
            data = (root / path).read_bytes()
        except OSError as error:
            failures.append(f"{shown(path)}: tracked, but cannot be read: {error.strerror}")
            continue
        named, why = language(path, data.split(b"\n", 1)[0])
        if why:
            failures.append(f"{shown(path)}: {why}")
        elif named == "python":
            parsed["python"] += 1
            try:
                # The warnings module would print the name raw, past shown(): a warning is not a failure here.
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ast.parse(data, path)
            except (SyntaxError, ValueError) as error:  # ValueError: a NUL byte in the source
                failures.append(f"{shown(path)}:{getattr(error, 'lineno', '?')}: python: "
                                f"{getattr(error, 'msg', error)}")
            except (MemoryError, RecursionError) as error:  # nesting deeper than the parser's stack
                detail = f": {error}" if str(error) else ""
                failures.append(f"{shown(path)}: python: cannot parse: {type(error).__name__}{detail}")
        elif named:
            parsed[named] += 1
            for parser in SHELL_PARSERS[named]:
                # The source goes in on stdin: the parser never sees the name, so its message cannot hold it.
                result = run(*parser, cwd=root, stdin=data)
                if result.returncode:
                    failures.append(f"{shown(path)}: {' '.join(parser)}: {first_message(result)}")
    return failures, parsed


def top(start: Path) -> Path:
    """The repository's top directory, from git: its one line, without the newline git ends it with alone, so a
    name that itself ends with a newline is kept. fsdecode, as for the names: it need not be UTF-8."""
    root = Path(os.fsdecode(git_lines(start, "rev-parse", "--show-toplevel").removesuffix(b"\n")))
    if not root.is_dir():
        raise Failure(f"git's top directory {shown(str(root))} is not a directory here")
    return root


def main() -> int:
    try:
        root = top(Path(__file__).resolve().parent)
        failures, parsed = check(root)
    except Failure as error:
        print(f"syntax: FAIL ({error})")
        return 1
    for failure in failures:
        print(f"syntax: {failure}")
    sh = shutil.which("sh")
    print(f"syntax: {parsed['bash']} bash, {parsed['sh']} sh and {parsed['python']} Python sources "
          f"(sh is {shown(os.path.realpath(sh)) if sh else 'missing'}, python {sys.version.split()[0]}): "
          f"{'FAIL' if failures else 'OK'} ({len(failures)} failed)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # a message the locale cannot encode: escapes
    raise SystemExit(main())
