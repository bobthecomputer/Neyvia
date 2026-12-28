#!/usr/bin/env python3
"""disk_map.py - fast categorized disk map, stdlib only, one JSON any agent can read.

usage:
  python disk_map.py --root D:\\ --top 25
  python disk_map.py --root C:\\ --json C:\\Users\\user\\.neyvia\\cache\\diskmap_C.json --max-seconds 240

Output: per-category totals (what to delete, what to review, what to keep),
the heaviest directories at --depth, and the heaviest files anywhere.
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

SKIP = {"$recycle.bin", "system volume information", "$windows.~bt", "$windows.~ws",
        "recovery", "config.msi", "perflogs"}

MODEL_EXT = {".gguf", ".safetensors", ".onnx", ".ckpt", ".pt", ".pth", ".npz"}
ARCHIVE_EXT = {".rar", ".zip", ".7z", ".iso", ".tar", ".gz", ".xz", ".zst"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
DUMP_EXT = {".dmp", ".etl", ".log", ".wer", ".mdmp"}
INSTALLER_EXT = {".exe", ".msi", ".msix", ".appx"}


# (category, verdict, explanation) - verdict is the only thing an agent needs
RULES = [
    ("recycle_bin", "delete", "corbeille: rien a garder",
     lambda p, e, n: "$recycle.bin" in p or "/$recycle.bin" in p),
    ("dev_cache", "delete", "caches reconstruisibles (node_modules, venv, pycache, pip, npm)",
     lambda p, e, n: any(k in p for k in ("\\node_modules\\", "\\.venv\\", "\\venv\\", "\\__pycache__\\",
                                          "\\pip\\cache", "\\npm-cache", "\\yarn-cache", "\\pnpm-store",
                                          "\\.pytest_cache", "\\temp\\pip-", "\\.git\\objects\\pack"))),
    ("ai_models", "review", "poids de modeles locaux: garder ceux qui servent",
     lambda p, e, n: e in MODEL_EXT or any(k in p for k in ("\\huggingface\\hub", "\\.ollama\\models",
                                                             "\\lm-studio\\models", "\\llama.cpp\\models"))),
    ("codex_history", "review", "sessions et logs Codex accumules",
     lambda p, e, n: "\\.codex\\" in p or "\\codex\\sessions\\" in p or "\\.claude\\projects\\" in p),
    ("archives", "review", "archives et images disque",
     lambda p, e, n: e in ARCHIVE_EXT),
    ("games", "keep", "jeux installes: ne pas casser une install sans ordre",
     lambda p, e, n: any(k in p for k in ("\\steamapps\\common\\", "\\epic games\\", "\\gog games\\",
                                          "\\cyberpunk 2077\\", "\\games\\", "\\battle.net\\"))),
    ("video", "review", "captures et videos",
     lambda p, e, n: e in VIDEO_EXT),
    ("dumps_logs", "delete", "dumps, traces et logs applicatifs",
     lambda p, e, n: e in DUMP_EXT or "\\crashdumps\\" in p),
    ("installers", "review", "installeurs telecharges",
     lambda p, e, n: e in INSTALLER_EXT and ("\\downloads\\" in p or "\\temp\\" in p)),
    ("temp", "delete", "temp systeme et applications",
     lambda p, e, n: "\\temp\\" in p or "\\tmp\\" in p or "\\cache\\" in p or "\\cache2\\" in p),
]


def classify(path_lower, ext, name_lower):
    for category, verdict, why, test in RULES:
        if test(path_lower, ext, name_lower):
            return category, verdict, why
    return "other", "keep", "le reste"


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%.1f %s" % (n, unit)
        n /= 1024.0


def scan(root, depth, max_seconds):
    started = time.time()
    cat = defaultdict(lambda: {"bytes": 0, "files": 0, "examples": []})
    dir_agg = defaultdict(int)
    file_rows = []
    root_len = len(root.rstrip("\\"))
    stack = [root]
    files = 0
    timed_out = False
    while stack:
        current = stack.pop(0)
        try:
            entries = list(os.scandir(current))
        except (PermissionError, OSError):
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    low = entry.name.lower()
                    if low in SKIP or entry.is_symlink():
                        continue
                    stack.append(entry.path)
                    continue
                size = entry.stat(follow_symlinks=False).st_size
            except (PermissionError, OSError):
                continue
            files += 1
            path = entry.path
            low = path.lower()
            ext = os.path.splitext(entry.name)[1].lower()
            bucket = cat[classify(low, ext, entry.name.lower())[0] if False else classify(low, ext, entry.name.lower())[0]]
            bucket = cat[classify(low, ext, entry.name.lower())[0]]
            bucket["bytes"] += size
            bucket["files"] += 1
            holder = bucket["examples"]
            if len(holder) < 8 and size > 200 * 1024 * 1024:
                holder.append([path, size])
            if size > 100 * 1024 * 1024:
                file_rows.append((size, path))
            parts = path[root_len:].strip("\\").split("\\")
            key = root.rstrip("\\") + "\\" + "\\".join(parts[:depth])
            dir_agg[key] += size
        if time.time() - started > max_seconds:
            timed_out = True
            break
    return cat, dir_agg, file_rows, files, timed_out


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--depth", type=int, default=2)
    parser.add_argument("--max-seconds", type=int, default=240)
    parser.add_argument("--json", dest="json_out", default="")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    cat, dir_agg, file_rows, files, timed_out = scan(root, args.depth, args.max_seconds)
    reasons = {c: (v, w) for c, v, w, _t in RULES}
    categories = []
    for name, bucket in sorted(cat.items(), key=lambda kv: -kv[1]["bytes"]):
        verdict, why = reasons.get(name, ("keep", "le reste"))
        categories.append({"category": name, "verdict": verdict, "why": why,
                           "gb": round(bucket["bytes"] / 1024.0 ** 3, 2),
                           "files": bucket["files"],
                           "examples": [{"path": p, "gb": round(s / 1024.0 ** 3, 2)} for p, s in bucket["examples"][:5]]})
    file_rows.sort(reverse=True)
    dirs = sorted(dir_agg.items(), key=lambda kv: -kv[1])[:args.top]
    dead = {c["category"] for c in categories if c["verdict"] == "delete"}
    reclaimable = sum(c["gb"] for c in categories if c["verdict"] == "delete")
    report = {"root": root, "scanned_files": files, "truncated": timed_out,
              "reclaimable_delete_gb": round(reclaimable, 2),
              "delete_categories": sorted(dead),
              "categories": categories,
              "top_dirs": [{"path": p, "gb": round(s / 1024.0 ** 3, 2)} for p, s in dirs],
              "top_files": [{"path": p, "gb": round(s / 1024.0 ** 3, 2)} for s, p in file_rows[:args.top]]}
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=1)
    print("root %s  files %d  reclaimable(deletable) %s" % (root, files, human(reclaimable * 1024 ** 3)))
    for entry in categories:
        print("  %-14s %-7s %10s  %7d files  %s" % (entry["category"], entry["verdict"], human(entry["gb"] * 1024 ** 3), entry["files"], entry["why"]))
    print("heaviest dirs (depth %d)" % args.depth)
    for path, size in dirs[:args.top]:
        print("  %10s  %s" % (human(size), path))
    print("heaviest files")
    for size, path in file_rows[:args.top]:
        print("  %10s  %s" % (human(size), path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))