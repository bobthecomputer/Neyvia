"""dir_size_one.py - total size of one or more directories, printed as they finish."""
import os
import sys
import threading
import time

started = time.time()
lock = threading.Lock()
total = [0]
files = [0]


def walk(path):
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
                    stack.append(entry.path)
                else:
                    size = entry.stat(follow_symlinks=False).st_size
                    with lock:
                        total[0] += size
                        files[0] += 1
            except (PermissionError, OSError):
                continue


for root in sys.argv[1:]:
    walk(root)
print("%s  %.1f GB  %d files  %.1fs" % (sys.argv[1:], total[0] / 1073741824.0, files[0], time.time() - started), flush=True)