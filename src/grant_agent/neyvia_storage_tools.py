"""neyvia_storage_tools.py - shared read-only storage map for cleanup decisions.

One Neyvia tool, callable by every agent in this install: neyvia.storage.overview.
The legacy unprefixed name storage.overview still resolves inside call_storage.
It measures the PC's drives and known reclaim lanes and returns a plan. It never
deletes, moves or writes anything, so it is safe to hand to any agent.

Lifted from tools/storage_overview.py (proven CLI) with the report writes removed
and a hard budget clamp so a tool call cannot hang the gateway.
"""
from __future__ import annotations

import heapq
import os
import shutil
import sys
import threading
import time
from concurrent import futures

GB = 1024 ** 3
MB = 1024 ** 2

SKIP_DIRS = {"System Volume Information", "$RECYCLE.BIN", "Config.Msi", "WinSxS",
             "$WINDOWS.~BT", "$Windows.~WS", "Recovery", "PerfLogs"}
RECLAIM_DIRS = {"node_modules", ".next", "dist", "build", "target", ".venv", "venv",
                "__pycache__", ".pytest_cache", ".turbo", "coverage", ".parcel-cache",
                ".gradle", ".mypy_cache", ".ruff_cache", "obj", "bin", "Debug",
                "Release", "packages", ".nuget"}

MAX_ROOTS = 4
MAX_SUMMARY = 8000

DEFINITIONS = [
    ("neyvia.storage.overview",
     "Map this PC's storage read-only: per-drive total/used/free, biggest top-level folders, "
     "biggest single files, dev build dirs that regenerate (node_modules, .next, .venv, dist, "
     "obj), and measured cleanup lanes (temp, recycle bin, update downloads, package caches, "
     "crash dumps, hibernation/page file). Deletes nothing and writes nothing; the scan is "
     "deadline-bounded and marks unfinished subtrees PARTIAL. Use it before ordering any cleanup.",
     {"roots": {"type": "array", "items": {"type": "string"},
                "minItems": 1, "maxItems": MAX_ROOTS,
                "description": "One to four existing local paths, e.g. ['D:/', 'C:/']. Default: system drive. Invalid paths fail without widening the scan."},
      "top": {"type": "integer", "minimum": 1, "maximum": 50,
              "description": "rows per section (default 15)"},
      "budget_s": {"type": "number", "minimum": 5, "maximum": 180,
                   "description": "seconds for the whole scan (default 45); unfinished subtrees come back PARTIAL"},
      "min_file_mb": {"type": "integer", "minimum": 0, "maximum": 200000,
                      "description": "report single files at least this large (default 500)"},
      "candidates": {"type": "boolean",
                     "description": "also measure known temp/cache/recycle paths (slower; default true)"},
      "dup_min_mb": {"type": "integer", "minimum": 0, "maximum": 200000,
                     "description": "group files of this size or larger by name to flag duplicate copies (default 50)"}},
     []),
]


def tool_specs(spec_type):
    return [spec_type(name=name, description=description, category="storage",
                      input_schema={"type": "object", "properties": props,
                                    "required": required,
                                    "additionalProperties": False},
                      mutability_class="read", capabilities=(name,), parallel_safe=False)
            for name, description, props, required in DEFINITIONS]


def drive_row(root: str):
    letter = os.path.splitdrive(os.path.abspath(root))[0]
    volume = letter + os.sep
    if not letter:  # macOS and Linux have no drive letters: the volume is where the folder's disk is mounted
        volume = os.path.abspath(root)
        while not os.path.ismount(volume):
            volume = os.path.dirname(volume)
        letter = volume
    try:
        usage = shutil.disk_usage(volume)
    except OSError:
        return None
    return {"root": root, "drive": letter, "total_gb": round(usage.total / GB, 2),
            "used_gb": round(usage.used / GB, 2), "free_gb": round(usage.free / GB, 2),
            "used_pct": round(100.0 * usage.used / usage.total, 1) if usage.total else 0.0}


