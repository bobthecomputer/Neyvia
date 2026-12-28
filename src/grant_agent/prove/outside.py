"""What a check does outside its copy: connections that leave this PC, and files written elsewhere.

A command's text says nothing about this (``npm test`` can call a paid service), so it is seen while the check runs:
* Python and Node say it themselves, before it happens (``probe/_neyvia_outside.py``, ``probe/outside.cjs``). With
  ``stay`` they refuse it, so a run nobody asked for has no effect outside;
* for everything else Windows names each program the check starts and each connection its processes hold. A program that
  is not known to keep to its folder counts as reaching out. With ``stay`` the run is ended the moment one starts.

Loopback and pipes count as inside, with one exception: the Neyvia that is open on this PC. No run reaches it, asked for
or not. Python and Node refuse the connection, a program whose command line names its port is ended as it starts, and
Neyvia's own programs are given an address where nothing listens instead of none.

Not seen: a file that a Python or Node library's own C code writes elsewhere, a connection of such a library that is
over within about 20 ms, and what another service on this PC does with what it is sent. A program of another kind, or a
Python started with -S, -E or -I, that reads the open Neyvia's port from a file makes one connection before its run is
ended, or is missed when that is over at once; a check that PowerShell from the Microsoft Store runs is judged by its
command only.
Keeping a program off the network for certain needs a firewall rule, which needs an administrator; Windows' app
containers do not, but they also cut off loopback and every folder that was not opened to them first.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import struct
import threading
import zipfile
from dataclasses import dataclass
from ipaddress import IPv6Address, ip_address
from pathlib import Path

from .copies import ProveError

log = logging.getLogger(__name__)
SPEAKS = re.compile(r"(?:python[\d.]*w?|pypy[\d.]*|node)(?:\.exe)?", re.I)  # the probe inside these says what they do
SHELLS = re.compile(r"(?:cmd|bash|sh|dash)(?:\.exe)?", re.I)
# Programs that work on the files they are given and reach nothing else. A remote in git is a program of its own.
KEEPS_IN = re.compile(r"(?:conhost|openconsole|werfault|git|ruff|esbuild|py|findstr|where|cat|grep|head|tail|ls|sort|uniq|wc|echo|env|printf|dirname|basename|"
                      r"cygpath|uname|tr|cut|test|true|false|sleep|date|expr|which|diff|cmp|seq|doskey|chcp\.com)(?:\.exe)?", re.I)
SHELL_WRITES = re.compile(r">(?!\s*(?:/dev/null|nul\b|&\s*\d))|\b(?:copy|xcopy|robocopy|move|del|erase|rd|rmdir|ren|mklink|md|mkdir|reg|setx|start|net|sc|cp|mv|rm|ln|tee|touch|dd)\b", re.I)
SCRIPT = re.compile(r"(?<![^\s\"'])[^\s\"']+\.(?:bat|cmd|ps1|sh|bash)\b", re.I)


NOWHERE = "http://127.0.0.1:9"  # nothing listens there


def live_ports() -> set[int]:
    """Where the Neyvia that is open on this PC listens. Neyvia's own programs go there when they are given no address,
    and what they say there is real: no run in a copy may reach it, whoever asked."""
    from urllib.parse import urlsplit

    from ..browser_ports import LIVE_PORTS
    try:
        mine = urlsplit(os.environ.get("NEYVIA_UI_BACKEND_URL") or "").port
    except ValueError:
        mine = None
    return (LIVE_PORTS - {4173}) | ({mine} if mine else set())  # 4173 is where any project's own preview listens too


def names_live(text: str, ports: set[int]) -> str:
    """The port of the open Neyvia that a command line names, or nothing."""
    return next((port for port in re.findall(r":(\d{2,5})(?!\d)", text) if int(port) in ports), "")


class Leaves(ProveError):
    """The check reaches outside its copy, so it is not run again unless somebody asks."""


class Unwatched(ProveError):
    """Neyvia cannot see what this check does elsewhere, so a run nobody asked for does not start."""


@dataclass(frozen=True)
class Outside:
    hosts: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    unseen: tuple[str, ...] = ()
    live: tuple[str, ...] = ()  # the ports of the open Neyvia it tried, always in vain

    def __bool__(self) -> bool:
        return bool(self.hosts or self.files or self.unseen or self.live)

    def words(self) -> str:
        """What the check does, after "This check"."""
        if self.live:
            return f"tries to reach the Neyvia that is open on this PC (port {_some(self.live)})"
        if self.hosts:
            return "talks to " + _some(self.hosts)
        if self.files:
            return "writes outside its copy (" + _some(self.files) + ")"
        return f"starts {_some(self.unseen)}, and Neyvia can't see what that does elsewhere"


def _some(names: tuple[str, ...]) -> str:
    return ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")


def keeps_in(path: str, words: list[str], area: str = "") -> bool:
    """Whether a program is known to say what it does, or to reach nothing outside."""
    name = os.path.basename(path)
    if SPEAKS.fullmatch(name) or KEEPS_IN.fullmatch(name):
        return True
    if SHELLS.fullmatch(name):
        line = " ".join(words[1:])
        mine = [script for script in SCRIPT.findall(line) if "node_modules" not in script and (not os.path.isabs(script) or bool(area) and script.lower().startswith(area.lower()))]
        return not SHELL_WRITES.search(line) and not mine
    # pytest.exe and its like: a small launcher with a zipped script at its end, which starts the Python beside it.
    return os.path.basename(os.path.dirname(path)).lower() in {"scripts", "bin"} and zipfile.is_zipfile(path)


class Watch:
    """Follows one run through its Windows job. ``native_commands`` calls ``begin`` before the check's first program is
    let go and ``end`` when it is over."""

    def __init__(self, area: Path, *, stay: bool):
        self.area, self.stay = str(area), stay
        self.began = False
        self._programs: dict[int, tuple[str, int]] = {}  # process -> its program, and who started it
        self._links: dict[int, set[str]] = {}
        self._ports, self._live = live_ports(), set()
        self._unseen: list[str] = []
        self._over = threading.Event()
        self._threads: list[threading.Thread] = []

    def begin(self, job) -> None:
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.CreateIoCompletionPort.restype = ctypes.c_void_p
        self._kernel.CreateIoCompletionPort.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong)
        self._kernel.OpenProcess.restype = ctypes.c_void_p
        self._port = ctypes.c_void_p(self._kernel.CreateIoCompletionPort(ctypes.c_void_p(-1), None, 0, 1))
        self._job = ctypes.c_void_p(int(job))
        told = (ctypes.c_void_p * 2)(None, self._port)
        if not self._kernel.SetInformationJobObject(self._job, 7, ctypes.byref(told), ctypes.sizeof(told)):  # JobObjectAssociateCompletionPortInformation
            return
        self.began = True
        # Two, because reading the connections takes a few ms and a short program is over in as many.
        self._threads = [threading.Thread(target=work, name="prove-watch", daemon=True) for work in (self._follow, self._links_follow)]
        for thread in self._threads:
            thread.start()

    def end(self) -> None:
        if self._threads:
            self._over.set()
            self._kernel.PostQueuedCompletionStatus(self._port, 0, 1, None)
            for thread in self._threads:
                thread.join(timeout=10)
            self._kernel.CloseHandle(self._port)
            self._threads = []

    def _follow(self) -> None:
        self._hurry()
        message, key, process = ctypes.c_ulong(), ctypes.c_size_t(), ctypes.c_void_p()
        while self._kernel.GetQueuedCompletionStatus(self._port, ctypes.byref(message), ctypes.byref(key), ctypes.byref(process), 0xFFFFFFFF) and key.value != 1:
            if message.value == 6:  # JOB_OBJECT_MSG_NEW_PROCESS
                self._started(int(process.value or 0))

    def _hurry(self) -> None:
        """Ahead of whatever else keeps the PC busy: a short program is over within a few ms. Both threads, as one that
        waits for the processor while it holds Python's lock would hold up the other."""
        self._kernel.SetThreadPriority(ctypes.c_void_p(self._kernel.GetCurrentThread()), 15)

    def _links_follow(self) -> None:
        self._hurry()
        while not self._over.wait(0.015):
            try:
                self._connections()
            except OSError as error:
                log.info("The check's connections could not be read: %s", error)

    def _started(self, pid: int) -> None:
        import psutil
        handle = ctypes.c_void_p(self._kernel.OpenProcess(0x1000, False, pid))  # before anything else: while it is held, a program that ends keeps its name
        path, words, about = "", [], (ctypes.c_size_t * 6)()
        try:
            path = self._image(handle)
            if handle:  # ProcessBasicInformation; psutil's ppid lists every process of the PC first, 120 ms on a busy one
                ctypes.WinDLL("ntdll").NtQueryInformationProcess(handle, 0, about, ctypes.sizeof(about), None)
            if not KEEPS_IN.fullmatch(os.path.basename(path)):
                words = psutil.Process(pid).cmdline()
        except (psutil.Error, OSError):
            pass
        finally:
            if handle:
                self._kernel.CloseHandle(handle)
        self._programs[pid] = path, about[5]  # who started it
        if port := names_live(" ".join(words), self._ports):  # ended before it gets there
            self._live.add(port)
            self._kernel.TerminateJobObject(self._job, 1)
        if not path or not keeps_in(path, words, self.area):
            self._met(os.path.basename(path) or "a program that was over at once")

    def _image(self, handle) -> str:
        name = ctypes.create_unicode_buffer(1024)
        for form in (0, 1):  # the second names a drive by its device, and still answers once the program is over
            if handle and self._kernel.QueryFullProcessImageNameW(handle, form, name, ctypes.byref(ctypes.c_ulong(1024))):
                return name.value
        return ""

    def _met(self, name: str = "") -> None:
        if name and name not in self._unseen:
            self._unseen.append(name)
        if self.stay:
            self._kernel.TerminateJobObject(self._job, 1)

    def _connections(self) -> None:
        for pid, where, port in connections(set(self._programs), self._ports):
            if port in self._ports:
                if self._ours(pid):
                    self._live.add(str(port))
                    self._kernel.TerminateJobObject(self._job, 1)
            elif where not in self._links.get(pid, ()) and self._ours(pid):
                self._links.setdefault(pid, set()).add(where)
                self._met()

    def _ours(self, pid: int) -> bool:
        """Windows gives a number to another program soon after the first is over."""
        handle, inside = ctypes.c_void_p(self._kernel.OpenProcess(0x1000, False, pid)), ctypes.c_int()
        try:
            return bool(handle and self._kernel.IsProcessInJob(handle, self._job, ctypes.byref(inside)) and inside.value)
        finally:
            if handle:
                self._kernel.CloseHandle(handle)

    def seen(self, folder: Path) -> Outside:
        """What the run did, from what its programs wrote in ``folder`` and from what Windows showed."""
        if not self.began:
            return Outside(unseen=("programs that leave its job",))
        hosts, files, live, spoke = [], [], sorted(self._live), set()
        for part in folder.glob("*.outside"):
            spoke.add(int(part.stem))
            for line in part.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    kind, what = json.loads(line)
                except ValueError:
                    continue
                into = {"host": hosts, "live": live}.get(kind, files)
                if what not in into:
                    into.append(what)
        named = [host for host in hosts if not _address(host)]
        hosts = named or hosts + sorted({where for rows in self._links.values() for where in rows if where not in hosts})
        unseen = list(self._unseen)
        for pid, (path, _parent) in self._programs.items():
            if SPEAKS.fullmatch(os.path.basename(path)) and pid not in spoke and not self._only_starts(pid, path, spoke):
                unseen.append(f"{os.path.basename(path)} without its usual settings")
        return Outside(tuple(hosts), tuple(files), tuple(dict.fromkeys(unseen)), tuple(live))

    def _only_starts(self, pid: int, path: str, spoke: set[int]) -> bool:
        """A venv's python.exe on Windows does nothing but start the real one."""
        return (Path(path).parent.parent / "pyvenv.cfg").is_file() and any(parent == pid and child in spoke for child, (_path, parent) in self._programs.items())


