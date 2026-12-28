
import json, os
p = "C:/Users/user/Projects/Neyvia/scratch/disk_D.json"
print("mtime", os.path.getmtime(p))
d = json.load(open(p, encoding="utf-8"))
print("keys:", list(d.keys()))
print("finished", d.get("finished"), "elapsed", d.get("elapsed_seconds") or d.get("elapsed"))
ch = d.get("children") or []
print("children:", len(ch))
for c in sorted(ch, key=lambda x: -(x.get("bytes") or 0)):
    print("  %-34s %9.2f GB %7d files" % (c.get("name") or c.get("path"), (c.get("bytes") or 0)/2**30, c.get("file_count") or c.get("files") or 0))
b = d.get("buckets") or {}
print("buckets:")
for k, v in b.items():
    if isinstance(v, dict):
        print("  %-12s %9.2f GB %7d f" % (k, (v.get("bytes") or 0)/2**30, v.get("file_count") or v.get("count") or 0))