class Walker:
    """Deadline-bounded directory measurement shared by all pool workers."""

    def __init__(self, deadline: float, min_file: int = 0, cap: int = 200, dup_min: int = 0):
        self.deadline = deadline
        self.min_file = min_file
        self.cap = cap
        self.dup_min = dup_min
        self.reclaim: dict = {}
        self._reclaim_lock = threading.Lock()
        self._largest: list = []
        self._largest_lock = threading.Lock()
        self._pools: dict = {}
        self._pools_lock = threading.Lock()
        self.truncated = False

    def expired(self) -> bool:
        return time.monotonic() > self.deadline

    def top_largest(self, n: int) -> list:
        with self._largest_lock:
            return heapq.nlargest(n, self._largest)

    def _offer_largest(self, size: int, path: str) -> None:
        if not getattr(self, "record_files", True):
            return
        if size < self.min_file:
            return
        with self._largest_lock:
            heapq.heappush(self._largest, (size, path))
            if len(self._largest) > self.cap:
                heapq.heappop(self._largest)

    def _offer_pool(self, size: int, name: str, path: str) -> None:
        if not getattr(self, "record_files", True):
            return
        # Group files sharing name and byte size; candidates, never verified clones.
        if size < self.dup_min:
            return
        key = (size, name.lower())
        with self._pools_lock:
            if key not in self._pools and len(self._pools) >= 10000:
                self.truncated = True
                return
            rec = self._pools.setdefault(key, {"name": name, "bytes": size, "paths": []})
            if len(rec["paths"]) < 6:
                rec["paths"].append(path)

    def duplicate_groups(self, n: int) -> list:
        # Only inside this method are the pools read, so no lock ordering with largest.
        with self._pools_lock:
            recs = [rec for rec in self._pools.values() if len(rec["paths"]) > 1]
        rows = [{"name": rec["name"], "each_gb": round(rec["bytes"] / GB, 2),
                 "copies": len(rec["paths"]),
                 "potential_reclaim_gb": round(rec["bytes"] * (len(rec["paths"]) - 1) / GB, 2), "verified": False,
                 "paths": list(rec["paths"])} for rec in recs]
        rows.sort(key=lambda row: row["potential_reclaim_gb"], reverse=True)
        return rows[:n]

    def _offer_reclaim(self, kind: str, nbytes: int, sample: str) -> None:
        with self._reclaim_lock:
            rec = self.reclaim.setdefault(kind, {"kind": kind, "bytes": 0, "dirs": 0, "sample": sample})
            rec["bytes"] += nbytes
            rec["dirs"] += 1

    def measure(self, path: str, depth_left: int = 99) -> tuple:
        # Entry-counted deadline checks: a folder with few dirs and many files used
        # to run to completion long past the budget, which made the run overshoot.
        total = 0
        files = 0
        partial = False  # something could not be read, or the time was up
        stack = [(path, 0)]
        seen_dirs = 0
        seen_entries = 0
        while stack:
            cur, depth = stack.pop()
            seen_dirs += 1
            if seen_dirs % 8 == 0 and self.expired():
                partial = True
                break
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        seen_entries += 1
                        if seen_entries >= 256:
                            seen_entries = 0
                            if self.expired():
                                partial = True
                                break
                        try:
                            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                base = entry.name
                                if base in RECLAIM_DIRS and depth <= 6:
                                    sub, count, sub_partial = self.measure(entry.path, depth_left - depth)
                                    self._offer_reclaim(base, sub, entry.path)
                                    total += sub
                                    files += count
                                    partial = partial or sub_partial
                                    continue
                                if base in SKIP_DIRS and cur.count(os.sep) <= 3:
                                    continue
                                if depth < depth_left:
                                    stack.append((entry.path, depth + 1))
                            elif entry.is_file(follow_symlinks=False):
                                size = entry.stat(follow_symlinks=False).st_size
                                total += size
                                files += 1
                                self._offer_largest(size, entry.path)
                                self._offer_pool(size, entry.name, entry.path)
                        except OSError:
                            partial = True
                            continue
            except OSError:
                partial = True
                continue
            if partial and self.expired():  # one unreadable folder, such as another program's, does not end the count
                break
        return total, files, partial


