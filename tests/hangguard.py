"""A last stop for a test that hangs on Windows past pytest-timeout's limit.

On Windows pytest-timeout has only its thread method. That thread needs Python's
interpreter lock to run, and it ends the process with ``os._exit``, which runs every
DLL's detach code. On a hosted Windows runner a viewer test once hung 70 minutes past
its limit, and the job ran out of time without naming it. Neither the stack dump nor
the exit had happened, and no worker's output reaches the job's log anyway.

:func:`arm` watches one test from outside Python:

* :data:`DUMP_AFTER_S` past the test's limit, :mod:`faulthandler` writes every
  thread's stack to ``hang-<pid>.txt`` in the folder named by
  ``SOLIDSEAS_TEST_HANG_DIR``. Its watchdog is a thread of its own that needs no
  lock.
* :data:`KILL_AFTER_S` past the limit, a timer of the Windows thread pool calls
  ``TerminateProcess`` on the process itself. That runs no Python and no detach
  code.

pytest-xdist then reports the worker down, names the test and carries on with a new
worker. The CI job prints the files after the tests.

The guard is on only on Windows, with that variable set and a ``--timeout`` given.
"""

import faulthandler
import os
import sys

DUMP_AFTER_S = 30  # past the test's own limit: pytest-timeout has had its chance
KILL_AFTER_S = 60
WT_EXECUTEONLYONCE = 0x8

_folder = os.environ.get("SOLIDSEAS_TEST_HANG_DIR")
_file = None
_kernel32 = None


def _nothing() -> None:
    return None


def _limit(item) -> float | None:
    """The test's limit under pytest-timeout: its marker's, else the run's ``--timeout``."""
    marker = item.get_closest_marker("timeout")
    if marker is not None and marker.args:
        return float(marker.args[0]) or None
    value = item.config.getoption("timeout", None)
    return float(value) if value else None


def _setup() -> None:
    global _file, _kernel32
    import ctypes
    from ctypes import wintypes

    folder = _folder or os.environ["SOLIDSEAS_TEST_HANG_DIR"]
    os.makedirs(folder, exist_ok=True)
    _file = open(os.path.join(folder, f"hang-{os.getpid()}.txt"), "a", encoding="utf-8")  # noqa: SIM115
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateTimerQueueTimer.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.ULONG,
    ]
    k.CreateTimerQueueTimer.restype = wintypes.BOOL
    k.DeleteTimerQueueTimer.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE]
    k.DeleteTimerQueueTimer.restype = wintypes.BOOL
    _kernel32 = k


def arm(item):
    """Watch ``item`` from now on; the function that stops watching it."""
    if sys.platform != "win32" or not _folder:
        return _nothing
    limit = _limit(item)
    if limit is None:
        return _nothing
    return watch(limit + DUMP_AFTER_S, limit + KILL_AFTER_S)


def watch(dump_s: float, kill_s: float):
    """Dump every thread's stack after ``dump_s`` seconds and end the process after
    ``kill_s``, unless the function returned is called first (Windows only)."""
    import ctypes
    from ctypes import wintypes

    if _kernel32 is None:
        _setup()
    faulthandler.dump_traceback_later(dump_s, file=_file)
    # The timer calls TerminateProcess(parameter, TRUE) itself: a WAITORTIMERCALLBACK
    # takes a pointer and a BOOLEAN, as TerminateProcess takes a process handle and an
    # exit code, and -1 is the handle of the current process.
    terminate = ctypes.cast(_kernel32.TerminateProcess, ctypes.c_void_p)
    current = ctypes.c_size_t(-1).value
    timer = wintypes.HANDLE()
    if not _kernel32.CreateTimerQueueTimer(
        ctypes.byref(timer), None, terminate, current, int(kill_s * 1000), 0, WT_EXECUTEONLYONCE
    ):
        timer = None

    def stop() -> None:
        faulthandler.cancel_dump_traceback_later()
        if timer is not None:
            _kernel32.DeleteTimerQueueTimer(None, timer, None)

    return stop
