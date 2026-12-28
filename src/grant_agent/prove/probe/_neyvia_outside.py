"""Says when this program reaches outside its copy (neyvia.prove): a connection that leaves this PC, or a write elsewhere.

Python's audit events name both before they happen. Each is written down once in ``<process>.outside``; that file being
there also says this program is watched. With ``stay`` it is refused, in the way a missing network or a folder without
rights would refuse it. Standard library only; trouble in here never reaches the program.
"""
import json
import os
import sys

_WRITE = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_DEVICES = {"nul", "con", "conin$", "conout$", "/dev/null", "/dev/tty", "/dev/stdout", "/dev/stderr"}


def _text(value):
    return value.decode("utf-8", "replace") if isinstance(value, (bytes, bytearray)) else str(value)


def _own_names():
    try:
        import _socket
        return _socket.gethostname().lower()
    except Exception:
        return ""


def _stays(host, own=""):
    name = _text(host or "").strip("[]").lower().split("%")[0].rstrip(".")
    return (name in ("", "localhost", "0.0.0.0", "::", "::1") or name.startswith(("127.", "::ffff:127.")) or name.endswith(".localhost")
            or bool(own) and (name == own or name.startswith(own + ".")))


def _uri_path(uri):
    """The file a ``file:`` address names: file:///C:/a%20b.db is C:/a b.db."""
    rest = uri[5:].split("#")[0].split("?")[0]
    if rest.startswith("//"):
        host, _, tail = rest[2:].partition("/")
        rest = "/" + tail if host.lower() in ("", "localhost") else "//" + host + "/" + tail
    first, *more = rest.split("%")
    rest = (first.encode() + b"".join(bytes.fromhex(part[:2]) + part[2:].encode() for part in more)).decode("utf-8", "replace")
    return rest[1:] if os.name == "nt" and rest[:1] == "/" and rest[2:3] == ":" else rest


def begin(config):
    norm, sep = os.path.normcase, os.sep
    area = norm(os.path.abspath(config["area"])) + sep
    real_area = norm(os.path.realpath(config["area"])) + sep
    out = os.path.join(config["out"], "%d.outside" % os.getpid())
    stay, live, said, folders = bool(config.get("stay")), set(config.get("live") or ()), set(), {}

    def put(text):
        handle = os.open(out, os.O_APPEND | os.O_CREAT | os.O_WRONLY)
        try:
            os.write(handle, text.encode("utf-8"))
        finally:
            os.close(handle)

    def tell(kind, what):
        if (kind, what) not in said and len(said) < 40:
            said.add((kind, what))
            put(json.dumps([kind, what]) + "\n")
        return stay

    def inside(path):
        if isinstance(path, int):
            return True
        text = os.fsdecode(path)
        if text.startswith("\\\\?\\"):
            text = text[4:]
        if text.lower() in _DEVICES or text.startswith(("\\\\.\\", "//./")):
            return True
        full = os.path.abspath(text)
        folder = os.path.dirname(full)
        if norm(sep + "__pycache__" + sep) in norm(full) + sep:
            return True  # Python keeps its compiled files next to the source; the same bytes every time
        if folder not in folders:
            folders[folder] = (norm(folder) + sep).startswith(area) and (norm(os.path.realpath(folder)) + sep).startswith(real_area) or norm(full) + sep == area
        return folders[folder]

    def wrote(path):
        if not inside(path):
            name = os.path.abspath(os.fsdecode(path))
            if tell("file", name):
                return PermissionError(13, "Neyvia keeps this run inside its copy", name)

    def opened(args):
        path, mode, flags = args
        if isinstance(mode, str) and any(letter in mode for letter in "wax+") or isinstance(flags, int) and flags & _WRITE:
            return wrote(path)

    def there(path):  # makedirs and a tidy-up ask for what is already so
        return wrote(path) if os.path.lexists(path) else None

    def database(args):
        name = _text(os.fspath(args[0]) if hasattr(args[0], "__fspath__") else args[0])
        if not name or ":memory:" in name or name.startswith("file:") and ("mode=ro" in name or "mode=memory" in name):
            return None
        return wrote(_uri_path(name) if name.startswith("file:") else name)

    def refused():
        return ConnectionRefusedError(10061 if os.name == "nt" else 111, "Neyvia keeps this run on this PC")

    def met(address):
        if isinstance(address, tuple) and len(address) > 1 and address[1] in live:  # the open Neyvia: never, also when asked
            tell("live", str(address[1]))
            return refused()
        if isinstance(address, tuple) and address and not _stays(address[0]):
            if tell("host", "%s:%s" % (_text(address[0]), address[1]) if len(address) > 1 else _text(address[0])):
                return refused()

    def asked(args):
        host = args[0][0] if isinstance(args[0], tuple) else args[0]
        if _stays(host, _own_names()) or ":" in _text(host) or _text(host).replace(".", "").isdigit():
            return None  # an address needs no asking; the connection to it is asked about above
        if tell("host", _text(host)):
            return sys.modules["_socket"].gaierror(11001 if os.name == "nt" else -2, "Neyvia keeps this run on this PC")

    def started(args):
        if tell("file", "opens " + _text(args[0])):
            return PermissionError(13, "Neyvia keeps this run inside its copy")

    def registry(_args):
        if tell("file", "the Windows registry"):
            return PermissionError(13, "Neyvia keeps this run inside its copy")

    looks = {
        "open": opened, "sqlite3.connect": database, "os.startfile": started, "webbrowser.open": started,
        "os.mkdir": lambda args: None if os.path.isdir(args[0]) else wrote(args[0]),
        "os.rename": lambda args: wrote(args[0]) or wrote(args[1]),
        "socket.connect": lambda args: met(args[1]), "socket.sendto": lambda args: met(args[1]), "socket.sendmsg": lambda args: met(args[1]),
        "socket.getaddrinfo": asked, "socket.gethostbyname": asked, "socket.gethostbyaddr": asked, "socket.getnameinfo": asked,
    }
    looks.update(dict.fromkeys(("os.remove", "os.rmdir"), lambda args: there(args[0])))
    looks.update(dict.fromkeys(("os.truncate", "os.chmod", "os.utime", "os.chown"), lambda args: wrote(args[0])))
    looks.update(dict.fromkeys(("os.link", "os.symlink", "_winapi.CreateJunction", "_winapi.CopyFile2"), lambda args: wrote(args[1])))
    looks.update(dict.fromkeys(("winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue", "winreg.SetValue"), registry))

    def hook(event, args):
        look = looks.get(event)
        if look is None:
            return
        try:
            refusal = look(args)
        except Exception:
            return
        if refusal is not None:
            raise refusal
    put("")
    sys.addaudithook(hook)
    _asyncio(met)


def _asyncio(met):
    """asyncio on Windows connects through a call without an audit event, so its connect is asked here."""
    if os.name != "nt":
        return

    def guard(module):
        real = module.IocpProactor.connect

        def connect(self, conn, address):
            refusal = met(address)
            if refusal is not None:
                raise refusal
            return real(self, conn, address)
        module.IocpProactor.connect = connect
    name = "asyncio.windows_events"
    if name in sys.modules:
        guard(sys.modules[name])
        return

    class After:
        def find_spec(self, wanted, path=None, target=None):
            if wanted != name:
                return None
            from importlib.machinery import PathFinder
            sys.meta_path.remove(self)
            spec = PathFinder.find_spec(wanted, path)
            if spec is not None and spec.loader is not None:
                load = spec.loader.exec_module

                def run(module):
                    load(module)
                    guard(module)
                spec.loader.exec_module = run
            return spec
    sys.meta_path.insert(0, After())
