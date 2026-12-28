
import json
p = "C:/Users/user/Projects/Neyvia/scratch/disk_D.json"
j = json.load(open(p, encoding="utf-8"))
print("top keys:", list(j.keys()))
for k, v in j.items():
    if isinstance(v, list):
        print(k, "list len", len(v), "first:", json.dumps(v[0])[:400] if v else None)
    elif isinstance(v, dict):
        print(k, "dict keys", list(v.keys())[:8], json.dumps(v)[:300])
    else:
        print(k, "=", v)
