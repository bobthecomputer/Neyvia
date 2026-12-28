"""Set Neyvia's version in every file that carries it, or check that they all agree.

    python scripts/set_version.py 0.2.3
    python scripts/set_version.py --check [--tag neyvia-v0.2.3]

package.json is the one the program reads (grant_agent/neyvia_version.py; an installed app reads the VERSION file made
from it). The desktop program, the lock files, the Python package and the download link in README.md need the same
number: the updater offers only a higher one, and the link names the installer file. The release workflow runs --check
with the tag it was started from, and tests/test_release_version.py runs it on every checkout.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(\d+\.\d+\.\d+)"
# (file, what stands around the number). Every match in a file is set; a place without any match is an error.
PLACES = (
    ("package.json", rf'\A\{{[^{{}}]*?"version": "{NUMBER}"'),
    ("package-lock.json", rf'\A\{{[^{{}}]*?"version": "{NUMBER}"'),
    ("package-lock.json", rf'"": \{{[^{{}}]*?"version": "{NUMBER}"'),
    ("src-tauri/tauri.conf.json", rf'\A\{{[^{{}}]*?"version": "{NUMBER}"'),
    ("src-tauri/Cargo.toml", rf'\A\[package\][^\[]*?^version = "{NUMBER}"'),
    ("src-tauri/Cargo.lock", rf'^name = "neyvia-desktop"\r?\nversion = "{NUMBER}"'),
    ("pyproject.toml", rf'^\[project\][^\[]*?^version = "{NUMBER}"'),
    ("uv.lock", rf'^name = "neyvia-runtime"\r?\nversion = "{NUMBER}"'),
    ("README.md", rf"/releases/download/neyvia-v{NUMBER}/"),
    ("README.md", rf"/Neyvia_{NUMBER}_"),
)


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8")  # as it is: some of these files have Windows line endings


def versions(root: Path = ROOT) -> list[tuple[str, str]]:
    """(file, version) for every place, in order."""
    found = []
    for name, pattern in PLACES:
        numbers = re.findall(pattern, _read(root / name), re.M)
        if not numbers:
            raise SystemExit(f"{name} no longer says its version where scripts/set_version.py looks for it.")
        found += [(name, number) for number in numbers]
    return found


def problems(root: Path = ROOT, tag: str = "") -> list[str]:
    """One line for each place that does not agree with package.json, and for a tag that names another version."""
    found = versions(root)
    want = found[0][1]
    wrong = [f"{name} says {number}, but package.json says {want}." for name, number in found if number != want]
    if tag and tag != f"neyvia-v{want}":
        wrong.append(f"The tag is {tag}, but this is version {want}: its tag is neyvia-v{want}.")
    return wrong


def set_version(version: str, root: Path = ROOT) -> list[str]:
    """Write the version everywhere. Returns the files that changed."""
    if not re.fullmatch(NUMBER, version):
        raise SystemExit(f"{version!r} is not a version like 0.2.3.")
    versions(root)  # every place is there, before anything is written
    changed = []
    for name in dict.fromkeys(name for name, _ in PLACES):
        old = new = _read(root / name)
        for pattern in (pattern for place, pattern in PLACES if place == name):
            new = re.sub(pattern, lambda match: match[0][:match.start(1) - match.start()] + version + match[0][match.end(1) - match.start():], new, flags=re.M)
        if new != old:
            (root / name).write_bytes(new.encode("utf-8"))
            changed.append(name)
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version", nargs="?", help="the new version, like 0.2.3")
    parser.add_argument("--check", action="store_true", help="only say whether every place agrees")
    parser.add_argument("--tag", default="", help="with --check: the release tag that must fit the version")
    args = parser.parse_args()
    if args.check == bool(args.version):
        parser.error("give a version, or --check")
    if args.version:
        for name in set_version(args.version):
            print(f"{name}: {args.version}")
    wrong = problems(tag=args.tag)
    if wrong:
        raise SystemExit("\n".join(wrong) + "\nSet it everywhere with: python scripts/set_version.py <version>")
    print(f"Neyvia {versions()[0][1]}: every place agrees.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