def _address(host: str) -> bool:
    try:
        ip_address(host.rsplit(":", 1)[0].strip("[]") if host.count(":") == 1 or host.startswith("[") else host)
        return True
    except ValueError:
        return False


def connections(pids: set[int], ports=()) -> list[tuple[int, str, int]]:
    """(process, address, port) of every TCP connection of these processes that leaves this PC or goes to one of
    ``ports``. psutil reads all of them first, in five times the time."""
    rows = []
    for family, form in ((2, "<I8x4sII"), (23, "<24x16s4xIII")):
        data = _table(family)
        count = struct.unpack_from("<I", data)[0] if data else 0
        for row in struct.iter_unpack(form, data[4:4 + count * struct.calcsize(form)]):
            if row[-1] not in pids:
                continue
            if family == 2:
                state, remote, port, pid = row
                address = ip_address(remote)
            else:
                remote, port, state, pid = row
                address = IPv6Address(remote)
                address = address.ipv4_mapped or address
            port = int.from_bytes(struct.pack("<I", port)[:2], "big")
            if state != 2 and (port in ports or not address.is_loopback and not address.is_unspecified):  # 2 is a port that only listens
                rows.append((pid, f"{address}:{port}" if address.version == 4 else f"[{address}]:{port}", port))
    return rows


