"""Read real PDF metadata/text with an installed pypdf interpreter, without installs."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from .subprocess_utils import hidden_windows_subprocess_kwargs

READ_SECONDS = 60


@lru_cache(maxsize=1)
def reader_python() -> str:
    candidates = [os.environ.get("NEYVIA_PDF_PYTHON"), sys.executable, shutil.which("python")]
    for candidate in dict.fromkeys(filter(None, candidates)):
        if Path(candidate).resolve() == Path(sys.executable).resolve():
            if importlib.util.find_spec("pypdf"):
                return candidate
            continue
        try:
            result = subprocess.run([candidate, "-c", "import sys; sys.path[:] = [entry for entry in sys.path if entry]; import pypdf"], capture_output=True,
                                    timeout=5, **hidden_windows_subprocess_kwargs())
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return candidate
    raise RuntimeError("PDF text requires an installed pypdf interpreter; set NEYVIA_PDF_PYTHON. No installation was attempted.")


def read_pdf(path: Path, action="metadata", **arguments) -> dict:
    """Read a PDF in a process of its own, ended after READ_SECONDS: inside the service one hostile file kept the whole
    app busy for minutes and took gigabytes of memory, and nothing could stop it."""
    if action == "metadata" and not arguments:
        info = Path(path).stat()
        return dict(_metadata(str(path), info.st_mtime_ns, info.st_size))
    return _read(path, action, **arguments)


@lru_cache(maxsize=32)
def _metadata(path: str, modified: int, size: int) -> dict:
    """Every step in an open PDF asks how many pages it has: read once for each version of the file."""
    return _read(path, "metadata")


def _read(path, action, **arguments) -> dict:
    request = {"path": str(path), "action": action, **arguments}
    worker = Path(__file__).with_name("pdf_document_worker.py")
    try:
        result = subprocess.run([reader_python(), str(worker)], input=json.dumps(request), timeout=READ_SECONDS,
                                text=True, encoding="utf-8", capture_output=True, **hidden_windows_subprocess_kwargs())
    except subprocess.TimeoutExpired:
        raise ValueError(f"Reading this PDF took longer than {READ_SECONDS} seconds, so it was stopped. "
                         "Its pages may hold far more than they show; open it in a PDF viewer to see what it is.") from None
    if result.returncode:
        raise ValueError(result.stderr.strip()[-500:] or "PDF reader failed")
    return json.loads(result.stdout)


def read_pdf_bytes(data: bytes, action="metadata", **arguments) -> dict:
    """The same for a PDF that was just received."""
    with tempfile.TemporaryDirectory(prefix="neyvia-pdf-", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "received.pdf"
        path.write_bytes(data)
        return read_pdf(path, action, **arguments)
