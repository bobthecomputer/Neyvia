"""How long one service thread waits for its turn while another one computes.

Python runs one thread at a time. A thread that comes back from any small step (a file, a socket, a database) asks the
running one to step aside after ``sys.getswitchinterval()``: 5 ms. Windows rounds that wait up to its 15.6 ms clock, so
behind one busy background thread every ``os.stat`` cost 15 ms instead of 0.03, behind three of them 56 ms (17 Dec, this
PC). Opening a chat is a few hundred such steps: 0.05 to 0.3 s of work took up to 4 s whenever a background job ran.

A 1 ms turn on a 1 ms clock makes those waits 8 to 15 times shorter and leaves background work at 91 to 105% of its speed
with the same processor time. Shorter still (0.9 ms and below) makes Python poll instead of wait: three to four cores
busy for nothing. So 1 ms is the floor, and the clock has to be raised with it.

Off: NEYVIA_QUICK_TURNS=0 before the service starts keeps Python's own 5 ms turn and the Windows clock as they were.
"""
from __future__ import annotations

import os
import sys

TURN_SECONDS = 0.001
_raised = False


def take_quick_turns() -> bool:
    """Shorten the turns of this process's threads; True when the Windows clock follows (always True elsewhere)."""
    global _raised
    if os.environ.get("NEYVIA_QUICK_TURNS", "1") == "0":
        return False
    sys.setswitchinterval(TURN_SECONDS)
    if sys.platform != "win32" or _raised:
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class Throttling(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        # Windows 11 may ignore a faster clock asked for by a process without a window; the service has none.
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        keep = Throttling(1, 4, 0)  # PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION, off
        kernel.SetProcessInformation(kernel.GetCurrentProcess(), 4, ctypes.byref(keep), ctypes.sizeof(keep))
        _raised = ctypes.WinDLL("winmm").timeBeginPeriod(1) == 0
    except (OSError, AttributeError):
        _raised = False
    if not _raised:
        sys.setswitchinterval(0.005)  # without the clock a 1 ms turn is still a 15 ms wait: keep Python's own value
    return _raised
