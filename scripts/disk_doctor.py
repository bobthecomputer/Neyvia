"""disk_doctor.py - fast Windows disk accounting for humans and agents.
Language: Python 3.11 on Windows 11, standard library only, no admin needed.
Reads metadata only, one open per directory with large-fetch enumeration, never file contents.

  python disk_doctor.py volume C D
  python disk_doctor.py scan D:/ --out scan_d.ndjson
  python disk_doctor.py top D:/ 512 --out top_d.txt
  python disk_doctor.py report scan_d.ndjson

Every command prints JSON (scan also streams one JSON line per finished top-level child),
so another agent can parse the result instead of guessing from free-space numbers.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import heapq
import json
import os
import sys
import time

K32 = ctypes.WinDLL("kernel32", use_last_error=True)

ATTR_DIRECTORY = 0x10
ATTR_REPARSE = 0x400
INVALID_HANDLE = ctypes.c_void_p(-1).value
FIND_EX_INFO_BASIC = 0
FIND_EX_LARGE_FETCH = 2
FIND_EX_SEARCH_NAME = 0


class WIN32_FIND_DATAW(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wt.DWORD),
        ("ftCreationTime", wt.FILETIME),
        ("ftLastAccessTime", wt.FILETIME),
        ("ftLastWriteTime", wt.FILETIME),
        ("nFileSizeHigh", wt.DWORD),
        ("nFileSizeLow", wt.DWORD),
        ("dwReserved0", wt.DWORD),
        ("dwReserved1", wt.DWORD),
        ("cFileName", wt.WCHAR * 260),
        ("cAlternateFileName", wt.WCHAR * 14),
    ]


K32.FindFirstFileExW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(WIN32_FIND_DATAW),
                                 ctypes.c_int, ctypes.c_void_p, wt.DWORD]
K32.FindFirstFileExW.restype = ctypes.c_void_p
K32.FindNextFileW.argtypes = [ctypes.c_void_p, ctypes.POINTER(WIN32_FIND_DATAW)]
K32.FindNextFileW.restype = wt.BOOL
K32.FindClose.argtypes = [ctypes.c_void_p]
K32.FindClose.restype = wt.BOOL


def extend(path):
    """Prefix past MAX_PATH so deep trees still enumerate."""
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\?\\"):
        return absolute
    return "\\\\?\\" + absolute


def walk(root, top_limit=40):
    """One iterative pass over a tree. Returns bytes, file count, dir count, skips, largest files."""
    started = time.time()
    total_bytes = 0
    file_count = 0
    dir_count = 0
    skipped = []
    largest = []
    stack = [os.path.abspath(root)]
    entry_data = WIN32_FIND_DATAW()
    while stack:
        current = stack.pop()
        pattern = extend(current) + "\\*"
        handle = K32.FindFirstFileExW(pattern, FIND_EX_INFO_BASIC, ctypes.byref(entry_data),
                                      FIND_EX_SEARCH_NAME, None, FIND_EX_LARGE_FETCH)
        if handle in (None, INVALID_HANDLE):
            if os.path.abspath(current) != os.path.abspath(root):
                skipped.append(current)
            continue
        try:
            while True:
                name = entry_data.cFileName
                if name not in (".", ".."):
                    attributes = entry_data.dwFileAttributes
                    if attributes & ATTR_DIRECTORY:
                        dir_count += 1
                        if not attributes & ATTR_REPARSE:
                            stack.append(os.path.join(current, name))
                    else:
                        size = (entry_data.nFileSizeHigh << 32) | entry_data.nFileSizeLow
                        total_bytes += size
                        file_count += 1
                        if len(largest) < top_limit:
                            heapq.heappush(largest, (size, os.path.join(current, name)))
                        elif size > largest[0][0]:
                            heapq.heapreplace(largest, (size, os.path.join(current, name)))
                if not K32.FindNextFileW(ctypes.c_void_p(handle), ctypes.byref(entry_data)):
                    break
        finally:
            K32.FindClose(ctypes.c_void_p(handle))
    biggest = sorted(largest, reverse=True)
    return {
        "root": os.path.abspath(root),
        "seconds": round(time.time() - started, 1),
        "bytes": total_bytes,
        "gib": round(total_bytes / 2 ** 30, 2),
        "files": file_count,
        "dirs": dir_count,
        "skipped_dirs": skipped,
        "largest_files": [{"gib": round(size / 2 ** 30, 3), "path": path} for size, path in biggest],
    }


def volume(letter):
    root = letter if len(letter) == 3 else letter.rstrip(":\\") + ":\\"
    free = ctypes.c_ulonglong()
    total = ctypes.c_ulonglong()
    if not K32.GetDiskFreeSpaceExW(ctypes.c_wchar_p(root), ctypes.byref(free), ctypes.byref(total), None):
        raise OSError(ctypes.get_last_error(), "GetDiskFreeSpaceEx failed for " + root)
    used = total.value - free.value
    return {
        "drive": root,
        "total_gib": round(total.value / 2 ** 30, 2),
        "free_gib": round(free.value / 2 ** 30, 2),
        "used_gib": round(used / 2 ** 30, 2),
        "free_gb": round(free.value / 10 ** 9, 2),
    }


def emit(record, stream):
    line = json.dumps(record, ensure_ascii=False)
    print(line, flush=True)
    if stream is not None:
        stream.write(line + "\n")
        stream.flush()


def scan(path, out_path, top_limit):
    root = os.path.abspath(path)
    stream = open(out_path, "w", encoding="utf-8") if out_path else None
    children = []
    try:
        names = sorted(os.listdir(root))
    except OSError as error:
        raise SystemExit("cannot list " + root + ": " + str(error))
    started = time.time()
    for name in names:
        record = walk(os.path.join(root, name), top_limit)
        record["phase"] = "child"
        record["name"] = name
        children.append(record)
        emit(record, stream)
    visible = {
        "phase": "total",
        "root": root,
        "seconds": round(time.time() - started, 1),
        "children": len(children),
        "bytes": sum(item["bytes"] for item in children),
        "gib": round(sum(item["bytes"] for item in children) / 2 ** 30, 2),
        "files": sum(item["files"] for item in children),
        "skipped_total": sum(len(item["skipped_dirs"]) for item in children),
        "children_sorted": [
            {"name": item["name"], "gib": item["gib"], "files": item["files"], "skipped": len(item["skipped_dirs"])}
            for item in sorted(children, key=lambda item: -item["bytes"])
        ],
    }
    try:
        info = volume(root[:2])
        visible["volume"] = info
        visible["unattributed_gib"] = round(info["used_gib"] - visible["gib"], 2)
    except OSError:
        pass
    emit(visible, stream)
    if stream is not None:
        stream.close()
    return visible


def top(path, min_mib, out_path):
    result = walk(path, top_limit=400)
    keep = [item for item in result["largest_files"] if item["gib"] * 1024 >= min_mib]
    payload = {"phase": "top", "root": result["root"], "seconds": result["seconds"],
               "gib": result["gib"], "files": result["files"], "min_mib": min_mib, "files_over_limit": keep}
    if out_path:
        with open(out_path, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
    print(json.dumps(payload, ensure_ascii=False), flush=True)
    return payload


def report(path):
    rows = []
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("phase") == "child":
                rows.append({"name": record["name"], "gib": record["gib"], "files": record["files"],
                             "skipped": len(record["skipped_dirs"]), "seconds": record["seconds"]})
    rows.sort(key=lambda row: -row["gib"])
    payload = {"phase": "report", "source": path, "children": rows,
               "gib_total": round(sum(row["gib"] for row in rows), 2),
               "files_total": sum(row["files"] for row in rows)}
    print(json.dumps(payload, ensure_ascii=False))
    return payload


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    command = argv[1]
    out_path = None
    if "--out" in argv:
        out_path = argv[argv.index("--out") + 1]
    args = [item for item in argv[2:] if not item.startswith("--") and item != out_path]
    if command == "volume":
        print(json.dumps([volume(letter) for letter in (args or ["C", "D"])], ensure_ascii=False, indent=2))
        return 0
    if command == "scan":
        scan(args[0] if args else "C:/", out_path, top_limit=25)
        return 0
    if command == "top":
        min_mib = int(args[1]) if len(args) > 1 else 512
        top(args[0] if args else "C:/", min_mib, out_path)
        return 0
    if command == "report":
        report(args[0])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