def _table(family: int) -> bytes:
    api, size = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable, ctypes.c_ulong(65536)
    for _ in range(4):
        data = ctypes.create_string_buffer(size.value)
        answer = api(data, ctypes.byref(size), False, family, 4, 0)  # TCP_TABLE_OWNER_PID_CONNECTIONS
        if answer == 0:
            return data.raw
        if answer != 122:  # ERROR_INSUFFICIENT_BUFFER: the table grew
            raise OSError(answer, "GetExtendedTcpTable")
        size = ctypes.c_ulong(size.value + 8192)
    return b""


def contracts() -> dict[str, bool]:
    """Checks that reach outside, against a small server on this PC's own network address: run by itself each is tried
    once and held back; asked for, it runs and the answer names what it reached."""
    import shutil
    import tempfile
    from ..agent_cleanup import remove_tree
    from .bite import bite
    from .contracts import _git, make
    from .session import session
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    server = _Elsewhere()
    shared = root / "shared"
    shared.mkdir()
    rate = {"python": ("rate.py", "def rate():\n    return %d\n"), "node": ("rate.cjs", "module.exports = () => %d\n")}

    def alone(check: str, command: str = "python check.py") -> tuple[str, int]:
        """What a run nobody asked for says, and how many connections reached the server."""
        project = fresh(check, command)
        server.calls = 0
        with session(project, command, seconds=120, unasked=True) as work:
            try:
                return bite(work, small=0)["verdict"], server.calls
            except Leaves as error:
                return str(error) if work.runner.runs == 1 else f"ran {work.runner.runs} times", server.calls

    def asked(check: str) -> tuple[dict, int]:
        server.calls = 0
        with session(fresh(check, "python check.py"), "python check.py", seconds=240) as work:
            return bite(work, small=0), server.calls

    def fresh(check: str, command: str) -> Path:
        fresh.number += 1
        name, text = rate[command.split()[0]]
        return make(root / str(fresh.number), {name: text % 1, command.split()[1]: check}, {name: text % 2})[0]
    fresh.number = 0
    two = "import rate\nassert rate.rate() == 2\n"
    web = two + f"import socket\ntry:\n    socket.create_connection(({server.host!r}, {server.port}), 3).close()\nexcept OSError:\n    pass\n"
    files = two + f"try:\n    open({str(shared / 'out.txt')!r}, 'a').write('x')\nexcept OSError:\n    pass\n"
    inside = two + ("import http.server, subprocess, sys, tempfile, threading, urllib.request\n"
                    "s = http.server.HTTPServer(('127.0.0.1', 0), http.server.SimpleHTTPRequestHandler)\nthreading.Thread(target=s.serve_forever, daemon=True).start()\n"
                    "urllib.request.urlopen('http://localhost:%d/rate.py' % s.server_port).read()\nopen('out.txt', 'w').write('x')\ntempfile.NamedTemporaryFile().write(b'x')\n"
                    "import pathlib, sqlite3\ndb = pathlib.Path(tempfile.mkdtemp()) / 'prix d\u2019été.db'\nsqlite3.connect(db.as_uri(), uri=True).close()\nassert db.exists()\n"
                    "subprocess.run([sys.executable, '-c', 'print(1)'], check=True)\nsubprocess.run('echo 1', shell=True, check=True)\n")
    native = two + (f"import ctypes, socket, struct, time\nw = ctypes.WinDLL('ws2_32')\nk = socket.socket()\na = struct.pack('<H', 2) + struct.pack('>H', {server.port}) + socket.inet_aton({server.host!r}) + bytes(8)\n"
                    "w.connect(k.fileno(), a, 16)\ntime.sleep(2)\n")
    try:
        name, _ = alone(two + "import urllib.request\ntry:\n    urllib.request.urlopen('https://api.example.com/pay')\nexcept OSError:\n    pass\n")
        loop, hits_loop = alone(two + f"import asyncio\nasync def go():\n    try:\n        await asyncio.open_connection({server.host!r}, {server.port})\n    except OSError:\n        pass\nasyncio.run(go())\n")
        held, hits = alone(web)
        answer, real = asked(web)
        wrote, _ = alone(files)
        kept = not (shared / "out.txt").exists()
        told, _ = asked(files)
        curl, hits_curl = alone(two + f"import subprocess\nsubprocess.run(['curl', '-s', 'http://{server.host}:{server.port}/'])\n")
        deep, _ = alone(native)
        fine, _ = alone(inside)
        mocked = fresh(two, "python check.py")
        (mocked / "rate.py").write_text(f"import urllib.request\n\n\ndef rate():\n    return int(urllib.request.urlopen('http://{server.host}:{server.port}/').read())\n")
        _git(mocked, "commit", "-qam", "the call")
        (mocked / "rate.py").write_text("import urllib.request\n\n\ndef rate():\n    return 2\n")
        server.calls = 0
        with session(mocked, "python check.py", seconds=240) as work:
            mock = bite(work, small=0)
        hits_mock = server.calls
        checks = {
            "by itself, a check that talks to another computer runs once, is kept off the network, and is named": bool(
                "talks to api.example.com" in name and server.host in held and server.host in loop and not hits and not hits_loop),
            "asked for, it runs and the answer names the address": bool(real and any(server.host in note for note in answer["notes"])),
            "by itself, a check that writes elsewhere runs once and writes nothing there": bool(str(shared / "out.txt") in wrote and kept),
            "asked for, the answer names the file": (shared / "out.txt").is_file() and any("out.txt" in note for note in told["notes"]),
            "a program Neyvia cannot see into ends the look": "curl.exe" in curl and not hits_curl,
            "a connection made by a library's own code is seen": server.host in deep,
            "a server on this PC, its own folder and its own programs are fine": fine == "noticed",
            "taking out a change never sets off the call it replaced": bool(not hits_mock and mock["verdict"] == "noticed" and any(server.host in note for note in mock["notes"])),
        }
        checks["the Neyvia that is open is never reached, whoever asked"] = _open_neyvia(alone, asked, two)
        if shutil.which("node"):
            checks["the same for Node"] = _node(alone, server, shared)
        return checks
    finally:
        server.close()
        remove_tree(str(root))


