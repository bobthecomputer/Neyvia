"""Where LAYA's small model is on this computer, and which models Neyvia has measured.

The model is a folder of data (17 MB); the code that reads it is always ``tools/laya/laya_system1`` of this checkout.
Looked for, in this order: ``NEYVIA_LAYA_MODEL``, the ``project`` setting, the workspace, the person's Neyvia folder,
the installed LAYA add-on, and last the copy that ships with Neyvia (``tools/laya/weights``).
"""
from __future__ import annotations

from functools import lru_cache
import importlib
import json
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools" / "laya"
SHIPPED = TOOLS / "weights"  # the copy of the small model that comes with Neyvia
NOT_INSTALLED = ("LAYA's small model is not installed. Neyvia works without it and asks the main model instead. "
                 "To add it, get laya-small-g3-c2.zip from Neyvia's releases page on GitHub, unpack it into the folder "
                 ".neyvia/laya in your home folder. Neyvia notices it within half a minute.")


def system1(name):
    """A module of the bundled LAYA package; it lives outside ``src`` because it also runs as its own process."""
    if str(TOOLS) not in sys.path:
        sys.path.append(str(TOOLS))
    return importlib.import_module("laya_system1." + name)


def is_model(folder) -> bool:
    folder = Path(folder)
    try:
        return (folder / "model.json").is_file() or (folder / "evidence/r5/candidates.json").is_file()
    except OSError:  # a folder this person may not open
        return False


_FOUND = ""  # what the service of this process uses, for callers that know no workspace (instant learning)


def places(root=None, project=""):
    """Every folder that may hold the model, best first."""
    home = Path.home() / ".neyvia/laya"
    # The pack, unpacked there as it is. Windows' "Extract All" puts it into one more folder of the same name; some
    # programs put its files right there.
    packs = [*home.glob("laya-small-*"), *home.glob("laya-small-*/laya-small-*")]
    found = [os.environ.get("NEYVIA_LAYA_MODEL", ""), project or ("" if root else _FOUND),
             Path(root) / ".neyvia/laya/model" if root else "", *sorted(packs, key=lambda pack: pack.name, reverse=True), home]
    try:
        from .addon_runtime import active
        installed = active("laya-weights")
        if installed:
            found.append(Path(installed["target"]) / "cpu")
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        pass
    found += sorted(SHIPPED.glob("laya-small-*"), key=lambda pack: pack.name, reverse=True)
    return list(dict.fromkeys(_full(place, root) for place in found if str(place)))


def _full(place, root=None) -> Path:
    """A folder as written in the settings; a relative one belongs to the workspace, wherever the service itself runs."""
    return Path(root or ".").absolute() / os.path.expandvars(os.path.expanduser(str(place)))


@lru_cache(maxsize=16)
def _verified(folder, stamp, checksums):
    system1("files").verify(folder, json.loads(checksums))


def why_not(folder, name="") -> str:
    """Why LAYA cannot use the model in this folder, or "". Its 17 MB are read again only when a file changed."""
    files = system1("files")
    try:
        found, _, _, checksums, _ = files.describe(folder, name or None)
        stamp = tuple((stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) for stat in
                      ((found / file).stat() for file in files.NEEDED if (found / file).is_file()))
        _verified(found, stamp, json.dumps(checksums, sort_keys=True))
        return ""
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return str(exc) if type(exc) in (FileNotFoundError, ValueError) else "Its description cannot be read"


def not_followed(root, project, used, name="") -> list:
    """The folders LAYA passed over, so that nobody wonders why another model answers: one somebody chose that holds no
    model, and every model that cannot be used."""
    passed = []
    for place in places(root, project):
        if place == used:
            break
        if is_model(place):
            passed.append(f"LAYA cannot use the model in {place}: {why_not(place, name)}. It uses {used} instead.")
    chosen = {"NEYVIA_LAYA_MODEL": os.environ.get("NEYVIA_LAYA_MODEL", ""), "the LAYA setting \"project\"": project}
    return passed + [f"There is no LAYA model in {_full(place, root)}, the folder named by {name}." + (f" LAYA uses {used} instead." if used else "")
                     for name, place in chosen.items() if place and not is_model(_full(place, root))]


def small_model(root=None, project="", name=""):
    """The first folder with a complete model Neyvia can read; else the first with a model at all, so that the message can
    say what is wrong with it; or None."""
    global _FOUND
    found = [place for place in places(root, project) if is_model(place)]
    folder = next((place for place in found if not why_not(place, name)), found[0] if found else None)
    if folder and root:
        _FOUND = str(folder)
    return folder


def model_files(folder, name=None):
    """The folder with ``embedding.npy`` and ``tokenizer.json`` of a model, whichever layout it uses, and its checksums."""
    files, _, _, checksums, _ = system1("files").describe(folder, name or None)
    return files, checksums


@lru_cache(maxsize=1)
def measured():
    return json.loads((TOOLS / "models.json").read_text(encoding="utf-8"))["models"]


def is_measured(identity) -> bool:
    """True for a small model with exactly the weights and settings whose results are published."""
    known = measured().get(identity.get("name")) if isinstance(identity, dict) else None
    return bool(known) and identity.get("model") == "laya/small" and identity.get("weights_frozen") is True \
        and identity.get("artifact_sha256") == known["artifact_sha256"] and identity.get("settings") == known["settings"]
