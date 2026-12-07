# SPDX-License-Identifier: Apache-2.0
"""Wait for host-test teardown without mistaking kernel D-state for DUT failure."""
from pathlib import Path
import subprocess

def kernel_waiters(proc):
    out=[]
    try: tasks=list(Path(f"/proc/{proc.pid}/task").iterdir())
    except OSError: return out
    for task in tasks:
        try:
            stat=(task/"stat").read_text()
            if stat[stat.rindex(")")+2:].split()[0]=="D": out.append(int(task.name))
        except (OSError,ValueError,IndexError): pass
    return out

def wait_exit(proc, timeout):
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        blocked=kernel_waiters(proc)
        if not blocked: raise
        print(f"[INFO] cleanup: pid={proc.pid} D_tasks={blocked}; bounded 60 s kernel drain",flush=True)
        # All protocol/sample assertions and their time limits remain unchanged.
        # Return the real exit status, or fail: an alive child is never success.
        return proc.wait(timeout=60)
