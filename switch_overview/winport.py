"""The few calls that differ between Linux and Windows: a file lock, and the load of the computer."""
from __future__ import annotations

import sys

WINDOWS = sys.platform == "win32"
portable = False          # set by winapp: the portable app (first-steps guide, shorter passwords)

if WINDOWS:
    import ctypes
    import msvcrt
else:
    import fcntl


def try_lock(f) -> None:
    """Takes an exclusive lock on an open file, without waiting: OSError when somebody else holds it."""
    if WINDOWS:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock(f) -> None:
    if WINDOWS:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(f, fcntl.LOCK_UN)


_last = (0, 0)          # idle and total processor time at the call before


def cpu_percent() -> float:
    """Windows: processor use since the call before (the first call: since the computer started)."""
    global _last
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return 0.0
    total = kernel.value + user.value                        # kernel time includes the idle time
    busy_total, idle_part = total - _last[1], idle.value - _last[0]
    _last = (idle.value, total)
    return round(100 * (1 - idle_part / busy_total), 1) if busy_total > 0 else 0.0


def memory() -> tuple[int | None, int | None]:
    """Windows: (total, available) memory in bytes."""
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), *((n, ctypes.c_ulonglong) for n in (
            "total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended"))]
    s = Status(length=ctypes.sizeof(Status))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
        return None, None
    return s.total, s.free
