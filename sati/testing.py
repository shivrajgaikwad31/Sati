"""Test runs performed by the Master Orchestrator (agents never get a shell).

Audit finding: testing agents wrote tests but could not run them, so failing
tests went unnoticed. The Master now runs the project's test command itself
after the build/verify stages and acts on the result.

Review fixes: commands such as ``npm`` resolve to their Windows ``.cmd`` shims;
``py`` is replaced only in ``py -m ...``; a timeout kills the whole process tree;
a command that cannot start is reported as such (``launched=False``), so the
Master escalates it instead of asking an agent to fix code.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DEFAULT_TEST_TIMEOUT = 600
OUTPUT_TAIL_CHARS = 3_000
PYTHON_NAMES = ("python", "python3")


@dataclass(frozen=True)
class TestRun:
    __test__ = False  # not a pytest test class

    command: str
    exit_code: int | None
    passed: bool
    output_tail: str
    seconds: float
    launched: bool = True  # False when the command itself could not be started


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


def _arguments(command: str) -> list[str]:
    posix = os.name != "nt"
    args = shlex.split(command, posix=posix)
    if not posix:  # Windows mode keeps the quotes around each token; drop them
        args = [_unquote(a) for a in args]
    if not args:
        return args
    # "python" may resolve to another environment on this machine; use this one.
    if args[0] in PYTHON_NAMES or (args[0] == "py" and args[1:2] == ["-m"]):
        args[0] = sys.executable
    else:
        # Finds Windows shims such as npm.cmd, which CreateProcess cannot run by name.
        args[0] = shutil.which(args[0]) or args[0]
    return args


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


def _run_process(args: list[str], cwd: str, timeout: int) -> subprocess.CompletedProcess:
    """Like subprocess.run, but a timeout kills grandchildren too."""
    extra = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})
    with subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", **extra) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.communicate(timeout=30)
            raise
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


def run_tests(command: str, root: Path, *, timeout: int = DEFAULT_TEST_TIMEOUT,
              runner: Callable[[list[str], str, int], subprocess.CompletedProcess]
              = _run_process) -> TestRun:
    started = time.perf_counter()

    def took() -> float:
        return round(time.perf_counter() - started, 1)

    try:
        args = _arguments(command)
    except ValueError as exc:
        return TestRun(command, None, False, f"invalid test command: {exc}", took(), False)
    if not args:
        return TestRun(command, None, False, "empty test command", took(), False)
    try:
        proc = runner(args, str(root), timeout)
    except subprocess.TimeoutExpired:
        return TestRun(command, None, False, f"timed out after {timeout}s", took())
    except OSError as exc:
        return TestRun(command, None, False, f"could not start the test command: {exc}",
                       took(), False)
    output = (proc.stdout or "") + (proc.stderr or "")
    return TestRun(command, proc.returncode, proc.returncode == 0,
                   output[-OUTPUT_TAIL_CHARS:], took())
