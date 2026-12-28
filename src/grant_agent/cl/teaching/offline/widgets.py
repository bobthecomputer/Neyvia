"""Observer for trusted Qt widgets on a disposable, strictly offscreen display.

The host owns launch, action scope, synthetic inputs and lifecycle. This module
knows no application names, shortcuts, document formats or benchmark answers.
"""

import hashlib


def _check(window):
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if (
        not app
        or app.platformName() != "offscreen"
        or window not in app.topLevelWidgets()
    ):
        raise ValueError("An in-process offscreen application is required")
    if app.activeModalWidget() or app.activePopupWidget():
        raise ValueError("Unexpected modal screen")
    return app


def _items(menu, labels=(), depth=0):
    from PyQt6.QtGui import QKeySequence

    if depth > 8:
        raise ValueError("Menu nesting limit")
    for action in menu.actions():
        if action.isSeparator() or not action.isVisible():
            continue
        name = " ".join(action.text().replace("&", "").split())[:100]
        if not name:
            continue
        path = (*labels, name)
        if action.menu():
            yield from _items(action.menu(), path, depth + 1)
        else:
            yield {
                "path": list(path),
                "key": action.shortcut().toString(
                    QKeySequence.SequenceFormat.PortableText
                ),
                "enabled": action.isEnabled(),
                "checked": action.isChecked() if action.isCheckable() else None,
                "help": " ".join((action.whatsThis() or action.toolTip()).split())[
                    :160
                ],
            }


def inspect_window(window):
    """Read the rendered pixels, visible widget tree, help and actual menu actions."""
    from PyQt6.QtWidgets import QWidget, QMenuBar, QToolBar

    _check(window)
    menus = window.findChildren(QMenuBar)
    if len(menus) != 1:
        raise ValueError("Expected one menu bar")
    rows = list(_items(menus[0]))
    if len(rows) > 384:
        raise ValueError("Menu limit")
    toolbar = [
        r
        for bar in window.findChildren(QToolBar)
        if bar.isVisible()
        for r in _items(bar)
    ]
    nodes = []
    for node in window.findChildren(QWidget):
        if not node.isVisible():
            continue
        box = node.geometry()
        nodes.append(
            {
                "role": node.metaObject().className(),
                "name": node.accessibleName()[:96],
                "id": node.objectName()[:96],
                "bounds": [box.x(), box.y(), box.width(), box.height()],
            }
        )
        if len(nodes) > 1000:
            raise ValueError("Widget limit")
    image = window.grab().toImage()
    if image.isNull() or image.sizeInBytes() > 24_000_000:
        raise ValueError("Invalid frame")
    return dict(
        menu=rows,
        toolbar=toolbar,
        tree=nodes,
        pixels=[image.width(), image.height()],
        frame=hashlib.sha256(
            image.constBits().asstring(image.sizeInBytes())
        ).hexdigest(),
    )


def visible_state(window):
    from PyQt6.QtWidgets import QMenuBar, QTextEdit, QPlainTextEdit

    _check(window)
    menu = window.findChild(QMenuBar)
    if menu is None:
        raise ValueError("Missing menus")
    checked = [" > ".join(r["path"]) for r in _items(menu) if r["checked"]]
    panels = []
    for widget in window.findChildren((QTextEdit, QPlainTextEdit)):
        if widget.isVisible():
            panels.append(
                {
                    "role": widget.metaObject().className(),
                    "readOnly": widget.isReadOnly(),
                    "text": widget.toPlainText()[:240],
                }
            )
    return {"checked": checked, "panels": panels}


def press(window, key, allowed):
    """Deliver approved chords to the active offscreen window or its focused control."""
    from PyQt6.QtGui import QKeySequence
    from PyQt6.QtTest import QTest

    app = _check(window)
    focused = app.focusWidget()
    if app.activeWindow() != window or (focused and focused.window() != window):
        raise ValueError("No focus inside the disposable window")
    if not isinstance(key, str) or key not in allowed:
        raise ValueError("Unapproved key")
    chord = QKeySequence.fromString(key, QKeySequence.SequenceFormat.PortableText)
    if chord.count() != 1 or chord.isEmpty():
        raise ValueError("A single chord is required")
    # A display-only view can hide the last text field. The window still
    # receives menu accelerators. Never type through the hidden field.
    QTest.keySequence(focused if focused and focused.isVisible() else window, chord)
    QTest.qWait(20)
    _check(window)
