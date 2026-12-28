
import os, time, sys
def probe(path, cap=14.0):
    t0 = time.time(); total = 0; files = 0; stack = [path]; cut = False
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size; files += 1
                    except OSError:
                        pass
        except OSError:
            pass
        if time.time() - t0 > cap:
            cut = True; break
    return total, files, round(time.time()-t0,1), cut
for t in sys.argv[1:]:
    if not os.path.isdir(t):
        print("%-30s MISSING" % t); continue
    s, f, secs, cut = probe(t)
    print("%-30s %9.2f GB %8d f %5.1fs%s" % (t, s/2**30, f, secs, " CAPPED" if cut else ""))
