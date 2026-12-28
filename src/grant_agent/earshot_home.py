"""Where the installed Earshot lives, from a source checkout and from a sealed release.

Earshot is installed once per PC under ``<workspace>/.agent_control/earshot`` (tools/earshot/setup.ps1): Earshot 1.0
in ``venv-1.0`` (checkout ``upstream-1.0``), the older 0.2 in ``venv`` (checkout ``upstream``), the model files in
``cache``. A sealed release runs from ``<workspace>/.agent_control/releases/<stamp>/backend``, so the code folder
itself never holds the install: on 21 Nov the native media review looked under the release folder and reported
Earshot missing while it was installed. This module looks in, in order:

1. ``NEYVIA_EARSHOT_HOME`` (a folder holding ``venv-1.0`` or ``venv``);
2. the workspace root the service was started with (``--root``), when the caller passes it;
3. the source checkout this code runs from;
4. the ``.agent_control`` folder a release sits in.

The first folder with a working interpreter wins; inside it ``venv-1.0`` is preferred and the old ``venv`` is the
fallback, said in plain words. Nothing here downloads, installs or starts anything.
"""
from __future__ import annotations

import os
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]
VENVS = (("1.0", "venv-1.0", "upstream-1.0", "tools/earshot/cuda-1.0.patch"),
         ("0.2", "venv", "upstream", "tools/earshot/cuda.patch"))
MODELS = {"EARSHOT_CLAP": "laion--larger_clap_general", "EARSHOT_AST": "MIT--ast-finetuned-audioset-10-10-0.4593"}


def _python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def homes(root=None) -> list[Path]:
    """Folders that may hold an Earshot install, most specific first, without duplicates."""
    rows = []
    if os.environ.get("NEYVIA_EARSHOT_HOME"):
        rows.append(Path(os.environ["NEYVIA_EARSHOT_HOME"]))
    if root:
        rows.append(Path(root) / ".agent_control/earshot")
    rows.append(CODE_ROOT / ".agent_control/earshot")
    for parent in CODE_ROOT.parents:
        if parent.name == ".agent_control":
            rows.append(parent / "earshot")
            break
    seen, out = set(), []
    for row in rows:
        key = os.path.normcase(str(row.resolve()))
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


def how_to_add() -> str:
    """What can be done about it on this computer: the installer is a Windows script, and only the source code carries it."""
    if os.name == "nt" and (CODE_ROOT / "tools/earshot/setup.ps1").is_file():
        return ("Run tools/earshot/setup.ps1 -Version 1.0 -BasePython <the python.exe of an environment with CUDA PyTorch> to add "
                "it; it needs an NVIDIA card.")
    return "Its setup is Windows only, and comes with the source code of Neyvia."


def find(root=None, *, prefer=None) -> dict | None:
    """The Earshot install to use: {home, python, version, venv, source, patch, fallback, note}, or None.

    ``prefer="0.2"`` picks the old install first (a caller that needs the 0.2 behaviour); by default 1.0 wins.
    """
    order = VENVS if prefer != "0.2" else tuple(reversed(VENVS))
    for home in homes(root):
        for index, (version, venv, source, patch) in enumerate(order):
            python = _python(home / venv)
            if python.is_file():
                fallback = order[0][0] == "1.0" and version != "1.0"
                note = ("Earshot 1.0 is not installed here; using the older 0.2 install. "
                        + how_to_add() if fallback else None)
                return {"home": str(home), "python": str(python), "version": version, "venv": str(home / venv),
                        "source": str(home / source), "patch": str(CODE_ROOT / patch), "fallback": fallback, "note": note}
    return None


def missing_text(root=None) -> str:
    looked = "; ".join(str(h) for h in homes(root))
    return ("Earshot does not come with Neyvia and was not found (looked in " + looked + "). " + how_to_add() + " If you have Earshot "
            f"yourself, set NEYVIA_EARSHOT_HOME to the folder that holds {_python(Path('venv-1.0')).as_posix()}. ears.check and ears.master work without it.")


def environment(install: dict, base=None, *, threads=None) -> dict:
    """The environment for an Earshot process: offline, its own cache, the models already on disk.

    An inherited PYTHONPATH/PYTHONHOME (a proof worker, another venv) breaks Earshot's numpy, so PYTHON* is dropped.
    Earshot 1.0 reads local model folders through EARSHOT_CLAP / EARSHOT_AST; the 0.2 install finds the same folders
    through its CUDA patch, so the variables are set only for 1.0.
    """
    env = {k: v for k, v in (os.environ if base is None else base).items() if not k.startswith("PYTHON")}
    cache = Path(install["home"]) / "cache"
    env.update({"EARSHOT_OFFLINE": "1", "EARSHOT_HOME": str(cache), "PYTHONUTF8": "1"})
    if threads:
        env["EARSHOT_THREADS"] = str(threads)
    if install["version"] == "1.0":
        for name, folder in MODELS.items():
            local = cache / "models" / folder
            if (local / "config.json").is_file() and not env.get(name):
                env[name] = str(local)
    return env
