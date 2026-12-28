"""Office on the agent desktop: the blank document an app opens on, and Excel's own cell values read back.

An Office app started with no file opens on its start screen, which lists recent files with their full paths
(C:\\Users\\<name>\\...): agents read them and they showed in every picture of the take (12 Dec, L5a). Started on a
blank document saved in the chat's folder it opens straight on the document, at a zoom a viewer can read.

A spreadsheet the agent "checked" from a picture is not proof (the judge said "unproven"). read_cells asks the Excel
the session launched for the text of each cell, through its own object model: the workbook is reached through the
grid window of the target process itself.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from urllib.parse import unquote

CELL = re.compile(r"^(?:(?P<sheet>[^!]{1,31})!)?\$?(?P<col>[A-Za-z]{1,3})\$?(?P<row>[0-9]{1,7})$")
DOCUMENTS = {"excel.exe": (".xlsx", "Workbook"), "winword.exe": (".docx", "Document")}


def blank_document(executable, folder, zoom=200):
    """A new blank workbook or document in folder, never overwriting one; None for other apps or when it can't be made."""
    kind = DOCUMENTS.get(Path(str(executable)).name.casefold())
    if not kind or not folder:
        return None
    suffix, stem = kind
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = next(p for n in range(1, 1000) if not (p := folder / (stem + ("" if n == 1 else f" {n}") + suffix)).exists())
        if suffix == ".xlsx":
            from openpyxl import Workbook
            book = Workbook()
            book.active.sheet_view.zoomScale = int(zoom)
            book.save(path)
            _no_autorecover(path)
        else:
            from docx import Document
            document = Document()
            document.settings.element.append(document.settings.element.makeelement(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}zoom",
                {"{http://schemas.openxmlformats.org/wordprocessingml/2006/main}percent": str(int(zoom))}))
            document.save(path)
        return path
    except (OSError, ValueError, ImportError, StopIteration):
        return None


def _no_autorecover(path):
    """AutoRecover off for this workbook (fileRecoveryPr): an agent's Excel that ends abruptly then leaves nothing in
    the PC owner's own Document Recovery list (12 Dec: the agent's takes filled Paul's with "Sunday Shopping List")."""
    import shutil
    import zipfile
    temp = Path(str(path) + ".tmp")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/workbook.xml" and b"fileRecoveryPr" not in data:
                data = data.replace(b"</workbook>", b'<fileRecoveryPr autoRecover="0"/></workbook>', 1)
            target.writestr(item, data)
    shutil.move(str(temp), str(path))


def wants_blank(argv):
    """True when the launch names no document (only switches such as /x)."""
    return not any(a and not a.startswith("/") and not a.startswith("-") for a in argv)


def _grids(pid, classes=("EXCEL7",)):
    """Office's document windows (Excel's grid EXCEL7, Word's _WwG) of the process pid, on whatever desktop this
    thread is bound to."""
    import ctypes
    from ctypes import wintypes as W
    user = ctypes.WinDLL("user32", use_last_error=True)
    tops, grids = [], []
    proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def owned(hwnd, _):
        owner = W.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == int(pid):
            tops.append(hwnd)
        return True

    def child(hwnd, _):
        name = ctypes.create_unicode_buffer(32)
        user.GetClassNameW(hwnd, name, 32)
        if name.value in classes:
            grids.append(hwnd)
        return True

    owned_cb, child_cb = proc(owned), proc(child)
    user.EnumDesktopWindows(user.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId()), owned_cb, 0)
    for hwnd in tops:
        user.EnumChildWindows(hwnd, child_cb, 0)
    return grids


def _native_window(pid, classes=("EXCEL7",)):
    """The Office Window object behind the process's document window (AccessibleObjectFromWindow, OBJID_NATIVEOM).
    Call on a thread already bound to the window's desktop, with COM started."""
    import ctypes
    import pythoncom
    import win32com.client
    grids = _grids(pid, classes)
    if not grids:
        return None
    iid = ctypes.create_string_buffer(bytes(pythoncom.MakeIID("{00020400-0000-0000-C000-000000000046}")), 16)
    pointer = ctypes.c_void_p()
    ctypes.oledll.oleacc.AccessibleObjectFromWindow(grids[0], ctypes.c_long(-16).value & 0xFFFFFFFF, iid, ctypes.byref(pointer))
    try:
        return win32com.client.Dispatch(pythoncom.ObjectFromAddress(pointer.value, pythoncom.IID_IDispatch))
    finally:
        # ObjectFromAddress takes its own reference; the one AccessibleObjectFromWindow handed over is released
        # here, or Office keeps running after Quit for as long as this service lives (12 Dec probe).
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(pointer)


def recovery_listed(word=False):
    """True when the owner's Excel/Word Document Recovery list has entries. Quitting Office with alerts off then
    answers its "see these recovered files later?" question with the default "No, they can be deleted" (12 Dec: a
    graceful Quit emptied the list), so the agent's Office closes its own documents and is never asked to Quit."""
    try:
        import winreg
        app = "Word" if word else "Excel"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Office\16.0\{app}\Resiliency\DocumentRecovery") as key:
            return winreg.QueryInfoKey(key)[0] > 0 or winreg.QueryInfoKey(key)[1] > 0
    except OSError:
        return False


def forget_recent(app, paths, word=False):
    """Take the agent's own documents (exact full paths) out of Office's recent-files list, so they never land in
    the owner's File > Recent (12 Dec: seven scratch workbooks were listed there)."""
    try:
        recent = app.RecentFiles
        for index in range(int(recent.Count), 0, -1):
            item = recent.Item(index)
            names = {str(item.Path).rstrip("\\") + "\\" + str(item.Name), str(item.Name), str(item.Path)}
            if any(name.casefold() in paths for name in names):
                item.Delete()
    except Exception:  # noqa: BLE001 - the list is a courtesy; closing goes on
        pass


