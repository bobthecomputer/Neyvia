"""Private, explicitly mounted first-encounter library. It has no action authority."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from ...manuals import cl_to_manual
from ..gate import first_use
from ..surface import digest
from . import filters, shortcuts
from .admission import qualify
from .session import prepare

SLUG = re.compile(r"[a-z][a-z0-9_-]{1,39}")
PURPOSE = re.compile(r"\b(restore|replay|recreate|recover|reconstruct)\b", re.I)
FORMAT = re.compile(
    r"\b(convert|format|export|render|transform|style|reformat)\b", re.I
)
KEYBOARD = re.compile(r"\b(keyboard|shortcuts?|hotkeys?)\b", re.I)
WHEEL = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9._-]{1,198}\.whl")
MAX_BYTES = 2_000_000


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Invalid local asset")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Invalid local asset size")
    return data


def _matches(word, text):
    return re.search(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", text) is not None


def _qt_package(assets, name):
    """Hash the offline runtime in manifest order without importing a single wheel."""
    manifest = json.loads(_read(assets / (name + ".qt")))
    folder = assets / name
    if (
        not isinstance(manifest, list)
        or not 1 <= len(manifest) <= 32
        or folder.is_symlink()
    ):
        raise ValueError("Invalid desktop package")
    hashes = []
    budget = 100_000_000
    for file in manifest:
        if not WHEEL.fullmatch(file):
            raise ValueError("Invalid wheel name")
        path = folder / file
        if (
            path.is_symlink()
            or not path.is_file()
            or not 0 < path.stat().st_size <= budget
        ):
            raise ValueError("Invalid desktop asset")
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                budget -= len(chunk)
                if budget < 0:
                    raise ValueError("Desktop package too large")
                checksum.update(chunk)
        hashes.append(checksum.hexdigest())
    primary = manifest[0].split("-")
    if (
        len(primary) < 5
        or primary[0].lower() != name
        or len(set(manifest)) != len(manifest)
    ):
        raise ValueError("Invalid primary wheel or repeated file")
    return filters.checksum(json.dumps(hashes, separators=(",", ":"))), primary[1]


def _check_filter(bundle, reader):
    capture = bundle["capture"]
    controls = list(dict.fromkeys(x["argv"][0] for x in capture["controls"]))
    first = first_use(SimpleNamespace(name=capture["name"], keys=controls))
    for row in bundle["trials"]:
        if row["arm"] == "first" and row["reference"] != filters.checksum(first):
            raise ValueError("First-use reference changed")
        if any(filters.checksum(reply["out"]) != reply["hash"] for reply in row["got"]):
            raise ValueError("Observed output changed")
    return filters.qualify(capture, bundle["combinations"], reader, bundle["trials"])


@dataclass(frozen=True)
class OfflineProfile:
    """Host configuration, never supplied by a chat or discovered on a user's desktop.

    Only point this at a private, trusted profile of disposable apps and receipts.
    Checksums protect against a stale app or torn evidence, not a local forger.
    A filter's wheel is the pinned package, staged under its console command name.
    This class never imports, installs or runs it.
    """

    library: Path
    assets: Path
    reader: str

    def _identity(self, name, suffix):
        if not SLUG.fullmatch(name):
            raise ValueError("Invalid offline app id")

        def fingerprint(file):
            return hashlib.sha256(_read(self.assets / file)).hexdigest()

        if suffix == ".qt":
            return _qt_package(self.assets, name)
        if suffix == ".whl":
            return fingerprint(name + ".whl")
        return {
            file: fingerprint(file)
            for file in (name + suffix for suffix in (".html", ".js", ".wasm", ".doc"))
        }

    def _receipt(self, name, identity):
        return self.library / digest([name, self.reader, identity])

    def _verify(self, bundle, name, identity):
        capture = bundle["capture"]
        if capture["name"] != name:
            raise ValueError("Offline app changed during practice")
        if isinstance(identity, tuple):
            checksum, version = identity
            if capture["identity"] != checksum or bundle["version"] != version:
                raise ValueError("Desktop package changed during practice")
            return shortcuts.qualify(capture, self.reader, bundle["trials"])
        if capture["identity"] != identity:
            raise ValueError("Offline app changed during practice")
        if isinstance(identity, str):
            return _check_filter(bundle, self.reader)
        references = prepare(capture, _read(self.assets / (name + ".doc")).decode())
        for row in bundle["trials"]:
            if row["refHash"] != filters.checksum(references[row["arm"]]):
                raise ValueError("Practice used different guidance")
        return qualify(capture, self.reader, bundle["trials"])

    def publish(self, capture, trials, *, combinations=None, desktop=False):
        """Install a verified practice result in this test profile only, never overwrite."""
        name = capture["name"]
        if desktop and combinations is not None:
            raise ValueError("Conflicting offline app types")
        suffix = ".qt" if desktop else ".whl" if combinations is not None else ".wasm"
        identity = self._identity(name, suffix)
        bundle = {"capture": capture, "trials": trials}
        if desktop:
            bundle["version"] = identity[1]
        if combinations is not None:
            bundle["combinations"] = combinations
        decision = self._verify(bundle, name, identity)
        if not decision["new"]:
            return False
        bundle["decision"] = decision
        data = json.dumps(bundle, ensure_ascii=False).encode()
        if len(data) > MAX_BYTES:
            raise ValueError("Offline receipt too large")
        self.library.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self._receipt(name, identity)
        # Expose only complete, immutable receipts, even with concurrent arrivals.
        with tempfile.NamedTemporaryFile(dir=self.library) as staged:
            staged.write(data)
            staged.flush()
            try:
                os.link(staged.name, path)
            except FileExistsError:
                if _read(path) != data:
                    raise ValueError(
                        "A different receipt already exists for this version"
                    )
        return True

    def guidance(self, task):
        """No user-workspace scan. Require an unambiguous app and a matching purpose."""
        if not isinstance(task, str) or not task or len(task) > 65536:
            return ""
        restore = PURPOSE.search(task) and re.search(r"\bmoves?\b", task, re.I)
        formatting = FORMAT.search(task)
        editing = KEYBOARD.search(task)
        if not (restore or formatting or editing) or not self.library.is_dir():
            return ""
        try:
            words = set(
                re.findall(r"(?<![\w-])[a-z][a-z0-9_-]{1,39}(?![\w-])", task.lower())
            )
            matches = [
                p
                for p in self.assets.iterdir()
                if p.suffix in {".wasm", ".whl", ".qt"} and p.stem in words
            ]
            if len(matches) != 1:
                return ""
            name = matches[0].stem
            suffix = matches[0].suffix
            if not {".whl": formatting, ".wasm": restore, ".qt": editing}[suffix]:
                return ""
            identity = self._identity(name, suffix)
            if suffix == ".qt" and not re.search(
                rf"\b{re.escape(name)}\s+{re.escape(identity[1])}(?![\w.-])", task, re.I
            ):
                return ""
            bundle = json.loads(_read(self._receipt(name, identity)))
            if suffix == ".wasm" and not _matches(bundle["capture"]["params"], task):
                return ""
            verified = self._verify(bundle, name, identity)
            if not verified["new"] or verified != bundle["decision"]:
                return ""
            overview = cl_to_manual(verified["source"])["chapters"]["overview"]
            label = {
                ".whl": "untrusted filter-",
                ".qt": "untrusted shortcuts-",
                ".wasm": "offline-",
            }[suffix]
            return "".join(
                "M " + label + name + " " + json.dumps(line, ensure_ascii=False) + "\n"
                for line in overview["guidance"]
            )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
            IndexError,
        ):
            return ""
