#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run each reviewer counter-example of round 3 against two trees of tools/ and record the exit statuses.

usage: python3 -I probe_r3_vs_r4.py OLD_TOOLS NEW_TOOLS SCRATCH

Each row builds a disposable git repository holding one tree's scripts and the counter-example, runs the
script under test, and prints its exit status for both trees with the expected one. Exit statuses only:
the wording of the two rounds differs on purpose.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

OLD, NEW, SCRATCH = (Path(a).resolve() for a in sys.argv[1:4])
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
       "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
MAC = ":".join(f"{o:02x}" for o in (0x00, 0x1b, 0x21, 0x3a, 0x4b, 0x5c))
HYPHENS = MAC.replace(":", "-")


def git(repo, *args, **kw):
    return subprocess.run(["git", *args], cwd=repo, env=ENV, check=True, capture_output=True, **kw)


def repo_with(tools: Path, name: str) -> Path:
    repo = SCRATCH / name
    shutil.rmtree(repo, ignore_errors=True)
    (repo / "tools").mkdir(parents=True)
    for script in ("run_host_tests.sh", "check_syntax.py", "check_public_text.py", "public-text-allow.txt",
                   "check_defconfigs.sh"):
        if (tools / script).exists():
            shutil.copy2(tools / script, repo / "tools")
    git(repo, "init", "-q", "-b", "main")
    return repo


def host_tests(tools, name, files, corrupt_index=False, path=None):
    repo = repo_with(tools, name)
    for rel, data in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(data if isinstance(data, bytes) else data.encode())
    git(repo, "add", "-A")
    if corrupt_index:
        (repo / ".git" / "index").write_bytes(b"corrupt")
    env = dict(ENV, PATH=path) if path else ENV
    return subprocess.run(["bash", "tools/run_host_tests.sh"], cwd=repo, env=env, capture_output=True).returncode


def public_text(tools, name, change):
    repo = repo_with(tools, name)
    (repo / "README").write_text("base\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD", text=True).stdout.strip()
    change(repo)
    git(repo, "commit", "-q", "-m", "change")
    return subprocess.run(["python3", "-I", "tools/check_public_text.py", base], cwd=repo, env=ENV,
                          capture_output=True).returncode


def added(rel, data):
    def change(repo):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(data if isinstance(data, bytes) else data.encode())
        git(repo, "add", "-A")
    return change


def gitlink(repo):
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},linux")


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    no_file = SCRATCH / "bin-without-file"
    no_file.mkdir(exist_ok=True)
    for program in ("git", "bash", "sh", "head", "tr", "readlink", "dirname", "basename", "python3", "env"):
        if not (no_file / program).exists():
            (no_file / program).symlink_to(shutil.which(program))
    failing_file = SCRATCH / "bin-failing-file"
    failing_file.mkdir(exist_ok=True)
    (failing_file / "file").write_text("#!/bin/sh\nexit 97\n")
    (failing_file / "file").chmod(0o755)
    rows = [
        ("R990-3-F1", "env -S MARK=bash sh, a bash-only body", 1,
         lambda t, n: host_tests(t, n, {"s": "#!/usr/bin/env -S MARK=bash sh\na=(one two)\n"})),
        ("R990-3-F1", "env -S -u bash sh, a bash-only body", 1,
         lambda t, n: host_tests(t, n, {"s": "#!/usr/bin/env -S -u bash sh\na=(one two)\n"})),
        ("R990-3-F1", "env -S -C /tmp/bash sh, a bash-only body", 1,
         lambda t, n: host_tests(t, n, {"s": "#!/usr/bin/env -S -C /tmp/bash sh\na=(one two)\n"})),
        ("R990-3-F1", "env -S MARK=sh python3, a shell body", 1,
         lambda t, n: host_tests(t, n, {"s": "#!/usr/bin/env -S MARK=sh python3\necho hello\n"})),
        ("R989-3-F5", "report.sh naming python3", 1,
         lambda t, n: host_tests(t, n, {"report.sh": "#!/usr/bin/env python3\nprint(1)\n"})),
        ("R989-3-S1", "a CRLF bash shebang", 1, lambda t, n: host_tests(t, n, {"s": "#!/bin/bash\r\ntrue\n"})),
        ("R989-3-F1", "git ls-files fails (corrupt index), a bad script tracked", 1,
         lambda t, n: host_tests(t, n, {"bad.sh": "if then\n"}, corrupt_index=True)),
        ("R990-3-F2", "file(1) fails, an ae script tracked", 1,
         lambda t, n: host_tests(t, n, {"edit": "#!/usr/local/bin/ae\ntrue\n"},
                                 path=f"{failing_file}:{os.environ['PATH']}")),
        ("R989-3-F4 M1", "a gitlink with no directory", 0,
         lambda t, n: host_tests(t, n, {}) if False else _gitlink_host(t, n)),
        ("R989-3-F2", "pxelinux.cfg/01-<mac>", 1, lambda t, n: public_text(t, n, added(f"pxelinux.cfg/01-{HYPHENS}", "x\n"))),
        ("R989-3-F2", "<mac>: written at the factory", 1,
         lambda t, n: public_text(t, n, added("a.txt", f"board MAC {MAC}: written at the factory\n"))),
        ("R989-3-F2", "<mac>-eeprom.bin", 1, lambda t, n: public_text(t, n, added(f"{HYPHENS}-eeprom.bin", "x\n"))),
        ("R989-3-F2", "port A-<mac>", 1, lambda t, n: public_text(t, n, added("a.txt", f"port A-{HYPHENS}\n"))),
        ("R990-3-F3", "MAC--<mac>", 1, lambda t, n: public_text(t, n, added("a.txt", f"MAC--{MAC}\n"))),
        ("R990-3-F3", "--<mac>", 1, lambda t, n: public_text(t, n, added("a.txt", f"--{MAC}\n"))),
        ("R989-3-F3", "UTF-16 log holding a MAC", 1,
         lambda t, n: public_text(t, n, added("a.log", "﻿".encode("utf-16-le") + f"mac {MAC}\n".encode("utf-16-le")))),
        ("R990-3-F4", "an added gitlink whose commit is absent", 0, lambda t, n: public_text(t, n, gitlink)),
        ("R989-3-S2", "a Latin-1 name holding a MAC", 1,
         lambda t, n: public_text(t, n, added(os.fsdecode(b"caf\xe9.txt"), f"mac {MAC}\n"))),
    ]
    print("finding | counter-example | expected | round 3 | round 4")
    wrong = {"round 3": 0, "round 4": 0}
    for finding, what, expected, probe in rows:
        old = probe(OLD, "old")
        new = probe(NEW, "new")
        wrong["round 3"] += old != expected
        wrong["round 4"] += new != expected
        print(f"{finding} | {what} | {expected} | {old} | {new}")
    print(f"summary: {len(rows)} rows; wrong exit status: round 3 {wrong['round 3']}, round 4 {wrong['round 4']}")


def _gitlink_host(tools, name):
    repo = repo_with(tools, name)
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},linux")
    return subprocess.run(["bash", "tools/run_host_tests.sh"], cwd=repo, env=ENV, capture_output=True).returncode


main()