def _open_neyvia(alone, asked, two: str) -> bool:
    """A server on loopback stands in for the Neyvia that is open, and counts who reaches it."""
    import shutil
    stand_in, was = _Elsewhere("127.0.0.1"), os.environ.get("NEYVIA_UI_BACKEND_URL")
    os.environ["NEYVIA_UI_BACKEND_URL"] = f"http://127.0.0.1:{stand_in.port}"
    call = (two + f"import os, urllib.request\nassert os.environ['NEYVIA_UI_BACKEND_URL'] == {NOWHERE!r}\n"
            f"try:\n    urllib.request.urlopen('http://localhost:{stand_in.port}/', timeout=3)\nexcept OSError:\n    pass\n")
    try:
        answer, _ = asked(call)
        said = [alone(call)[0]]
        if shutil.which("node"):
            said.append(alone(f"const rate = require('./rate.cjs'); if (rate() !== 2) throw new Error('rate');\n"
                              f"require('http').get('http://localhost:{stand_in.port}/').on('error', () => {{}})\n", "node check.cjs")[0])
        return bool(not stand_in.calls and answer["verdict"] == "noticed" and any(str(stand_in.port) in note for note in answer["notes"])
                    and all("the Neyvia that is open" in text for text in said))
    finally:
        stand_in.close()
        if was is None:
            os.environ.pop("NEYVIA_UI_BACKEND_URL", None)
        else:
            os.environ["NEYVIA_UI_BACKEND_URL"] = was


