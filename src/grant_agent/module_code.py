"""How a mod's own Python is loaded: its main file and the files beside it.

A mod's folder is never put on Python's search path, so it cannot stand in for a file of Neyvia, of Python or of another
mod. Each mod and version is a package of its own instead, and ``import words`` inside a mod's file finds that mod's
``words.py``. An installed mod's file runs only when its bytes are the ones its install recorded.
"""
from __future__ import annotations

import ast
import builtins
import hashlib
import importlib
import importlib.util
import sys
from importlib.machinery import ModuleSpec, SourceFileLoader
from pathlib import Path


class ModCode:
    """One mod's folder of Python. ``hashes``: the installed files' digests by path under ``base``; None for a mod that
    came with this build."""

    def __init__(self, base, folder, hashes=None):
        self.base, self.folder, self.hashes = Path(base), Path(folder), hashes
        self.entries = {}  # main files by the name they got: always the file itself, also beside a folder of that name

    def relative(self, path):
        return path.relative_to(self.base).as_posix()

    def find(self, name):
        """(file or None, folder or None) of the mod's own module ``a.b``; None when the mod has no such module."""
        place = self.folder.joinpath(*name.split("."))
        for path, folder in ((place / "__init__.py", place), (place.with_name(place.name + ".py"), None)):
            if self.relative(path) in self.hashes if self.hashes is not None else path.is_file():
                return path, folder
        inside = self.relative(place) + "/"
        if (any(row.startswith(inside) and row.endswith(".py") for row in self.hashes) if self.hashes is not None
                else place.is_dir() and any(place.rglob("*.py"))):
            return None, place
        return None

    def owns(self, name):
        """Whether ``import name`` in this mod means its own file. A plain folder of files does not hide an installed package."""
        found = self.find(name) if name.isidentifier() else None
        return bool(found) and (found[0] is not None or not _elsewhere(name))


def _elsewhere(name):
    try:
        spec = importlib.util.find_spec(name)  # without an origin it is only a folder of that name somewhere, no module
        return name in sys.builtin_module_names or spec is not None and spec.origin is not None
    except (ImportError, ValueError):
        return False


_CODE: dict[str, ModCode] = {}  # package name -> the mod it belongs to


class _Loader(SourceFileLoader):
    def __init__(self, name, path, code, package):
        super().__init__(name, path)
        self.code, self.package = code, package

    def path_stats(self, path):
        raise OSError("A mod's compiled copies are neither read nor written: only its source is checked")

    def get_data(self, path):
        data = super().get_data(path)
        if self.code.hashes is not None and hashlib.sha256(data).hexdigest() != self.code.hashes.get(self.code.relative(Path(path))):
            raise ValueError("Module installed source failed integrity: " + self.code.relative(Path(path)))
        return data

    def exec_module(self, module):
        # The import statements of this file, and of its functions later on, ask the mod's own folder first.
        module.__dict__["__builtins__"] = {**vars(builtins), "__import__": _importer(self.package, self.code)}
        super().exec_module(module)


def _importer(package, code):
    def own_import(name, globals=None, locals=None, fromlist=(), level=0):
        head = name.partition(".")[0]
        # A file that imports its own name means the one outside: random.py that says "import random".
        if level == 0 and (globals or {}).get("__name__") != package + "." + head and code.owns(head):
            if fromlist:
                return builtins.__import__(package + "." + name, globals, locals, fromlist, 0)
            importlib.import_module(package + "." + name)
            return sys.modules[package + "." + head]
        return builtins.__import__(name, globals, locals, fromlist, level)
    return own_import


class _Finder:
    @staticmethod
    def find_spec(fullname, path=None, target=None):
        package, _, name = fullname.partition(".")
        code = _CODE.get(package)
        if code is None:
            return None
        if not name:
            spec = ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = [str(code.folder)]
            return spec
        found = (code.entries[name], None) if name in code.entries else code.find(name)
        if found is None:  # said here, so that nobody else looks in the mod's folder and skips the check of its bytes
            raise ModuleNotFoundError(f"No module named {name!r} in this mod's folder", name=fullname)
        file, folder = found
        if file is None:
            spec = ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = [str(folder)]
            return spec
        return importlib.util.spec_from_file_location(fullname, file, loader=_Loader(fullname, str(file), code, package),
                                                      submodule_search_locations=[str(folder)] if folder else None)


def load(base, source, version, hashes=None):
    """The module of a mod's main file ``source`` (a checked path under ``base``), loaded once per version."""
    path = Path(base) / source
    package = "neyvia_mod_" + hashlib.sha256("\0".join((str(path.parent), str(version))).encode()).hexdigest()[:20]
    code = _CODE.setdefault(package, ModCode(base, path.parent, hashes))
    if _Finder not in sys.meta_path:
        sys.meta_path.insert(0, _Finder)
    name = path.stem
    if not name.isidentifier():
        name = "main_" + hashlib.sha256(name.encode()).hexdigest()[:12]  # "my-mod.py" cannot be imported by its own name
    code.entries[name] = path
    return importlib.import_module(package + "." + name)


def look(base, source, hashes):
    """What stops this main file from starting, found by reading it and the mod's files it uses; nothing runs. Empty when
    nothing was found. For a mod the person has not switched on yet."""
    code = ModCode(base, (Path(base) / source).parent, hashes)
    main = Path(base) / source
    waiting, seen, missing, adds_folders = [main], set(), "", False
    while waiting:
        path = waiting.pop()
        if path in seen:
            continue
        seen.add(path)
        shown = code.relative(path)
        try:
            text = path.read_bytes()
            tree = ast.parse(text, shown)
        except (SyntaxError, ValueError) as error:
            return f"{shown} is not valid Python" + (f" (line {error.lineno}: {error.msg})" if getattr(error, "lineno", None) else "")
        adds_folders = adds_folders or b"sys.path" in text or b"addsitedir" in text
        for node in tree.body:  # an import in a function or a try may be one the mod can do without
            names = [row.name for row in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and node.module and node.level == 0 else []
            for name in names:
                head = name.partition(".")[0]
                # As in _importer: only a file at the top of the folder means the one outside by its own name.
                if path != main.with_name(head + ".py") and code.owns(head):
                    found = code.find(name)
                    if found is None:
                        return f"{shown} needs {name}, which is not in the mod's folder"
                    if found[0] is not None:
                        waiting.append(found[0])
                elif not missing and not _elsewhere(head):
                    missing = f"{shown} needs {head}, which is neither in the mod's folder nor part of Neyvia"
    return "" if adds_folders else missing  # a mod that adds a folder of its own to the search path may find it there
