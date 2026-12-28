"""Undo writes bound to the same file and folders for the entire compare/write interval.

The caller keeps recovery bytes in its undo receipt. Sharing denies other opens for reads/writes/deletion while
content changes, so readers cannot observe a half-written file. Ancestor handles prevent folder redirection.
Mac and Linux have no share locks: there every folder and the file stay open by descriptor, no name is reached through
a link, and after the write the name must still lead to the file that was written.
Hard links are refused before writing and checked again afterwards; a link appearing during a write restores the
preimage before releasing the handle. Unsupported hosts refuse instead of using an unprotected replacement.
"""
from __future__ import annotations

import errno
import os
import stat
from contextlib import ExitStack, suppress
from functools import lru_cache
from pathlib import Path


class FileGuardError(OSError):
    def __init__(self, code: str, message: str, *, partial: bool = False):
        super().__init__(message)
        self.code, self.partial = code, partial


@lru_cache(maxsize=1)
def _api():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    return kernel


def _open(kernel, path, access, share, disposition, flags):
    import ctypes
    handle = kernel.CreateFileW(str(path), access, share, None, disposition, flags, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def _delete_on_close(kernel, stream):
    import ctypes, msvcrt
    from ctypes import wintypes
    flag = wintypes.BOOL(True)
    if not kernel.SetFileInformationByHandle(msvcrt.get_osfhandle(stream.fileno()), 4,
                                             ctypes.byref(flag), ctypes.sizeof(flag)):
        raise ctypes.WinError(ctypes.get_last_error())


def _put(stream, data: bytes):
    """Write and persist bytes through the already held handle; never reopen its path."""
    stream.seek(0)
    view = memoryview(data)
    while view:
        count = stream.write(view)
        if not count:
            raise OSError('The undo write stopped before all bytes were saved.')
        view = view[count:]
    stream.truncate()
    os.fsync(stream.fileno())


def supported() -> bool:
    return os.name == 'nt' or hasattr(os, 'O_NOFOLLOW') and {os.open, os.stat, os.unlink} <= os.supports_dir_fd


def _hold_posix(held: ExitStack, root: Path, folder: Path) -> int:
    """Every folder from root down to this one stays open, and none is a link. Returns the descriptor of the last one."""
    fd = None
    for part in (root, *folder.relative_to(root).parts):
        try:
            fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError as error:
            if error.errno in {errno.ELOOP, errno.ENOTDIR}:
                raise FileGuardError('path_changed', 'The undo folder moved or became a link; nothing was written.') from error
            raise
        held.callback(os.close, fd)
    return fd


def _hold_windows(held: ExitStack, kernel, root: Path, folder: Path) -> None:
    """The same with handles. OPEN_REPARSE_POINT opens a link itself, so it can be refused before following it."""
    parent = root
    for part in (None, *folder.relative_to(root).parts):
        parent = parent if part is None else parent / part
        handle = _open(kernel, parent, 0x80000000, 3, 3, 0x02000000 | 0x00200000)
        held.callback(kernel.CloseHandle, handle)
        if not parent.is_dir() or parent.is_symlink() or parent.is_junction() or parent.resolve() != parent:
            raise FileGuardError('path_changed', 'The undo folder moved or became a link; nothing was written.')


def _replace_posix(root: Path, path: Path, before: bytes | None, after: bytes | None, max_bytes: int, mode: int | None = None):
    """The Windows steps below with descriptors. The file is written in place, so its mode and attributes stay, unless
    ``mode`` gives the permissions it had before."""
    changed, earlier = False, None
    try:
        with ExitStack() as held:
            folder = _hold_posix(held, root, path.parent)

            def there():
                try:
                    return os.stat(path.name, dir_fd=folder, follow_symlinks=False)
                except FileNotFoundError:
                    return None
            if before is None and after is None:
                if there() is not None:
                    raise FileGuardError('changed_during_write', 'A file appeared after the undo preview.')
                return
            created = before is None
            try:
                fd = os.open(path.name, os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if created else 0),
                             0o666 if mode is None else mode, dir_fd=folder)
            except OSError as error:
                if error.errno == errno.ELOOP:
                    raise FileGuardError('path_changed', 'The undo file became a link; nothing was written.') from error
                if isinstance(error, PermissionError):
                    raise FileGuardError('file_busy', 'The undo file is read-only or locked. Allow changes to it and try again.') from error
                code = 'changed_during_write' if isinstance(error, (FileExistsError, FileNotFoundError)) else 'file_busy'
                raise FileGuardError(code, 'The undo file changed or is unavailable. Refresh the preview and try again.') from error
            with os.fdopen(fd, 'r+b', buffering=0) as stream:
                def ours():
                    at, mine = there(), os.fstat(stream.fileno())
                    return at is not None and (at.st_dev, at.st_ino) == (mine.st_dev, mine.st_ino)
                try:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise FileGuardError('path_changed', 'The undo path is no longer a plain file; nothing was written.')
                    if os.fstat(stream.fileno()).st_nlink > 1:
                        raise FileGuardError('linked_file', 'This file has another hard link, so undo left it unchanged.')
                    if not created and stream.read(max_bytes + 1) != before or not ours():
                        raise FileGuardError('changed_during_write', 'The file was edited after the undo preview.')
                    if after is None:
                        os.unlink(path.name, dir_fd=folder)
                        return
                    changed = True  # restoration is required even if the next write only partly succeeds
                    _put(stream, after)
                    if mode is not None:
                        earlier = os.fstat(stream.fileno()).st_mode & 0o777
                        with suppress(OSError):  # some disks keep no permissions; the text is what counts
                            os.fchmod(stream.fileno(), mode)
                    if os.fstat(stream.fileno()).st_nlink > 1:
                        raise FileGuardError('linked_file', 'A hard link appeared during undo; the earlier bytes were restored.')
                    if not ours():
                        raise FileGuardError('changed_during_write', 'Another program replaced the file during undo; its version was kept.')
                except (OSError, ValueError) as error:
                    if changed or created:
                        try:
                            _put(stream, before if before is not None else b'')
                            if earlier is not None:
                                with suppress(OSError):
                                    os.fchmod(stream.fileno(), earlier)
                            if created and ours():
                                os.unlink(path.name, dir_fd=folder)
                            changed = False
                        except OSError as recovery:
                            raise FileGuardError('write_failed', 'The undo write and its restore failed. Earlier bytes remain in the recovery record.',
                                                 partial=True) from recovery
                    if isinstance(error, FileGuardError):
                        raise
                    raise FileGuardError('write_failed', 'The undo write failed; its earlier bytes were restored.') from error
    except FileGuardError:
        raise
    except OSError as error:
        raise FileGuardError('write_failed' if changed else 'file_busy',
                             'The file operation could not finish; inspect its recovery record.' if changed else
                             'The undo folder or file is in use or unavailable. Refresh the preview and try again.',
                             partial=changed) from error