def top_folders(root: str, walker: Walker, workers: int = 8) -> list:
    rows = []
    try:
        with os.scandir(root) as it:
            entries = []
            for entry in it:
                if walker.expired() or len(entries) >= 10000:
                    walker.truncated = True
                    break
                if entry.name not in SKIP_DIRS:
                    entries.append(entry)
    except OSError as exc:
        return [{"name": "(unreadable)", "error": str(exc), "gb": 0.0, "files": 0, "partial": True}]

    def measure_entry(entry):
        try:
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                return None
            if entry.is_dir(follow_symlinks=False):
                size, count, partial = walker.measure(entry.path)
                return {"name": entry.name, "gb": round(size / GB, 2), "files": count, "partial": partial}
            if entry.is_file(follow_symlinks=False):
                size = entry.stat(follow_symlinks=False).st_size
                walker._offer_largest(size, entry.path)
                walker._offer_pool(size, entry.name, entry.path)
                return {"name": entry.name, "gb": round(size / GB, 2), "files": 1, "partial": False}
        except OSError as exc:
            return {"name": entry.name, "gb": 0.0, "files": 0, "partial": True, "error": str(exc)}
        return None

    # Deadline-aware dispatch: stop handing out new folders once the share is spent,
    # give running measurements a short grace to return their partial sums, then
    # record the rest as unmeasured instead of walking on past the budget.
    pool_size = max(2, min(workers, len(entries) or 1))
    pool = futures.ThreadPoolExecutor(max_workers=pool_size)
    running = {}
    collected = set()
    try:
        for entry in entries:
            if walker.expired() and running:
                break
            running[pool.submit(measure_entry, entry)] = entry
        try:
            for done_future in futures.as_completed(list(running), timeout=max(.001, walker.deadline - time.monotonic())):
                try:
                    row = done_future.result()
                except Exception as exc:
                    row = {"name": running[done_future].name, "gb": 0.0, "files": 0, "partial": True, "error": str(exc)}
                if row:
                    rows.append(row)
                collected.add(done_future)
                if walker.expired():
                    break
        except futures.TimeoutError:
            walker.truncated = True
        unfinished = [fut for fut in running if not fut.done()]
        if unfinished:
            futures.wait(unfinished, timeout=2.5)
        for fut, entry in running.items():
            if fut in collected:
                continue
            if fut.done() and not fut.cancelled():
                try:
                    row = fut.result()
                except Exception as exc:
                    row = {"name": entry.name, "gb": 0.0, "files": 0, "partial": True, "error": str(exc)}
                if row:
                    rows.append(row)
            else:
                rows.append({"name": entry.name, "gb": 0.0, "files": 0, "partial": True})
                fut.cancel()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    rows.sort(key=lambda row: row.get("gb", 0), reverse=True)
    return rows


