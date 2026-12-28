"""Browser export shortcuts. Reads installation/profile metadata only, never login stores."""
from __future__ import annotations

import configparser
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess


def _plain_path(path):
    from .neyvia_browser import is_link
    return not any(is_link(p) for p in (path, *path.parents))


def _metadata(path):
    try:
        if not _plain_path(path) or path.stat().st_size > 2 * 1024 * 1024:
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def discover():
    """Known Windows install locations + Local State / profiles.ini; no database access."""
    if os.name != "nt":
        return []
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    roaming = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    programs = [Path(os.environ[key]) for key in ("PROGRAMFILES", "PROGRAMFILES(X86)") if os.environ.get(key)]
    specs = [
        ("chrome", "Chrome", "Google/Chrome/Application/chrome.exe", local / "Google/Chrome/User Data", "chrome://password-manager/settings"),
        ("edge", "Edge", "Microsoft/Edge/Application/msedge.exe", local / "Microsoft/Edge/User Data", "edge://wallet/passwords"),
        ("brave", "Brave", "BraveSoftware/Brave-Browser/Application/brave.exe", local / "BraveSoftware/Brave-Browser/User Data", "brave://password-manager/settings"),
        ("firefox", "Firefox", "Mozilla Firefox/firefox.exe", roaming / "Mozilla/Firefox", "about:logins"),
        ("opera", "Opera", "Opera/launcher.exe", roaming / "Opera Software/Opera Stable", "opera://password-manager/settings"),
        ("opera-gx", "Opera GX", "Opera GX/launcher.exe", roaming / "Opera Software/Opera GX Stable", "opera://password-manager/settings"),
    ]
    found = []
    for browser, label, relative, root, url in specs:
        candidates = [base / relative for base in [local, *programs]]
        if browser.startswith("opera"):
            candidates += [local / "Programs" / relative, local / "Programs" / relative.replace("launcher.exe", "opera.exe")]
        # App Paths also covers installs on a different drive; registry values are never executed as shell text.
        import winreg
        for hive in (() if browser.startswith("opera") else (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)):
            try:
                with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + Path(relative).name) as key:
                    value = winreg.QueryValue(key, None)
                    if isinstance(value, str):
                        candidates.append(Path(value.strip('"')))
            except OSError:
                pass
        executable = next((p for p in candidates if p.is_file() and _plain_path(p)), None)
        if executable is None:
            continue
        profiles = []
        if browser == "firefox":
            ini = root / "profiles.ini"
            try:
                if _plain_path(ini) and ini.stat().st_size < 256 * 1024:
                    config = configparser.ConfigParser(interpolation=None)
                    config.read(ini, encoding="utf-8")
                    for section in config.sections():
                        if section.startswith("Profile"):
                            name = config.get(section, "Name", fallback="")
                            path = config.get(section, "Path", fallback="")
                            directory = root / path if config.getboolean(section, "IsRelative", fallback=True) else Path(path)
                            if name and directory.is_dir() and _plain_path(directory):
                                profiles.append((name, name))
            except (OSError, ValueError, configparser.Error):
                pass
        else:
            metadata = _metadata(root / "Local State").get("profile", {})
            cache = metadata.get("info_cache", {}) if isinstance(metadata, dict) else {}
            if isinstance(cache, dict):
                for directory, info in cache.items():
                    if (isinstance(directory, str) and directory not in {"", ".", ".."} and Path(directory).name == directory and
                            (root / directory).is_dir() and _plain_path(root / directory)):
                        name = info.get("name") if isinstance(info, dict) else None
                        profiles.append((directory, name if isinstance(name, str) and name else directory))
            if not profiles and root.is_dir() and _plain_path(root):
                # Opera's stable data root is itself a profile on older versions.
                if browser.startswith("opera"):
                    profiles.append(("", "Personal"))
                else:
                    profiles += [(p.name, p.name) for p in root.iterdir() if
                                 (p.name == "Default" or p.name.startswith("Profile ")) and p.is_dir() and _plain_path(p)]
        if not profiles:
            profiles = [("", "Default profile")]
        for directory, name in profiles[:100]:
            source_id = hashlib.sha256((browser + "\0" + str(root) + "\0" + directory).encode()).hexdigest()[:24]
            found.append({"id": source_id, "browser": label, "profile": " ".join(name.split())[:80],
                          "exportUrl": url, "instruction": "Open the menu (⋯), choose Export Logins, and save the CSV to Downloads." if browser == "firefox" else
                          "Choose Export passwords and save the CSV to Downloads.",
                          "_executable": executable, "_directory": directory, "_firefox": browser == "firefox"})
    return found


def public_source(source):
    return {k: v for k, v in source.items() if not k.startswith("_")}


def open_export(source):
    command = [str(source["_executable"])]
    directory = source["_directory"]
    if directory:
        command += ["-P", directory] if source["_firefox"] else ["--profile-directory=" + directory]
    command += ["-new-tab"] if source["_firefox"] else ["--new-window"]
    command.append(source["exportUrl"])
    from .person_windows import for_the_person
    for_the_person(subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    close_fds=True))  # Only a fixed internal URL and profile name, never exported contents.


def downloads_directory():
    """Windows Known Folder honours moved/OneDrive Downloads folders."""
    from .platform_config import known_folder
    return known_folder("Downloads")


def pick_export():
    """PC-native picker. Export bytes and paths never pass through a model or upload."""
    from ctypes import wintypes
    class OpenFileName(ctypes.Structure):
        _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
                    ("lpstrFilter", wintypes.LPCWSTR), ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
                    ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR), ("nMaxFile", wintypes.DWORD),
                    ("lpstrFileTitle", wintypes.LPWSTR), ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
                    ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD), ("nFileOffset", wintypes.WORD),
                    ("nFileExtension", wintypes.WORD), ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", ctypes.c_ssize_t),
                    ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR), ("pvReserved", ctypes.c_void_p),
                    ("dwReserved", wintypes.DWORD), ("FlagsEx", wintypes.DWORD)]
    buffer = ctypes.create_unicode_buffer(32768)
    dialog = OpenFileName()
    dialog.lStructSize = ctypes.sizeof(dialog)
    dialog.lpstrFilter = "Password exports (*.csv;*.json;*.1pux)\0*.csv;*.json;*.1pux\0\0"
    dialog.lpstrFile = ctypes.cast(buffer, wintypes.LPWSTR)
    dialog.nMaxFile = len(buffer)
    dialog.lpstrTitle = "Import saved passwords — the export will be overwritten and deleted after import"
    dialog.Flags = 0x00001000 | 0x00000800 | 0x00000008 | 0x00080000 | 0x02000000  # file/path exist, no chdir, Explorer, no Recent entry
    from .person_windows import own_dialog
    with own_dialog():
        chosen = ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(dialog))
    if not chosen:
        if ctypes.windll.comdlg32.CommDlgExtendedError():
            raise OSError("File picker unavailable")
        return None
    return Path(buffer.value)