def _node(alone, server, shared: Path) -> bool:
    two = "const rate = require('./rate.cjs'); if (rate() !== 2) throw new Error('rate');\n"
    run = "node check.cjs"
    name, _ = alone(two + "fetch('https://api.example.com/pay').catch(() => {})\n", run)
    call, hits = alone(two + f"require('http').get('http://{server.host}:{server.port}/').on('error', () => {{}})\n", run)
    target = json.dumps(str(shared / "node.txt"))
    wrote, _ = alone(two + f"try {{ require('fs').writeFileSync({target}, 'x') }} catch {{}}\n", run)
    later, _ = alone(two + f"import('node:fs/promises').then(fs => fs.appendFile({target}, 'x')).catch(() => {{}})\n", run)
    fine, _ = alone(two + "const fs = require('fs'); fs.mkdirSync('out/a', { recursive: true }); fs.writeFileSync('out/a/b.txt', 'x');\n"
                          "const s = require('http').createServer((q, r) => r.end('1')).listen(0, '127.0.0.1', () => fetch('http://localhost:' + s.address().port).catch(() => fetch('http://127.0.0.1:' + s.address().port)).finally(() => s.close()));\n"
                          "require('child_process').execFileSync(process.execPath, ['-e', '1']);\n", run)
    return bool("api.example.com" in name and server.host in call and not hits and "node.txt" in wrote and "node.txt" in later
                and not (shared / "node.txt").exists() and fine == "noticed")


class _Elsewhere:
    """A server on this PC's network address, which a check can only reach as it would reach another computer. It counts
    who connects. Where Windows has no firewall rule for this Python it does not listen, so no question pops up."""

    def __init__(self, host: str = ""):
        import socket
        import psutil
        self.host = host or next(row.address for rows in psutil.net_if_addrs().values() for row in rows
                         if row.family == socket.AF_INET and not row.address.startswith(("127.", "169.254.")))
        self.calls = 0
        self._socket = socket.socket()
        self._socket.bind((self.host, 0))
        self.port = self._socket.getsockname()[1]
        if host or _may_listen():
            self._socket.listen(20)
            threading.Thread(target=self._serve, name="prove-elsewhere", daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                link, _who = self._socket.accept()
            except OSError:
                return
            self.calls += 1
            try:
                link.settimeout(2)
                link.recv(2000)
                link.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 1\r\n\r\n2")
            except OSError:
                pass
            link.close()

    def close(self) -> None:
        self._socket.close()


def _may_listen() -> bool:
    import sys
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules") as rules:
        return any(f"|app={sys.executable.lower()}|" in str(winreg.EnumValue(rules, index)[1]).lower() for index in range(winreg.QueryInfoKey(rules)[1]))
