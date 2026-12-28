"""Observe a trusted Qt entry point inside a disposable offscreen child process.

The host owns launch, process isolation, data, deadlines and action scope.
This module does not import an application, open files or touch a native display.
"""

from __future__ import annotations

import os
import time

from .widgets import inspect_window, press, visible_state


def select_editor(window, document, mark, select=True):
    """Prepare a synthetic document in exactly one editable, visible Qt text field."""
    from PyQt6.QtGui import QTextCursor
    from PyQt6.QtWidgets import QApplication, QTextEdit, QPlainTextEdit

    app = QApplication.instance()
    if (
        not app
        or app.platformName() != "offscreen"
        or app.activeWindow() != window
        or app.activeModalWidget()
        or app.activePopupWidget()
    ):
        raise ValueError("The offscreen window must be active")
    if (
        not isinstance(document, str)
        or not 1 <= len(document) <= 240
        or not document.isascii()
        or "\r" in document
        or not all(c.isprintable() or c in "\n\t" for c in document)
        or not isinstance(mark, str)
        or not mark
        or document.count(mark) != 1
        or not isinstance(select, bool)
    ):
        raise ValueError("Expected one mark in bounded synthetic text")
    editors = [
        w
        for w in window.findChildren((QTextEdit, QPlainTextEdit))
        if w.isVisible() and w.isEnabled() and not w.isReadOnly()
    ]
    if len(editors) != 1:
        raise ValueError("Expected one editable text panel")
    edit = editors[0]
    if edit.toPlainText():
        # A supplied project is a template. Start a new undo history
        # without retaining an earlier buffer in it.
        edit.setPlainText(document)
    else:
        # Entering text in an empty tab is itself an undoable edit.
        edit.insertPlainText(document)
    edit.setFocus()
    pos = document.index(mark)
    caret = edit.textCursor()
    caret.setPosition(pos)
    if select:
        caret.setPosition(pos + len(mark), QTextCursor.MoveMode.KeepAnchor)
    edit.setTextCursor(caret)
    if (
        edit.toPlainText() != document
        or edit.textCursor().selectedText() != (mark if select else "")
        or not edit.hasFocus()
    ):
        raise ValueError("Failed to prepare a synthetic selection")
    return edit


def _settled(window):
    """Wait for a visible asynchronous view without consulting app internals."""
    from PyQt6.QtTest import QTest

    before = None
    deadline = time.monotonic() + 3
    stable = time.monotonic()
    while time.monotonic() < deadline:
        QTest.qWait(40)
        state = visible_state(window)
        if state != before:
            before, stable = state, time.monotonic()
        views = [p for p in state["panels"] if p["readOnly"]]
        if not views and time.monotonic() - stable >= 0.04:
            return state
        if (
            views
            and all(p["text"] for p in views)
            and time.monotonic() - stable >= 0.45
        ):
            return state
    raise TimeoutError("Cannot verify a stable, populated preview")


def observe_editor(window, *, document, mark, select, keys, allowed, inspect):
    """The public data boundary contains a frame digest, menus and visible states."""
    from PyQt6.QtTest import QTest

    if (
        not isinstance(allowed, frozenset)
        or not isinstance(keys, list)
        or len(keys) > 6
        or not all(isinstance(k, str) and k in allowed for k in keys)
    ):
        raise ValueError("Unapproved action")
    edit = select_editor(window, document, mark, select)
    QTest.qWait(40)
    if not edit.hasFocus() or edit.toPlainText() != document:
        raise ValueError("Editor changed while settling")
    result = {"start": visible_state(window), "states": []}
    if inspect:
        result["surface"] = inspect_window(window)
    for key in keys:
        press(window, key, allowed)
        result["states"].append(_settled(window))
    return result


def observe_startup(opened, finish, timeout=7):
    """Register before main(). Report once the app has a stable, single window.

    The host must also bound process lifetime. This timer cannot interrupt an
    unresponsive event loop. Never acknowledge a modal dialog automatically.
    """
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QMainWindow

    if os.environ.get("QT_QPA_PLATFORM") != "offscreen" or not 0 < timeout <= 20:
        raise ValueError("Require offscreen and a bounded deadline")
    if QApplication.instance() is not None:
        raise ValueError("Require a fresh application process")
    deadline = time.monotonic() + timeout
    seen = None

    def poll():
        nonlocal seen
        app = QApplication.instance()
        if not app or app.platformName() != "offscreen":
            raise ValueError("Require a disposable offscreen process")
        if app.activeModalWidget() or app.activePopupWidget():
            raise ValueError("Unexpected modal screen")
        if time.monotonic() >= deadline:
            raise TimeoutError("No stable editor window")
        windows = [
            w
            for w in app.topLevelWidgets()
            if w.isVisible() and isinstance(w, QMainWindow)
        ]
        if len(windows) > 1:
            raise ValueError("Ambiguous main windows")
        active = app.activeWindow()
        if not windows or active is None or active != windows[0] or active != seen:
            seen = windows[0] if windows else None
            QTimer.singleShot(100, run)
            return
        finish(opened(active))

    def run():
        try:
            poll()
        except Exception as exc:
            finish({"refused": type(exc).__name__})

    QTimer.singleShot(0, run)