def _folder(root: Path, path: Path, act):
    """act(name, folder's descriptor) with every folder above ``path`` held; on Windows act(path, None)."""
    if not supported():
        raise FileGuardError('unsupported_host', 'Safe undo writes are not available on this host yet.')
    if not root.is_absolute() or not path.is_relative_to(root) or path == root or '..' in path.parts:
        raise FileGuardError('outside_folder', 'The undo folder is outside its saved project folder.')
    try:
        with ExitStack() as held:
            if os.name == 'nt':
                _hold_windows(held, _api(), root, path.parent)
                return act(path, None)
            return act(path.name, _hold_posix(held, root, path.parent))
    except FileGuardError:
        raise
    except OSError as error:
        raise FileGuardError('file_busy', 'A folder that undo needs is in use or unavailable. Refresh the preview and try again.') from error


def _is_plain_folder(name, fd) -> bool:
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    return stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400  # 0x400: a junction


def make_folder(root: Path, path: Path) -> bool:
    """Make one folder below a folder that is there. False: a folder of this name is there already. A link or a file of
    this name is left alone and refused."""
    def act(name, fd):
        try:
            os.mkdir(name, dir_fd=fd)
            return True
        except FileExistsError:
            if _is_plain_folder(name, fd):
                return False
            raise FileGuardError('changed_during_write', 'Something else is now where the folder was; it is left as it is.') from None
    return _folder(Path(root), Path(path), act)