def candidates(walker: Walker) -> list:
    home = os.path.expanduser("~")
    local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
    roaming = os.environ.get("APPDATA", os.path.join(home, "AppData", "Roaming"))
    known = [
        ("recycle", "Recycle Bin", "C:/$Recycle.Bin", "empty it in Explorer"),
        ("temp", "User temp", os.path.join(local, "Temp"), "review age and active-file use before cleanup"),
        ("temp", "Windows temp", "C:/Windows/Temp", "review age and active-file use before cleanup"),
        ("update-cache", "Windows Update downloads", "C:/Windows/SoftwareDistribution/Download",
         "safe after updates finish"),
        ("package-cache", "pip cache", os.path.join(local, "pip", "cache"), "regenerates"),
        ("package-cache", "npm cache", os.path.join(roaming, "npm-cache"), "regenerates"),
        ("package-cache", "pnpm store", os.path.join(local, "pnpm", "store"), "regenerates"),
        ("package-cache", "Yarn cache", os.path.join(local, "Yarn", "Cache"), "regenerates"),
        ("package-cache", "NuGet cache", os.path.join(home, ".nuget", "packages"), "regenerates"),
        ("package-cache", "Gradle cache", os.path.join(home, ".gradle", "caches"), "regenerates"),
        ("review", "Downloads", os.path.join(home, "Downloads"), "review files, do not bulk delete"),
        ("review", "Crash dumps", os.path.join(local, "CrashDumps"), "review diagnostic value before cleanup"),
        ("system", "Hibernation file", "C:/hiberfil.sys", "disable hibernation to free it"),
        ("system", "Page file", "C:/pagefile.sys", "resize in system settings"),
        ("system", "Windows installer cache", "C:/Windows/Installer", "do not delete"),
    ]
    if sys.platform == "darwin":
        library = os.path.join(home, "Library")
        known = [
            ("recycle", "Trash", os.path.join(home, ".Trash"), "empty it in Finder"),
            ("package-cache", "pip cache", os.path.join(library, "Caches", "pip"), "regenerates"),
            ("package-cache", "npm cache", os.path.join(home, ".npm"), "regenerates"),
            ("package-cache", "pnpm store", os.path.join(library, "pnpm", "store"), "regenerates"),
            ("package-cache", "Yarn cache", os.path.join(library, "Caches", "Yarn"), "regenerates"),
            ("package-cache", "Homebrew downloads", os.path.join(library, "Caches", "Homebrew"), "regenerates"),
            ("package-cache", "Gradle cache", os.path.join(home, ".gradle", "caches"), "regenerates"),
            ("package-cache", "Xcode build data", os.path.join(library, "Developer", "Xcode", "DerivedData"), "regenerates at the next build"),
            ("review", "Downloads", os.path.join(home, "Downloads"), "review files, do not bulk delete"),
            ("review", "Crash reports", os.path.join(library, "Logs", "DiagnosticReports"), "review diagnostic value before cleanup"),
        ]
    out = []
    for kind, label, path, note in known:
        path = os.path.normpath(path)
        if not os.path.exists(path):
            continue
        try:
            if os.path.isfile(path):
                size = os.path.getsize(path)
                out.append({"kind": kind, "label": label, "path": path, "gb": round(size / GB, 2),
                            "files": 1, "note": note, "partial": False})
                continue
            size, count, partial = walker.measure(path)
            out.append({"kind": kind, "label": label, "path": path, "gb": round(size / GB, 2),
                        "files": count, "note": note, "partial": partial})
        except OSError as exc:
            out.append({"kind": kind, "label": label, "path": path, "gb": 0.0, "files": 0,
                        "note": "%s (unreadable: %s)" % (note, exc), "partial": True})
    out.sort(key=lambda row: row["gb"], reverse=True)
    return out


