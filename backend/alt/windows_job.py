"""A Windows Job Object: a set of processes that new children join by themselves, and that ends as a whole.

Not related to the jobs in our queue. Uses only `ctypes`. The job forbids breaking away, so a helper cannot leave it,
not even through the venv launcher, which puts the real Python in a job of its own inside this one.
https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
"""

from __future__ import annotations

import ctypes
from ctypes import c_int, c_int64, c_size_t, c_uint32, c_uint64, c_void_p

BASIC_ACCOUNTING = 1  # JobObjectBasicAccountingInformation
EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
KILL_ON_JOB_CLOSE = 0x2000


class BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", c_int64),
        ("PerJobUserTimeLimit", c_int64),
        ("LimitFlags", c_uint32),
        ("MinimumWorkingSetSize", c_size_t),
        ("MaximumWorkingSetSize", c_size_t),
        ("ActiveProcessLimit", c_uint32),
        ("Affinity", c_size_t),
        ("PriorityClass", c_uint32),
        ("SchedulingClass", c_uint32),
    ]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", BasicLimits),
        ("IoInfo", c_uint64 * 6),
        ("ProcessMemoryLimit", c_size_t),
        ("JobMemoryLimit", c_size_t),
        ("PeakProcessMemoryUsed", c_size_t),
        ("PeakJobMemoryUsed", c_size_t),
    ]


class Accounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", c_int64),
        ("TotalKernelTime", c_int64),
        ("ThisPeriodTotalUserTime", c_int64),
        ("ThisPeriodTotalKernelTime", c_int64),
        ("TotalPageFaultCount", c_uint32),
        ("TotalProcesses", c_uint32),
        ("ActiveProcesses", c_uint32),
        ("TotalTerminatedProcesses", c_uint32),
    ]


class JobObject:
    """Windows also ends every process in it when the last handle closes, so when our own process dies."""

    def __init__(self) -> None:
        self._api = api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.argtypes, api.CreateJobObjectW.restype = [c_void_p, c_void_p], c_void_p
        api.SetInformationJobObject.argtypes = [c_void_p, c_int, c_void_p, c_uint32]
        api.QueryInformationJobObject.argtypes = [c_void_p, c_int, c_void_p, c_uint32, c_void_p]
        api.AssignProcessToJobObject.argtypes = [c_void_p, c_void_p]
        api.TerminateJobObject.argtypes = [c_void_p, c_uint32]
        api.CloseHandle.argtypes = [c_void_p]
        self._handle = self._check(api.CreateJobObjectW(None, None))
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
        self._check(
            api.SetInformationJobObject(self._handle, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits))
        )

    @staticmethod
    def _check(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def add(self, process_handle: int) -> None:
        self._check(self._api.AssignProcessToJobObject(self._handle, process_handle))

    def active(self) -> int:
        info = Accounting()
        self._check(
            self._api.QueryInformationJobObject(
                self._handle, BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None
            )
        )
        return info.ActiveProcesses

    def kill(self) -> None:
        self._check(self._api.TerminateJobObject(self._handle, 1))

    def close(self) -> None:
        if self._handle:
            self._api.CloseHandle(self._handle)
            self._handle = None
