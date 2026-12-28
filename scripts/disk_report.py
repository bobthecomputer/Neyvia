#!/usr/bin/env python3
"""disk_report.py - where a drive space actually went, readable by agents.

Usage:
    python scripts/disk_report.py --root D:/ --json D:/disk_report_D.json
    python scripts/disk_report.py --root C:/ --top 25 --big 40 --workers 8

The report is checkpointed after every finished top-level child, so a partial file
stays useful while the walk runs. Buckets: delete (safe, rebuildable), review (needs
a human yes), keep (never touched without an order).
"""
import argparse
import json
import os
import queue
import threading
import time

DELETE_DIR_NAMES = {
    "temp", "tmp", "dumps", "logs", "crashdumps", "crashpad", "cache", "caches",
    "node_modules", ".pytest_cache", "__pycache__", ".mypy_cache", ".ruff_cache",
    ".next", ".turbo", ".parcel-cache", "build", ".gradle", ".nuget",
    "wavekeep-chapters", "coverage", ".venv-cache",
}
DELETE_EXTENSIONS = {
    ".dmp", ".mdmp", ".hdmp", ".tmp", ".log", ".etl", ".wer", ".stackdump",
    ".pyc", ".pyo", ".old", ".bak", ".orig", ".part", ".crdownload",
}
MODEL_EXTENSIONS = {".safetensors", ".gguf", ".pt", ".pth", ".onnx", ".ckpt"}
ARCHIVE_EXTENSIONS = {".zip", ".7z", ".rar", ".iso", ".img", ".tar", ".gz", ".xz", ".zst"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
KEEP_DIR_NAMES = {
    "windows", "system32", "syswow64", "program files", "program files (x86)",
    "steamlibrary", "cyberpunk 2077", "games", "drivers", "users",
}


def bucket_for(name, extension, is_dir):
    low = name.lower()
    if is_dir:
        if low in DELETE_DIR_NAMES:
            return "delete"
        if low in KEEP_DIR_NAMES or low.startswith("$recycle"):
            return "keep"
        return "keep"
    if extension in DELETE_EXTENSIONS:
        return "delete"
    if extension in MODEL_EXTENSIONS:
        return "review"
    if extension in ARCHIVE_EXTENSIONS:
        return "review"
    if extension in VIDEO_EXTENSIONS:
        return "review"
    return "keep"


def human(count):
    step = float(count)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if step < 1024 or unit == "TB":
            return "%.1f %s" % (step, unit)
        step /= 1024.0


def walk_child(path, sink):
    size = 0
    count = 0
    threshold = sink["threshold"]
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            handle = os.scandir(current)
        except (PermissionError, OSError):
            continue
        with handle as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.startswith("$"):
                            continue
                        stack.append(entry.path)
                    else:
                        stat = entry.stat(follow_symlinks=False)
                        size += stat.st_size
                        count += 1
                        if stat.st_size >= threshold:
                            extension = os.path.splitext(entry.name)[1].lower()
                            with sink["lock"]:
                                sink["big"].append({
                                    "path": entry.path,
                                    "size": stat.st_size,
                                    "bucket": bucket_for(entry.name, extension, False),
                                })
                except (PermissionError, OSError):
                    continue
    with sink["lock"]:
        sink["done"][path] = {"size": size, "files": count}


def checkpoint(report, sink, json_path, big_limit):
    with sink["lock"]:
        children = dict(sink["done"])
        big = sorted(sink["big"], key=lambda item: -item["size"])
    buckets = {}
    for path, info in children.items():
        key = bucket_for(os.path.basename(path) or path, "", True)
        entry = buckets.setdefault(key, {"bytes": 0, "files": 0, "children": []})
        entry["bytes"] += info["size"]
        entry["files"] += info["files"]
        entry["children"].append({"path": path, "size": info["size"], "files": info["files"]})
    report["children"] = sorted(children.items(), key=lambda kv: -kv[1]["size"])
    report["buckets"] = buckets
    report["big_files"] = big[:big_limit]
    report["finished"] = len(children) == report["child_count"]
    report["elapsed_seconds"] = round(time.time() - report["started"], 1)
    report["visible_bytes"] = sum(info["size"] for info in children.values())
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)


def main():
    parser = argparse.ArgumentParser(description="Sizes per top-level folder plus the biggest files.")
    parser.add_argument("--root", required=True)
    parser.add_argument("--json", default="")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--big", type=int, default=30)
    parser.add_argument("--big-threshold", type=int, default=1 << 30)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    started = time.time()
    children = [entry.path for entry in os.scandir(args.root) if entry.is_dir(follow_symlinks=False)]
    json_path = args.json or os.path.join(os.getcwd(), "disk_report.json")
    sink = {"done": {}, "big": [], "lock": threading.Lock(), "threshold": args.big_threshold}
    report = {
        "root": args.root,
        "big_threshold": args.big_threshold,
        "child_count": len(children),
        "started": started,
        "children": [],
        "buckets": {},
        "big_files": [],
        "finished": False,
    }

    pending = queue.Queue()
    for path in children:
        pending.put(path)

    def worker():
        while True:
            try:
                path = pending.get_nowait()
            except queue.Empty:
                return
            walk_child(path, sink)
            checkpoint(report, sink, json_path, args.big)
            if not args.quiet:
                info = sink["done"][path]
                print("%12s %9d files  %s" % (human(info["size"]), info["files"], path), flush=True)
            pending.task_done()

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, args.workers))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    checkpoint(report, sink, json_path, args.big)

    if not args.quiet:
        print("")
        print("buckets")
        for key in ("delete", "review", "keep"):
            info = report["buckets"].get(key)
            if info:
                print("  %-8s %10s %9d files" % (key, human(info["bytes"]), info["files"]))
        print("  reclaimable now (delete bucket): %s" % human(report["buckets"].get("delete", {}).get("bytes", 0)))
        print("visible total: %s of %d folders" % (human(report["visible_bytes"]), report["child_count"]))
        print("heaviest folders")
        for path, info in report["children"][: args.top]:
            print("%12s %9d files  %s" % (human(info["size"]), info["files"], path))
        print("biggest files")
        for item in report["big_files"][: args.big]:
            print("%12s  %-7s %s" % (human(item["size"]), item["bucket"], item["path"]))
    print("report: %s" % json_path)


if __name__ == "__main__":
    main()