def human(report: dict) -> str:
    lines = ["# storage overview  %s (read-only, budget %.0fs, took %.1fs)"
             % (report["generated_at"], report["budget_s"], report["duration_s"])]
    if report.get("partial"):
        lines.append("PARTIAL SCAN - the budget ran out while measuring; those folder figures are lower bounds.")
    if report.get("candidates_partial"):
        if report.get("candidates"):
            lines.append("Cleanup candidates are a lower bound - the budget ended mid-measure.")
        else:
            lines.append("Cleanup candidates were not measured (no budget left after the scan).")
    lines.append("")
    for row in report["drives"]:
        lines.append("drive %-3s total %7.1f GB  used %7.1f GB  free %7.1f GB  (%4.1f%% used)"
                     % (row["drive"], row["total_gb"], row["used_gb"], row["free_gb"], row["used_pct"]))
    for root in report["roots"]:
        lines.append("")
        lines.append("## %s  (%.1f GB scanned, %s files%s)"
                     % (root["root"], root["scanned_gb"], format(root["files"], ","),
                        ", PARTIAL" if root["partial"] else ""))
        for row in root["folders"][:report["top"]]:
            lines.append("  %8.2f GB  %9s files  %s%s"
                         % (row["gb"], format(row.get("files", 0), ","), row["name"],
                            "  <PARTIAL>" if row.get("partial") else ""))
    if report["largest_files"]:
        lines += ["", "## largest files (>= %d MB)" % report["min_file_mb"]]
        for size, path in report["largest_files"][:report["top"]]:
            lines.append("  %8.2f GB  %s" % (size / GB, path))
    if report["reclaim_dirs"]:
        lines += ["", "## build/cache directory names (review contents before cleanup)"]
        for rec in report["reclaim_dirs"][:report["top"]]:
            lines.append("  %8.2f GB  %4d dirs  %s   e.g. %s"
                         % (rec["bytes"] / GB, rec["dirs"], rec["kind"], rec["sample"]))
    if report["candidates"]:
        lines += ["", "## cleanup candidates (measured, nothing deleted)"]
        for row in report["candidates"][:report["top"] + 5]:
            lines.append("  %8.2f GB  %-26s %-45s %s%s"
                         % (row["gb"], row["label"], row["path"], row["note"],
                            "  <PARTIAL>" if row.get("partial") else ""))
    if report.get("duplicates"):
        lines += ["", "## possible duplicates: same name + size (>= %d MB), contents NOT compared"
                  % report.get("dup_min_mb", 50)]
        for row in report["duplicates"]:
            lines.append("  %8.2f GB potential only  %d matches x %.2f GB  %s"
                         % (row["potential_reclaim_gb"], row["copies"], row["each_gb"], row["name"]))
            for path in row["paths"][:3]:
                lines.append("                    %s" % path)
    lines += ["", "read-only scan: no file was deleted, moved or written."]
    return "\n".join(lines)


def overview(roots=None, top: int = 15, budget_s: float = 45.0, min_file_mb: int = 500,
             include_candidates: bool = True, dup_min_mb: int = 50) -> dict:
    top = max(1, min(int(top), 50))
    budget_s = max(5.0, min(float(budget_s), 180.0))
    min_file_mb = max(0, min(int(min_file_mb), 200000))
    dup_min_mb = max(0, min(int(dup_min_mb), 200000))
    system = os.environ.get("SystemDrive", "C:") + os.sep if os.name == "nt" else os.path.expanduser("~")
    requested = [system] if roots is None else roots
    if not isinstance(requested, list) or not 1 <= len(requested) <= MAX_ROOTS:
        raise ValueError("Choose one to four existing local folders or drives")
    resolved, seen = [], set()
    for raw in requested:
        if not isinstance(raw, str) or not raw.strip() or raw.startswith(("\\\\", "//")):
            raise ValueError("Choose an existing local path; network roots are not scanned")
        norm = os.path.abspath(raw)
        if not os.path.isdir(norm) or os.path.islink(norm) or getattr(os.path, "isjunction", lambda _: False)(norm):
            raise ValueError("Root is missing or a redirected link: " + norm)
        if norm in seen:
            continue
        seen.add(norm)
        resolved.append(norm)
    start = time.monotonic()
    root_phase_end = start + max(4.0, budget_s * 0.72)
    walker = Walker(root_phase_end, min_file_mb * MB, dup_min=dup_min_mb * MB)
    report = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "read_only": True,
              "budget_s": budget_s, "duration_s": 0.0, "top": top,
              "min_file_mb": min_file_mb, "dup_min_mb": dup_min_mb,
              "drives": [], "roots": [], "largest_files": [], "reclaim_dirs": [],
              "candidates": [], "duplicates": [], "partial": True}
    for index, root in enumerate(resolved):
        now = time.monotonic()
        remaining_roots = len(resolved) - index
        left = root_phase_end - now
        if left <= 1.0 and report["roots"]:
            report['roots'].append({'root':root, 'scanned_gb':0, 'files':0, 'partial':True, 'folders':[], 'reason':'No scan budget remained'})
            continue
        share = max(2.0, left / remaining_roots)
        walker.deadline = now + share
        row = drive_row(root)
        if row:
            report["drives"].append(row)
        folders = top_folders(root, walker)
        report["roots"].append({
            "root": root,
            "scanned_gb": round(sum(folder["gb"] for folder in folders), 2),
            "files": sum(folder.get("files", 0) for folder in folders),
            "partial": walker.expired() or any(folder.get("partial") for folder in folders),
            "folders": folders})
    scan_reclaim = list(walker.reclaim.values())
    for row in report["roots"]:
        row['folderCount'] = len(row['folders'])
        row["folders"] = row["folders"][:top]
    if include_candidates:
        walker.deadline = start + budget_s
        if walker.expired():
            report["candidates_partial"] = True
        else:
            walker.record_files = False
            try:
                report["candidates"] = candidates(walker)
            finally:
                walker.record_files = True
            report["candidates_partial"] = walker.expired()
    report["largest_files"] = [[size, path] for size, path in walker.top_largest(top)]
    report["reclaim_dirs"] = sorted(scan_reclaim, key=lambda rec: rec["bytes"], reverse=True)
    report["duplicates"] = walker.duplicate_groups(top)
    report["partial"] = walker.truncated or report.get('candidates_partial', False) or any(root["partial"] for root in report["roots"])
    report['limits'] = {'perRootEntries':10000,'duplicateGroups':10000,'followsLinks':False,'contentDuplicatesVerified':False}
    report["duration_s"] = round(time.monotonic() - start, 1)
    return report


