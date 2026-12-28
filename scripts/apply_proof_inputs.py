"""Run an Apply proof and record its Python and data inputs after a successful exit."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import sys


def main():
    output, backend, program, *args = sys.argv[1:]
    root = Path(backend)
    reads = set()
    collecting = True

    def observe(event, values):
        if collecting and event == "open" and isinstance(values[0], str):
            reads.add(values[0])

    sys.addaudithook(observe)
    sys.argv = [program, *args]
    try:
        if program == "-c":
            sys.argv = ["-c", *args[1:]]
            sys.path[0] = ""
            exec(args[0], {"__name__": "__main__"})
        else:
            sys.path[0] = str(Path(program).parent)
            runpy.run_path(program, run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (0, None):
            raise
    collecting = False
    reads.update(path for module in tuple(sys.modules.values()) if (path := getattr(module, "__file__", None)))
    reads.add(sys.executable)
    internal, external = set(), {}
    for value in reads:
        path = Path(value).absolute()
        if path.suffix == ".pyc":
            if not path.is_relative_to(root) and path.is_file():
                external[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            try:
                source = Path(importlib.util.source_from_cache(str(path)))
                if source.is_file():
                    source_path = source
                else:
                    source_path = path
            except ValueError:
                source_path = path
        else:
            source_path = path
        if source_path.is_relative_to(root):
            internal.add(source_path.relative_to(root).as_posix())
        elif Path.cwd() != root and source_path.is_relative_to(Path.cwd()):
            continue  # The registry creates its own empty disposable workspace.
        elif source_path.is_file():
            external[str(source_path)] = hashlib.sha256(source_path.read_bytes()).hexdigest()
    Path(output).write_text(json.dumps({"read": sorted(internal), "external": external}), encoding="utf-8")


if __name__ == "__main__":
    main()
