"""Rebuild every file that is made from other files, in the one order that works, and check the result.

    python scripts/refresh_generated.py            rebuild and check
    python scripts/refresh_generated.py --check    only check; nothing is written

Run it after the last merge before a release, look at `git diff`, and commit. Nothing is committed, downloaded or sent.
Files keep the line endings they have in Git, whichever system this runs on.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
# (what a person calls it, script, options to write, options to check)
STEPS = (
    ("compiled manuals", "scripts/cl_compile_manuals.py", ("--manuals-only",), ("--check", "--manuals-only")),
    ("manual cache", "scripts/build_fixcl_manual_cache.py", (), ("--check",)),
    ("words that lead LAYA to a manual", "tools/laya/build_route_vocab.py", (), ("--check",)),
    ("tool lists of the harness extensions", "scripts/build_harness_mods.py", (), ("--check",)),
    ("skills of the Claude Code extension", "scripts/build_claude_plugin_skills.py", (), ("--check",)),
    ("component map", "scripts/component_graph.py", ("--write",), ("--check",)),
    ("add-on lists", "scripts/package_onboarding_packs.py", ("--manifest-only",), None),
    ("module map", "scripts/generate_module_map.py", ("--full",), ("--check",)),
)


def local_packs() -> tuple[str, ...]:
    packages = json.loads((ROOT / "config/onboarding_packs.json").read_text(encoding="utf-8"))["packages"]
    return tuple(part for name, pack in packages.items() if pack.get("localComponents") for part in ("--pack-id", name))


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def keep_line_ends() -> None:
    """A generator writes the line endings of the system it runs on; the file keeps the ones it has in Git."""
    for name in filter(None, git("diff", "--name-only", "-z", "HEAD").decode("utf-8").split("\0")):
        path = ROOT / name
        before = subprocess.run(["git", "show", "HEAD:" + name], cwd=ROOT, capture_output=True)
        if before.returncode or not path.is_file() or b"\0" in before.stdout:
            continue
        ends = before.stdout.count(b"\r\n")
        now = path.read_bytes()
        plain = now.replace(b"\r\n", b"\n")
        kept = plain.replace(b"\n", b"\r\n") if ends * 2 > before.stdout.count(b"\n") else plain if not ends else now
        if kept != now:
            path.write_bytes(kept)


def run(title: str, script: str, options: tuple[str, ...]) -> bool:
    print(f"- {title} …", flush=True)
    done = subprocess.run([sys.executable, str(ROOT / script), *options], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        print("  " + "\n  ".join((done.stderr.strip() or done.stdout.strip()).splitlines()[-6:]))
    return done.returncode == 0


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--check", action="store_true", help="only check; nothing is written")
    only_check = options.parse_args().check
    steps = [step for step in STEPS if (ROOT / step[1]).is_file()]
    if not only_check:
        git("add", "--intent-to-add", "--all")  # the module map reads Git's list of files, so new ones must be in it
        for title, script, write, _ in steps:
            if script.endswith("package_onboarding_packs.py"):
                write += local_packs()
            if not run(title, script, write):
                print(f"Stopped at: {title}. What was rebuilt before it stays.")
                return 1
            keep_line_ends()
    print("Checking:")
    bad = [title for title, script, _, check in steps if check is not None and not run(title, script, check)]
    if bad:
        print("Not up to date: " + ", ".join(bad) + ".")
        return 1
    print("Every generated file fits its sources.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
