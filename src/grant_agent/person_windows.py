"""Windows that Neyvia opens for the person: a link, a sign-in, a file picker.

Computer use hides a window that an agent's own program puts on the person's screen (cua_guard). What Neyvia opens for the
person is named here first, so the guard leaves it alone.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading

from .subprocess_utils import hidden_windows_subprocess_kwargs

_for_person: dict[int, subprocess.Popen] = {}  # held while it runs, so its number cannot become another program's
_own_dialogs = 0
_for_person_lock = threading.Lock()


def for_the_person(process: subprocess.Popen) -> subprocess.Popen:
    """The person sees and uses the windows of this program and of everything it starts. Returns the process."""
    with _for_person_lock:
        for pid, held in list(_for_person.items()):
            if held.poll() is not None:
                del _for_person[pid]
        _for_person[process.pid] = process
    return process


def opened_for_the_person() -> frozenset[int]:
    with _for_person_lock:
        return frozenset(_for_person)


@contextlib.contextmanager
def own_dialog():
    """Around a window that this service itself shows the person, such as a file picker."""
    global _own_dialogs
    with _for_person_lock:
        _own_dialogs += 1
    try:
        yield
    finally:
        with _for_person_lock:
            _own_dialogs -= 1


def own_dialog_open() -> bool:
    return _own_dialogs > 0


def open_link(url: str) -> bool:
    """Open a link in the person's browser.

    On Windows a small helper does it and ends. A browser that was not running yet would otherwise be a child of this
    service for as long as it stays open, and count as something Neyvia runs."""
    import webbrowser
    if os.name != "nt":
        return bool(webbrowser.open(url))
    try:
        helper = for_the_person(subprocess.Popen(
            [sys.executable, "-I", "-c", "import sys, webbrowser; sys.exit(not webbrowser.open(sys.argv[1]))", url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs()))
    except OSError:
        return bool(webbrowser.open(url))
    try:
        return helper.wait(timeout=15) == 0
    except subprocess.TimeoutExpired:
        return True  # handed over; Windows may still be asking which browser to use