def call_storage(root, name: str, args: dict) -> dict:
    """root (the active workspace) is accepted for the native tool contract and unused."""
    tool = (name or "").removeprefix("neyvia.storage.").removeprefix("storage.")
    if tool != "overview":
        return {"ok": False, "status": "failed", "error": "unknown storage tool: %s" % tool}
    args = args or {}
    roots = args.get("roots")
    if roots is not None and not isinstance(roots, list):
        return {"ok": False, "status": "failed", "error": "roots must be a list of paths"}
    report = overview(roots=roots, top=args.get("top", 15), budget_s=args.get("budget_s", 45.0),
                      min_file_mb=args.get("min_file_mb", 500),
                      include_candidates=args.get("candidates", True),
                      dup_min_mb=args.get("dup_min_mb", 50))
    summary = human(report)
    return {"ok": True, "status": "completed" if not report["partial"] else "partial",
            "tool": "neyvia.storage.overview", "read_only": True, "partial": report["partial"],
            "summary": summary[:MAX_SUMMARY], "report": report}

def main(argv=None) -> int:
    # CLI lane: works even when a host process still has an older tool registry loaded.
    import argparse
    import json
    parser = argparse.ArgumentParser(prog="neyvia_storage_tools",
                                     description="read-only disk usage inventory")
    parser.add_argument("--roots", nargs="*", default=None, help="paths to scan (default: system drive)")
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument("--budget-s", type=float, default=45.0)
    parser.add_argument("--min-file-mb", type=int, default=500)
    parser.add_argument("--dup-min-mb", type=int, default=50)
    parser.add_argument("--no-candidates", action="store_true")
    parser.add_argument("--json", action="store_true", help="emit the raw report")
    parser.add_argument("--out", default=None, help="write the text (or JSON) report here")
    args = parser.parse_args(argv)
    report = overview(roots=args.roots, top=args.top, budget_s=args.budget_s,
                      min_file_mb=args.min_file_mb,
                      include_candidates=not args.no_candidates,
                      dup_min_mb=args.dup_min_mb)
    payload = json.dumps(report, indent=2) if args.json else human(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(payload)
        print("wrote %s (%s, %d bytes)" % (args.out, "json" if args.json else "text", len(payload)))
    else:
        print(payload[:MAX_SUMMARY])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
