"""Prove the zero-disturbance guard contains a zero-area owned window and still hides a real one.

A console child started by a process with no console of its own gets a ConPTY host window
(class PseudoConsoleWindow, rect 0x0) that still reports IsWindowVisible. Hiding it detaches the
host desktop chain and kills clicks, which is what the 231741 build did. This check creates real
windows, reads their real bounds, and runs the real guard decision path on that observation.
"""
import ctypes as C
import ctypes.wintypes as W
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from grant_agent import cua_guard

user32 = C.WinDLL("user32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)
user32.DefWindowProcW.restype = C.c_ssize_t
user32.DefWindowProcW.argtypes = [C.c_void_p, C.c_uint, C.c_size_t, C.c_ssize_t]
WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, C.c_void_p, C.c_uint, C.c_size_t, C.c_ssize_t)


def _proc(hwnd, message, wparam, lparam):
    return user32.DefWindowProcW(hwnd, message, wparam, lparam)


PROC = WNDPROC(_proc)


class WndClass(C.Structure):
    _fields_ = [("style", C.c_uint), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int),
                ("cbWndExtra", C.c_int), ("hInstance", C.c_void_p), ("hIcon", C.c_void_p),
                ("hCursor", C.c_void_p), ("hbrBackground", C.c_void_p),
                ("lpszMenuName", C.c_wchar_p), ("lpszClassName", C.c_wchar_p)]


def real_window(name, width, height):
    wc = WndClass()
    wc.lpfnWndProc = PROC
    wc.lpszClassName = name
    wc.hInstance = kernel32.GetModuleHandleW(None)
    if not user32.RegisterClassW(C.byref(wc)) and C.get_last_error() != 1410:
        raise SystemExit("RegisterClass failed for " + name)
    hwnd = user32.CreateWindowExW(0, name, name, 0x80000000, 140, 140, width, height, None, None, None, None)
    if not hwnd:
        raise SystemExit("CreateWindowEx failed for " + name)
    user32.ShowWindow(hwnd, 5)
    user32.UpdateWindow(hwnd)
    return int(hwnd)


def rect_of(hwnd):
    box = W.RECT()
    if not user32.GetWindowRect(hwnd, C.byref(box)):
        raise SystemExit("GetWindowRect failed")
    return [box.left, box.top, box.right, box.bottom]


def visible_windows(owned):
    """Read the real input desktop, the same observation the guard collects in its own loop."""
    enum = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    windows, details = {}, {}

    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = W.DWORD()
        user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
        windows[int(hwnd)] = int(pid.value)
        if int(pid.value) in owned:
            details[int(hwnd)] = {"rect": rect_of(int(hwnd)), "extended_style": 0, "cloak": 0,
                                  "zeroOpacity": False, "nativeContainment": False}
        return True

    user32.EnumWindows(enum(each), 0)
    foreground = user32.GetForegroundWindow()
    foreground_pid = W.DWORD()
    if foreground:
        user32.GetWindowThreadProcessId(foreground, C.byref(foreground_pid))
    point = W.POINT()
    user32.GetCursorPos(C.byref(point))
    return {"visible": windows, "window_details": details, "foreground": int(foreground or 0),
            "foreground_pid": int(foreground_pid.value), "cursor": [point.x, point.y]}


def decide(value, owned_pids):
    """Run the guard's own decision path with the production hide call (cua_guard line 715)."""
    hidden = []
    guard = cua_guard.ZeroDisturbanceGuard(owner_pid=os.getpid())
    guard._started = time.monotonic()
    for pid in owned_pids:
        guard.register_pid(pid)
    guard._record_state(value, lambda window: (hidden.append(int(window)), user32.ShowWindow(int(window), 0)))
    return guard, hidden


def main() -> int:
    report = {"guard_source": cua_guard.__file__}
    me = os.getpid()
    zero = real_window("PseudoConsoleWindow", 0, 0)
    actual = real_window("NeyviaProofPopup", 900, 700)
    time.sleep(0.2)
    report["zero_area_hwnd"] = zero
    report["zero_area_rect"] = rect_of(zero)
    report["zero_area_visible_before"] = bool(user32.IsWindowVisible(zero))
    report["real_hwnd"] = actual
    report["real_rect"] = rect_of(actual)
    report["real_visible_before"] = bool(user32.IsWindowVisible(actual))

    guard, hidden = decide(visible_windows({me}), [me])
    report["hide_calls"] = hidden
    report["zero_area_visible_after"] = bool(user32.IsWindowVisible(zero))
    report["real_visible_after"] = bool(user32.IsWindowVisible(actual))
    report["zero_area_contained"] = zero in guard._coverless_windows
    report["real_recorded_hidden"] = actual in guard._hidden
    report["containment_log"] = guard._containment_log
    snapshot = guard.snapshot()
    report["snapshot_coverless"] = snapshot.get("contained_coverless_windows_observed")
    report["snapshot_violations"] = snapshot.get("violations")

    ok_zero = (report["zero_area_visible_after"] is True and report["zero_area_contained"] is True
               and zero not in hidden)
    ok_real = (report["real_visible_after"] is False and report["real_recorded_hidden"] is True
               and actual in hidden)

    # Real console child started without a console of its own: the case the guard used to break.
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"],
                            creationflags=0x08000000)
    time.sleep(1.0)
    try:
        tree = {child.pid}
        try:
            import psutil
            tree |= {p.pid for p in psutil.Process(child.pid).children(recursive=True)}
        except Exception:
            pass
        probe = visible_windows(tree)
        hosts = [hwnd for hwnd, pid in probe["visible"].items() if pid in tree
                 and probe["window_details"].get(hwnd, {}).get("rect", [0, 0, 0, 0])[2] == 0]
        report["child_pids"] = sorted(tree)
        report["child_visible_windows"] = probe["visible"] and len(probe["visible"])
        report["child_zero_area_windows"] = hosts
        if hosts:
            child_guard, child_hidden = decide(probe, sorted(tree))
            report["child_hide_calls"] = child_hidden
            report["child_zero_area_visible_after"] = [bool(user32.IsWindowVisible(h)) for h in hosts]
            ok_zero = ok_zero and not child_hidden and all(
                bool(user32.IsWindowVisible(h)) for h in hosts)
        else:
            report["child_zero_area_visible_after"] = "no zero-area child window on this desktop"
    finally:
        child.kill()
        user32.ShowWindow(zero, 5)
        user32.DestroyWindow(zero)
        user32.DestroyWindow(actual)

    report["zero_area_rule"] = "pass" if ok_zero else "FAIL"
    report["real_window_rule"] = "pass" if ok_real else "FAIL"
    print("PROOF OK" if (ok_zero and ok_real) else "PROOF FAILED")
    print(json.dumps(report, indent=2, default=str))
    return 0 if (ok_zero and ok_real) else 1


if __name__ == "__main__":
    raise SystemExit(main())
