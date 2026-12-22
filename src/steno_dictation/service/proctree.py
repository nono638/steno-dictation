"""A child process and everything it starts, stopped together.

Killing a process on Windows leaves its children running (TTS engine workers would keep the
GPU busy). So on Windows the child goes into a Job Object with KILL_ON_JOB_CLOSE: stopping
terminates the whole job, and if this process dies the OS closes the handle and kills the
job too. Children join the job automatically when they are created. On POSIX the child leads
its own session and the whole process group is killed. A psutil sweep backs both up.

The child is created *suspended* on Windows and resumed only once it is in the job: a venv's
python.exe is a launcher that starts the real interpreter as its own child right away, which
would otherwise race the assignment and escape the job.
"""

import os
import signal
import subprocess
import sys
import threading
import time

import psutil

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _JobObjectExtendedLimitInformation = 9
    _KILL_ON_JOB_CLOSE = 0x2000

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            (n, ctypes.c_ulonglong)
            for n in ("Read", "Write", "Other", "ReadBytes", "WriteBytes", "OtherBytes")
        ]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
    ]  # fmt: skip
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p
    ]  # fmt: skip
    _JobObjectBasicAccountingInformation = 1

    class _Accounting(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_int64),
            ("TotalKernelTime", ctypes.c_int64),
            ("ThisPeriodTotalUserTime", ctypes.c_int64),
            ("ThisPeriodTotalKernelTime", ctypes.c_int64),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]


def popen_kwargs() -> dict:
    """Extra ``Popen`` arguments for a child that a ``ProcessTree`` will hold."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW | _CREATE_SUSPENDED}
    return {"start_new_session": True}


_CREATE_SUSPENDED = 0x00000004


class ProcessTree:
    """Call right after ``Popen`` with ``popen_kwargs()``: contains the (suspended) child, then
    lets it run."""

    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self._job = None
        self._mutex = threading.Lock()  # kill() (any thread) vs close() (the reader)
        self._stragglers: list = []
        self.contained = False  # True when the OS will stop the whole tree for us
        if sys.platform == "win32":
            job = _k32.CreateJobObjectW(None, None)
            if job:
                info = _ExtendedLimits()
                info.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
                ok = _k32.SetInformationJobObject(
                    job, _JobObjectExtendedLimitInformation, ctypes.byref(info),
                    ctypes.sizeof(info),
                ) and _k32.AssignProcessToJobObject(job, int(proc._handle))  # fmt: skip
                if ok:
                    self._job, self.contained = job, True
                else:
                    _k32.CloseHandle(job)
            try:  # resume only now, inside the job (NtResumeProcess via psutil)
                psutil.Process(proc.pid).resume()
            except psutil.Error:
                proc.kill()
                if self._job:
                    _k32.CloseHandle(self._job)
                    self._job, self.contained = None, False
                raise
        else:
            self.contained = True  # own session: killpg reaches every descendant

    def kill(self) -> None:
        """Stop the child and all its descendants now (idempotent, any thread)."""
        with self._mutex:
            if sys.platform != "win32" and self.proc.returncode is not None:
                return  # reaped: its pid / process group may already belong to someone else
            try:  # snapshot first: once the parent is gone its children can't be found by pid
                stragglers = psutil.Process(self.proc.pid).children(recursive=True)
            except psutil.Error:
                stragglers = []
            self._stragglers += stragglers
            if self._job is not None:
                _k32.TerminateJobObject(self._job, 1)
            elif sys.platform != "win32":
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            if self.proc.poll() is None:
                self.proc.kill()
            for p in stragglers:  # backup for anything outside the job (a breakaway child)
                try:
                    p.kill()
                except psutil.Error:
                    pass

    def wait_empty(self, timeout: float) -> bool:
        """Wait until every process of the tree has exited (termination is asynchronous; a
        TTS worker's VRAM is only free once it is gone). True if they all did in time."""
        deadline = time.monotonic() + timeout
        _, alive = psutil.wait_procs(self._stragglers, timeout=timeout)
        while time.monotonic() < deadline:
            with self._mutex:
                active = self._active_processes()
            if not active:
                return not alive
            time.sleep(0.05)
        return False

    def _active_processes(self) -> int:
        if self._job is None:
            return 0
        acct = _Accounting()
        ok = _k32.QueryInformationJobObject(
            self._job,
            _JobObjectBasicAccountingInformation,
            ctypes.byref(acct),
            ctypes.sizeof(acct),
            None,
        )
        return acct.ActiveProcesses if ok else 0

    def close(self) -> None:
        """Release the job handle. With KILL_ON_JOB_CLOSE this also kills any survivors."""
        with self._mutex:
            if self._job is not None:
                _k32.CloseHandle(self._job)
                self._job = None
