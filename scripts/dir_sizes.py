"""dir_sizes.py - size of each immediate child of a root, walked in parallel threads."""
import os
import sys
import threading

results = {}
lock = threading.Lock()


def walk(path, acc):
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except (PermissionError, OSError):
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.startswith("$") or entry.is_symlink():
                        continue
                    stack.append(entry.path)
                else:
                    acc[0] += entry.stat(follow_symlinks=False).st_size
                    acc[1] += 1
            except (PermissionError, OSError):
                continue
    with lock:
        results[path] = (acc[0], acc[1])


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%.1f %s" % (n, unit)
        n /= 1024.0


root = sys.argv[1] if len(sys.argv) > 1 else ".\\"
children = [entry.path for entry in os.scandir(root) if entry.is_dir(follow_symlinks=False)]
threads = [threading.Thread(target=walk, args=(path, [0, 0]), daemon=True) for path in children]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
total = 0
for path, (size, count) in sorted(results.items(), key=lambda kv: -kv[1][0]):
    total += size
    print("%12s %9d files  %s" % (human(size), count, path))
print("%12s TOTAL of %d dirs" % (human(total), len(results)))