def keep_copy(document, folder, word=False):
    """Write a document's unsaved changes to a new file in folder; the document's own file is not touched. The copy's
    path, or None when Office could not write it."""
    name = re.split(r"[\\/]", str(document.FullName))[-1] or "Document"
    stem, dot, suffix = name.rpartition(".")
    stem = stem if dot else name
    try:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = next(p for n in range(1, 1000) if not (p := folder / (stem + ("" if n == 1 else f" {n}") + (dot and dot + suffix))).exists())
        if word:  # Word has no SaveCopyAs: saved under another name, it lets go of the original as it was
            document.SaveAs2(str(path), document.SaveFormat)
        else:
            document.SaveCopyAs(str(path))
        return path
    except Exception:  # noqa: BLE001 - the caller says that no copy could be kept
        return None


def quit_office(pid, bind=None, timeout=8.0, *, own=(), save=False, folder=None, kept=None):
    """Close an agent's Excel or Word through its own Quit. A document nobody changed is closed as it is. Unsaved changes
    are saved in the blank document Neyvia made for the chat (own) and, only with save (the chat may change files without
    asking), in a document of the person's. Without it they go into a copy in folder: End is not a yes to a save the chat
    would have had to ask for. kept receives {"document", "copy"} for each of those; copy is None when it could not be
    written. Untitled documents are discarded.
    True when Quit was asked. A force-close left an AutoRecover copy in the owner's Document Recovery list
    every time (12 Dec); the caller force-closes only when this fails or the process does not exit."""
    asked = []
    own = {str(path).casefold() for path in own}

    def ending(path):
        return [part.casefold() for part in re.split(r"[\\/]", path)[-2:]]

    def made_here(name):
        # A file in a OneDrive folder calls itself by its web address: its folder and name are compared then.
        return name.casefold() in own or "://" in name and ending(unquote(name)) in [ending(path) for path in own]

    def work():
        try:
            if bind:
                bind()
        except Exception:  # noqa: BLE001
            return
        import gc
        import pythoncom

        def close():  # every COM reference lives in here and is gone before COM stops (else Office never exits)
            window = _native_window(pid, ("EXCEL7", "_WwG"))
            if window is None:
                return
            app = window.Application
            word = "Word" in str(app.Name)
            app.DisplayAlerts = 0
            documents = app.Documents if word else app.Workbooks
            mine = set()
            for index in range(int(documents.Count), 0, -1):
                document = documents.Item(index)
                mine.add(str(document.FullName).casefold())
                try:
                    if document.Path and not document.Saved:
                        written = False
                        if save or made_here(str(document.FullName)):
                            try:
                                document.Save()
                                written = True
                            except Exception:  # noqa: BLE001 - a read-only or locked file: the changes go in a copy
                                pass
                        if not written:
                            row = {"document": str(document.FullName), "copy": None}
                            copy = keep_copy(document, folder, word) if folder else None
                            if copy:
                                row["copy"] = str(copy)
                                mine.add(str(copy).casefold())
                            if kept is not None:
                                kept.append(row)
                except Exception:  # noqa: BLE001 - a document that can't save is discarded, never left asking
                    pass
                document.Saved = True
                document.Close(False)  # closed first: a force-close then leaves no entry
            forget_recent(app, mine, word)
            if recovery_listed(word):
                return  # documents are closed above; the caller force-closes an Office with no document open
            app.Quit(0) if word else app.Quit()
            asked.append(True)

        pythoncom.CoInitialize()
        try:
            close()
        except Exception:  # noqa: BLE001 - the caller force-closes
            pass
        finally:
            gc.collect()
            pythoncom.CoUninitialize()

    thread = threading.Thread(target=work, name="cua-quit-office", daemon=True)
    thread.start()
    thread.join(timeout)
    return bool(asked)


def read_cells(pid, refs, timeout=6.0, bind=None):
    """{ref: displayed text} for each cell ref ("A1", "Sheet1!B2") in the Excel process pid, or raises ValueError.
    bind runs first on the reading thread (the agent desktop's bind_thread): Excel's windows answer only a thread on
    their own desktop. The workbook comes from the grid window's own object model (AccessibleObjectFromWindow): an
    Excel started with /x registers no running documents, so a lookup there found nothing (12 Dec probe)."""
    refs = [str(r).strip() for r in refs]
    if not refs or any(not CELL.match(r) for r in refs):
        raise ValueError("cells are A1-style references, optionally Sheet!A1")
    out, failure = {}, []

    def work():
        try:  # the desktop first: a thread that has started COM (importing pythoncom does) can't change desktop
            if bind:
                bind()
        except Exception as exc:  # noqa: BLE001
            failure.append(str(exc)[:200])
            return
        import gc
        import pythoncom

        def read():  # every COM reference lives in here and is gone before COM stops (else Excel never exits)
            window = _native_window(pid)
            if window is None:
                failure.append("No Excel grid window in that process")
                return
            book = window.Application.ActiveWorkbook
            for ref in refs:
                match = CELL.match(ref)
                sheet = book.Worksheets(match["sheet"]) if match["sheet"] else book.ActiveSheet
                out[ref] = str(sheet.Range(match["col"] + match["row"]).Text)

        pythoncom.CoInitialize()
        try:
            read()
        except Exception as exc:  # noqa: BLE001 - reported to the agent as unknown, never as a pass
            failure.append(str(exc)[:200])
        finally:
            gc.collect()
            pythoncom.CoUninitialize()

    thread = threading.Thread(target=work, name="cua-read-cells", daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ValueError("Excel did not answer within %.0f s" % timeout)
    if failure:
        raise ValueError(failure[0])
    return out
