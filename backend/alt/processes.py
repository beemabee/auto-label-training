"""Starting and stopping processes the same way on Windows and Linux."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import psutil

PARENT_CHECK_SECONDS = 0.5


def module_command(module: str, *args: str) -> list[str]:
    return [sys.executable, "-m", module, *args]


def _start(command: list[str], windows_flags: int = 0) -> subprocess.Popen:
    """In a group of its own, so Ctrl+C in the console reaches only the server."""
    if os.name == "nt":
        options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | windows_flags}
    else:
        options = {"start_new_session": True}
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, **options)


def start_module(module: str, *args: str) -> subprocess.Popen:
    return _start(module_command(module, *args))


class PosixTree:
    """A process and everything it starts. Children stay in its process group when their parent dies.

    A helper that starts a session of its own leaves the group. It is still found if `watch` saw it in time.
    """

    def __init__(self, command: list[str]):
        self.process = _start(command)
        self._seen: dict[int, psutil.Process] = {}

    def watch(self) -> None:
        self._seen.update({p.pid: p for p in descendants(self.process.pid)})

    def _alive(self) -> list[psutil.Process]:
        found = dict(self._seen)
        for pid in psutil.pids():
            try:
                if os.getpgid(pid) == self.process.pid:
                    found[pid] = psutil.Process(pid)
            except (OSError, psutil.Error):
                pass
        return [p for p in found.values() if not _ended(p)]

    def stop(self, timeout: float) -> bool:
        """Kill what is left. True when nothing is."""
        self.watch()
        deadline = time.monotonic() + timeout
        while alive := self._alive():  # again, because one may have started another just before it died
            if time.monotonic() > deadline:
                return False
            kill_all(alive, timeout=0.5)
            self.process.poll()
        return True

    def close(self) -> None:
        pass


class WindowsTree:
    """The same through a Job Object. The process starts suspended, so it is in the job before it runs any code."""

    CREATE_SUSPENDED = 0x4

    def __init__(self, command: list[str]):
        from .windows_job import JobObject

        self._job = JobObject()
        self.process = _start(command, self.CREATE_SUSPENDED)
        try:
            self._job.add(int(self.process._handle))
            psutil.Process(self.process.pid).resume()
        except BaseException:
            self.process.kill()
            self._job.close()
            raise

    def watch(self) -> None:
        pass  # Windows keeps the list

    def stop(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self._job.active():
            if time.monotonic() > deadline:
                return False
            self._job.kill()
            time.sleep(0.05)
        return True

    def close(self) -> None:
        self._job.close()


ProcessTree = WindowsTree if os.name == "nt" else PosixTree


def _ended(process: psutil.Process) -> bool:
    try:
        return not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
    except psutil.Error:
        return True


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
