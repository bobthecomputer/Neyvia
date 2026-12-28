"""Vendor the neyvia-cl package into src/neyvia_cl from a pinned commit of its own repository.

Neyvia's desktop runtime and installed base pack load the backend from src/
via PYTHONPATH and never pip-install it, so neyvia-cl must sit importable
under src/ (like src/neyvia_sdk) until it is published as a wheel.

    python scripts/sync_neyvia_cl.py --repo <path to the neyvia-cl repository> --rev <commit>
    python scripts/sync_neyvia_cl.py --check      # vendored files match the pin (offline)

--check also compares with the repository at the pinned commit when --repo is
given or NEYVIA_CL_REPO points at it. Hashes are taken with LF line endings so
Windows checkouts with core.autocrlf compare equal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "src" / "neyvia_cl"
PIN = VENDOR / "VENDORED.json"
PACKAGE_PREFIX = "src/neyvia_cl/"


def digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def upstream_files(repo: Path, rev: str) -> dict[str, bytes]:
    names = git(repo, "ls-tree", "-r", "--name-only", rev, "--", PACKAGE_PREFIX).decode().split()
    return {name[len(PACKAGE_PREFIX):]: git(repo, "show", f"{rev}:{name}") for name in names if name.endswith(".py")}


def sync(repo: Path, rev: str) -> dict:
    commit = git(repo, "rev-parse", rev).decode().strip()
    if git(repo, "status", "--porcelain", "--", PACKAGE_PREFIX).strip():
        print(f"note: {repo} has uncommitted package changes; vendoring the commit, not the working tree", file=sys.stderr)
    files = upstream_files(repo, commit)
    version = next((line.split("=", 1)[1].strip().strip('"') for line in
                    git(repo, "show", f"{commit}:pyproject.toml").decode().splitlines()
                    if line.startswith("version")), "unknown")
    for old in VENDOR.rglob("*.py"):
        if old.relative_to(VENDOR).as_posix() not in files:
            old.unlink()
    for rel, data in files.items():
        target = VENDOR / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    pin = {"package": "neyvia-cl", "version": version, "commit": commit,
           "source": "standalone neyvia-cl repository (not yet published; Paul decides where)",
           "files": {rel: digest(data) for rel, data in sorted(files.items())}}
    PIN.write_text(json.dumps(pin, indent=1) + "\n", encoding="utf-8", newline="\n")
    return pin


def check(repo: Path | None) -> list[str]:
    pin = json.loads(PIN.read_text(encoding="utf-8"))
    problems = []
    present = {p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*.py") if "__pycache__" not in p.parts}
    for rel in sorted(present - set(pin["files"])):
        problems.append(f"{rel}: not in the pin (edit neyvia-cl upstream, then re-sync)")
    for rel, expected in pin["files"].items():
        path = VENDOR / rel
        if not path.is_file():
            problems.append(f"{rel}: missing")
        elif digest(path.read_bytes()) != expected:
            problems.append(f"{rel}: differs from the pinned commit (edit neyvia-cl upstream, then re-sync)")
    if repo is not None:
        upstream = upstream_files(repo, pin["commit"])
        if {rel: digest(data) for rel, data in upstream.items()} != pin["files"]:
            problems.append(f"pin does not match {repo} at {pin['commit'][:12]}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=os.environ.get("NEYVIA_CL_REPO"))
    parser.add_argument("--rev", default="HEAD")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    repo = Path(args.repo) if args.repo else None
    if args.check:
        problems = check(repo)
        print("\n".join(problems) if problems else "src/neyvia_cl matches its pin")
        return 1 if problems else 0
    if repo is None:
        parser.error("--repo (or NEYVIA_CL_REPO) is required to sync")
    pin = sync(repo, args.rev)
    print(f"vendored neyvia-cl {pin['version']} at {pin['commit'][:12]}: {len(pin['files'])} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