def remove_folder(root: Path, path: Path) -> bool:
    """Take one folder away when it is empty. False: it holds something, is no plain folder, or is gone already."""
    def act(name, fd):
        try:
            if not _is_plain_folder(name, fd):
                return False
            os.rmdir(name, dir_fd=fd)
            return True
        except OSError:  # not empty, gone, or somebody works in it
            return False
    try:
        return _folder(Path(root), Path(path), act)
    except FileGuardError:
        return False


def replace_checked(root: Path, path: Path, before: bytes | None, after: bytes | None, *, max_bytes: int,
                    mode: int | None = None):
    """One file operation, with compare/write/delete/failed-write restore under the same exclusive handle.

    No directory creation here: a missing parent is a conflict (make_folder is asked for on its own). A partial failure is reported explicitly when even the
    held-handle restore fails; the caller must retain its recovery receipt and never report that nothing changed.
    ``mode``: the permissions the file gets (Windows keeps them with the folder instead); None leaves them.
    """
    if not supported():
        raise FileGuardError('unsupported_host', 'Safe undo writes are not available on this host yet.')
    root, path = Path(root), Path(path)
    if not root.is_absolute() or not path.is_absolute() or not path.is_relative_to(root) or path == root or '..' in path.parts:
        raise FileGuardError('outside_folder', 'The undo file is outside its saved project folder.')
    if any(data is not None and len(data) > max_bytes for data in (before, after)):
        raise FileGuardError('too_large', 'This file is too large to undo safely here.')
    if os.name != 'nt':
        return _replace_posix(root, path, before, after, max_bytes, mode)
    import msvcrt
    kernel = _api()
    changed = False
    try:
        with ExitStack() as held:
            _hold_windows(held, kernel, root, path.parent)
            if before is None and after is None:
                if path.exists() or path.is_symlink():
                    raise FileGuardError('changed_during_write', 'A file appeared after the undo preview.')
                return
            created = before is None
            try:
                handle = _open(kernel, path, 0xC0010000, 0, 1 if created else 3, 0x80 | 0x00200000)
            except OSError as error:
                code = 'changed_during_write' if created and error.winerror in {80, 183} else 'file_busy'
                raise FileGuardError(code, 'The undo file changed or is in use. Close its editor or refresh the preview.') from error
            try:
                fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
            except OSError:
                kernel.CloseHandle(handle)
                raise
            with os.fdopen(fd, 'r+b', buffering=0) as stream:
                try:
                    if path.is_symlink() or path.is_junction() or path.resolve() != path:
                        raise FileGuardError('path_changed', 'The undo file became a link; nothing was written.')
                    if os.fstat(stream.fileno()).st_nlink != 1:
                        raise FileGuardError('linked_file', 'This file has another hard link, so undo left it unchanged.')
                    current = stream.read(max_bytes + 1)
                    if not created and current != before:
                        raise FileGuardError('changed_during_write', 'The file was edited after the undo preview.')
                    changed = True  # restoration is required even if the next write only partly succeeds
                    if after is None:
                        _delete_on_close(kernel, stream)
                    else:
                        _put(stream, after)
                        if os.fstat(stream.fileno()).st_nlink != 1:
                            raise FileGuardError('linked_file', 'A hard link appeared during undo; the earlier bytes were restored.')
                except (OSError, ValueError) as error:
                    if changed or created:
                        try:
                            _put(stream, before if before is not None else b'')
                            if created:
                                _delete_on_close(kernel, stream)
                            changed = False
                        except OSError as recovery:
                            raise FileGuardError('write_failed', 'The undo write and its restore failed. Earlier bytes remain in the recovery record.',
                                                 partial=True) from recovery
                    if isinstance(error, FileGuardError):
                        raise
                    raise FileGuardError('write_failed', 'The undo write failed; its earlier bytes were restored.') from error
    except FileGuardError:
        raise
    except OSError as error:
        raise FileGuardError('write_failed' if changed else 'file_busy',
                             'The file operation could not finish; inspect its recovery record.' if changed else
                             'The undo folder or file is in use or unavailable. Refresh the preview and try again.',
                             partial=changed) from error
