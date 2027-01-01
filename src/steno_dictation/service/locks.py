"""Cross-process locks held by the OS on an open file: released automatically when the owner
exits or crashes, so there is no stale-lock cleanup, no PID-reuse confusion, and no
check-then-act gap. Windows: ``msvcrt.locking`` on a byte far past the text; POSIX: ``flock``.

The file's text says who holds it (pid, what), for the "in use" message only.
"""

import os
import sys
import time
from pathlib import Path

_LOCK_OFFSET = 1 << 20  # lock a byte past the text, so others can still read who holds it


class LockBusy(RuntimeError):
    pass


class FileLock:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self, what: str, wait_s: float = 2.0) -> None:
        """Take the lock or raise ``LockBusy`` naming the holder. Retries for ``wait_s``:
        Windows releases a dead process's locks soon, but not instantly."""
        if self._fd is not None:
            raise LockBusy(f"{self.path} is already held by this process")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        deadline = time.monotonic() + wait_s
        while True:
            try:
                _lock(fd)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    raise LockBusy(self.holder() or "in use") from None
                time.sleep(0.1)
        self._fd = fd  # it's ours from here on, so ``release`` lets go of it whatever follows
        try:
            os.ftruncate(fd, 0)
            os.write(fd, f"process {os.getpid()}: {what} (since {time.strftime('%H:%M')})"
                     .encode())  # fmt: skip
        except OSError:
            pass  # a full disk: only the name another program would show is missing

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            os.ftruncate(fd, 0)
            _unlock(fd)
        except OSError:
            pass
        os.close(fd)

    def holder(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""


class MachineFlag:
    """One run per computer across Windows accounts (2026-11-11). The file locks live in each
    user's own folders, so two accounts on a shared lab PC could otherwise run at once on one
    graphics card and run out of its memory. While held, a named object exists in Windows'
    Global namespace, which every account sees; Windows deletes it when the holder closes it or
    dies, so it can't go stale. Elsewhere (not Windows) it does nothing."""

    def __init__(self, name: str = r"Global\StenoDictation.Run"):
        self.name = name
        self._handle = None

    def acquire(self) -> None:
        if sys.platform != "win32" or self._handle is not None:
            return
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, self.name)
        error = ctypes.get_last_error()
        if not handle:
            if error == 5:  # ACCESS_DENIED: another account's run made it
                raise LockBusy("another Windows account on this computer is making recordings")
            return  # no Global namespace here (unusual): the per-user lock still holds
        if error == 183:  # ALREADY_EXISTS: someone else's run holds it
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            raise LockBusy("another run on this computer (perhaps another Windows account)")
        self._handle = handle

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))


if sys.platform == "win32":
    import msvcrt

    def _lock(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # raises OSError if another handle holds it
        os.lseek(fd, 0, os.SEEK_SET)

    def _unlock(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
