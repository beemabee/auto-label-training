"""Starting and stopping processes the same way on Windows and Linux."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import psutil

PARENT_CHECK_SECONDS = 0.5


def start_module(module: str, *args: str) -> subprocess.Popen:
    """`python -m module` in a group of its own, so Ctrl+C in the console reaches only the server."""
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen([sys.executable, "-m", module, *args], stdin=subprocess.DEVNULL, **options)


def descendants(pid: int) -> list[psutil.Process]:
    """Includes helpers such as PyTorch data loaders, and the real Python behind a Windows venv launcher."""
    try:
        return psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return []


def kill_all(processes: list[psutil.Process], timeout: float = 5) -> None:
    """psutil remembers when each process started, so a reused pid is never hit."""
    for process in processes:
        try:
            process.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(processes, timeout=timeout)


def exit_with_parent(pid: int) -> None:
    """End this process, and all it started, soon after process `pid` is gone, even if that one was killed.

    This looks at the process list. Waiting on a pipe from the parent is the usual trick, but on Windows a thread
    blocked on stdin can hang the import of libraries such as NumPy.
    """
    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        os._exit(1)

    def watch() -> None:
        while parent.is_running() and parent.status() != psutil.STATUS_ZOMBIE:
            time.sleep(PARENT_CHECK_SECONDS)
        kill_all(descendants(os.getpid()), timeout=1)
        os._exit(1)

    def guarded() -> None:
        try:
            watch()
        except psutil.Error:  # gone between two checks
            kill_all(descendants(os.getpid()), timeout=1)
            os._exit(1)

    threading.Thread(target=guarded, name="parent-watch", daemon=True).start()
