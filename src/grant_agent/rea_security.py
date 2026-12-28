"""OMP-style vulnerability lookup and read-only security scan: dependency inventories matched against OSV, NVD and the CISA KEV catalogue.

Everything here reads: lockfiles, manifests and the build metadata embedded in binaries are
parsed locally; the only network traffic is GET/POST to the three public databases, cached
under the state root so a scan can repeat offline. Unknown is reported as unknown, never as
clean. Nothing is patched, installed or executed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .read_apart import ReadingStopped, read_apart

OSV_QUERY_BATCH = "https://api.osv.dev/v1/querybatch"
OSV_VULN = "https://api.osv.dev/v1/vulns/"
NVD_API = "https://services.nvd.nist.gov/rest/json/cves/2.0"
KEV_FEED = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
EPSS_API = "https://api.first.org/data/v1/epss"
USER_AGENT = "Neyvia-rea/1 (+https://github.com/bobthecomputer/Neyvia)"
CACHE_TTL = {"osv": 24 * 3600, "vuln": 7 * 24 * 3600, "kev": 24 * 3600, "nvd": 7 * 24 * 3600, "epss": 24 * 3600}
ECOSYSTEMS = {"npm": "npm", "pypi": "PyPI", "cargo": "crates.io", "crates.io": "crates.io", "go": "Go", "golang": "Go", "nuget": "NuGet", "maven": "Maven", "rubygems": "RubyGems", "gem": "RubyGems",
              "packagist": "Packagist", "composer": "Packagist", "pub": "Pub", "hex": "Hex", "cocoapods": "CocoaPods", "swift": "SwiftURL", "debian": "Debian", "alpine": "Alpine"}
SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "MODERATE": 2, "LOW": 1, "UNKNOWN": 0}
# OSV has no advisories for these, and answers a whole request with HTTP 400 when one of them is in it.
NOT_IN_OSV = frozenset({"CocoaPods"})
MAX_PACKAGES = 3000
MAX_FILES, MAX_FILES_READ = 200_000, 20_000  # names looked at, files opened
FILE_SECONDS, MAX_STOPPED = 30, 10  # one file may keep its reader busy this long, and so many files may do that before the scan ends
SKIP_DIRECTORIES = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build", ".cache", "site-packages", "vendor"}


class Cache:
    def __init__(self, root: Path):
        self.root = Path(root) / ".neyvia" / "rea" / "cache"
        self.hits = 0
        self.misses = 0
        self.writes = 0
        self.oldest = time.time()  # when the oldest answer used here was given

    def path(self, bucket: str, key: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.@+-]", "_", key)[:120]
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]  # distinct keys never share a file, however lossy `safe` is
        return self.root / bucket / (f"{safe}-{digest}.json")

    def get(self, bucket: str, key: str, *, max_age: float | None = None):
        path = self.path(bucket, key)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.misses += 1
            return None
        age = time.time() - float(payload.get("storedAt") or 0)
        ttl = CACHE_TTL.get(bucket, 86400) if max_age is None else max_age
        if age > ttl and max_age != float("inf"):
            self.misses += 1
            return None
        self.hits += 1
        if bucket in {"osv", "kev"}:
            self.oldest = min(self.oldest, float(payload.get("storedAt") or 0))
        return payload.get("value")

    def put(self, bucket: str, key: str, value) -> None:
        path = self.path(bucket, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"storedAt": time.time(), "value": value}), encoding="utf-8")
        self.writes += 1

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "writes": self.writes, "oldest": self.oldest, "root": str(self.root)}


def _http(url: str, *, data: bytes | None = None, timeout: float = 25, headers: dict | None = None) -> dict:
    request = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    request.add_header("User-Agent", USER_AGENT)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (fixed public hosts)
        return json.loads(response.read().decode("utf-8"))


# ---------------------------------------------------------------- dependency inventory

def inventory_dependencies(path: Path, *, max_packages: int = MAX_PACKAGES) -> dict:
    """Packages declared by lockfiles/manifests under ``path`` (or the one file), plus embedded Go/Rust/.NET metadata of binaries."""
    path = Path(path)
    packages: dict[tuple, dict] = {}
    sources, limitations = [], []
    skipped = {"folders": set(), "unread": [], "stopped": False}
    files = [path] if path.is_file() else list(_walk(path, skipped))
    there, pinned, loose, own = {(file.parent, file.name.lower()) for file in files}, {}, [], set()
    stopped = 0
    for file in files:
        name = file.name.lower()
        if name in UNREADABLE_LOCKFILES:
            skipped["unread"].append({"file": str(file), "why": "uncovered", "reason": "the scan cannot read this kind of package list"})
            continue
        try:
            if name in NEEDS_LOCKFILE and any((folder, lock) in there for folder in file.parents for lock in NEEDS_LOCKFILE[name][0]):
                continue
            answer = read_apart("rea_security", "read_dependency_file", str(file), seconds=FILE_SECONDS)
        except ReadingStopped as error:
            answer = {"why": "unread", "reason": str(error)}
            stopped += 1
        except (OSError, ValueError) as error:
            answer = {"why": "unread", "reason": f"the file could not be read ({str(error)[:200]})"}
        if "why" in answer:
            skipped["unread"].append({"file": str(file), **answer})
            if stopped >= MAX_STOPPED:
                limitations.append(f"The scan ended after {MAX_STOPPED} files that could not be read in time; the files after them were not looked at")
                skipped["stopped"] = True
                break
            continue
        found = answer["found"]
        if found is None:
            continue
        if found.get("missed"):
            skipped["unread"].append({"file": str(file), "why": "unread", "reason": found["missed"]})
        sources.append({"file": str(file), "kind": found["kind"], "packages": len(found["packages"]), "locked": found["locked"]})
        own.add(tuple(found.get("own") or ()))
        for row in found["packages"]:
            second = row.pop("list", None)
            if second and (Path(second).parent, Path(second).name.lower()) in there:
                continue  # that list is read by itself
            if not isinstance(row["name"], str) or not isinstance(row.get("version"), (str, type(None))):
                row = {**row, "name": str(row["name"]), "version": None, "range": str(row.get("version"))}
            row = {**row, **{part: _without_password(row[part]) for part in ("name", "range") if isinstance(row.get(part), str)}}
            key = (row["ecosystem"], row["name"], row.get("version"))
            entry = packages.setdefault(key, {**row, "sources": []})
            if row.get("version"):
                pinned.setdefault(_same(row["ecosystem"], row["name"]), []).append((file.parent, row["version"], found["locked"]))
            else:
                loose.append((entry, row, file))
            if str(file) not in entry["sources"]:
                entry["sources"].append(str(file))
            if len(packages) >= max_packages:
                break
        if len(packages) >= max_packages:
            limitations.append(f"Inventory stopped at {max_packages} packages")
            skipped["stopped"] = True
            break
    for entry, row, file in loose:
        entry["settled"] = entry.get("settled", True) and (_same(row["ecosystem"], row["name"]) in own or _settled(row, file, pinned))
    rows = sorted(packages.values(), key=lambda r: (r["ecosystem"], r["name"], r.get("version") or ""))
    limitations += [f"{Path(row['file']).name}: {row['reason']}" for row in skipped["unread"]]
    if skipped["folders"]:
        limitations.append("Folders not looked into (hidden ones, installed copies, build output and links to other folders): " + ", ".join(sorted(skipped["folders"])[:20]))
    return {"packages": rows, "count": len(rows), "sources": sources, "limitations": limitations, "unread": skipped["unread"], "stopped": skipped["stopped"],
            "unresolvedRanges": sum(1 for r in rows if not r.get("version"))}


def _same(ecosystem: str, name: str) -> tuple[str, str]:
    """One spelling for each package: PyPI and NuGet take several as the same."""
    return ecosystem, re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "PyPI" else name.lower() if ecosystem == "NuGet" else name


def _settled(row: dict, file: Path, pinned: dict) -> bool:
    """Whether a package without an exact version is answered elsewhere: it is the project's own code, the lockfile beside
    this file has it, or a file here or in a folder above gives a version that this one can take."""
    wanted = str(row.get("range") or "")
    if wanted.startswith(("workspace:", "file:", "link:", "portal:")) or "${project." in row["name"] + wanted:
        return True
    alias = re.match(r"npm:(@?[^@]+)@?(.*)", wanted)
    name, wanted = alias.groups() if alias else (row["name"], wanted)
    return any(locked and folder == file.parent and not _is_requirements(file) or folder in file.parents and _can_be(version, wanted)
               for folder, version, locked in pinned.get(_same(row["ecosystem"], name), ()))


def _can_be(version: str, wanted: str) -> bool:
    """Whether a version is in a range, by its first number for ^, ~ and the like. An address or a property says no version."""
    if "/" in wanted or "$" in wanted:
        return False
    def numbers(text: str) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", re.match(r"v?[\d.]*", text)[0])]
    have, wanted = numbers(version), re.sub(r"^[A-Za-z][\w.-]*\s*(\[[^\]]*\])?|;.*", "", wanted)  # flask[async]>=2; python_version > "3"
    fits = {"<": lambda want: have < want, "<=": lambda want: have <= want, ">": lambda want: have >= want, ">=": lambda want: have >= want, "!=": lambda want: True}
    return any(all(fits.get(sign, lambda want: have[:1] == want[:1])(numbers(number)) for sign, number in re.findall(r"([<>=!~^]*)\s*v?(\d[\w.+-]*)", choice))
               for choice in wanted.split("||"))


def read_dependency_file(file: str) -> dict:
    """The packages one file names, or why they cannot be told. Runs in a reader process, away from the service."""
    file = Path(file)
    try:
        if file.name.lower() in NEEDS_LOCKFILE:
            if re.search(NEEDS_LOCKFILE[file.name.lower()][1], _text(file), re.MULTILINE):
                raise _NotSupported("it names packages without their exact versions, and there is no lockfile for it", "unpinned")
            return {"found": None}
        return {"found": _parse_dependency_file(file, file.name.lower())}
    except _NotSupported as error:
        return {"why": error.why, "reason": str(error)}
    except Exception as error:  # the file is nobody's promise: whatever breaks on it is said about it
        what = "could not be opened" if isinstance(error, OSError) else "is damaged" if isinstance(error, ValueError) else "does not have the form of such a file"
        return {"why": "unread", "reason": f"the file {what} ({type(error).__name__}: {str(error)[:200]})"}


def _walk(root: Path, skipped: dict | None = None):
    """Every dependency file and program under ``root``. What is left out is noted in ``skipped``, so the scan can say so."""
    skipped = {"folders": set(), "unread": []} if skipped is None else skipped
    seen = opened = 0

    def closed(error: OSError):
        skipped["unread"].append({"file": str(error.filename), "why": "unread", "reason": f"the folder could not be opened ({type(error).__name__})"})

    for directory, folders, files in os.walk(root, followlinks=False, onerror=closed):
        left_out = {f for f in folders if f in SKIP_DIRECTORIES or f.startswith(".")}
        skipped["folders"].update(left_out)
        folders[:] = sorted(f for f in folders if f not in left_out)
        skipped["folders"].update(f"{f} (a link)" for f in folders if _leads_out(Path(directory) / f, root))
        for name in sorted(files):
            seen += 1
            if seen > MAX_FILES or opened >= MAX_FILES_READ:
                skipped["stopped"] = True
                return
            lowered = name.lower()
            listed = lowered in DEPENDENCY_FILES or lowered in UNREADABLE_LOCKFILES or lowered in NEEDS_LOCKFILE or lowered.endswith((".deps.json", ".csproj", ".fsproj", ".vbproj", ".cdx.json", ".spdx.json")) or (
                _is_requirements(Path(directory) / name))
            if listed or lowered.endswith((".exe", ".dll", ".so", ".dylib")):
                candidate = Path(directory) / name
                if candidate.is_symlink() or not candidate.is_file():
                    if listed and _leads_out(candidate, root):
                        skipped["unread"].append({"file": str(candidate), "why": "unread", "reason": "it is a link to another folder, which the scan does not follow"})
                    continue  # never follow a link out of the scanned tree
                opened += 1
                yield candidate


def _leads_out(path: Path, root: Path) -> bool:
    """A link to something outside the scanned folder. What it leads to inside is looked at in its own place."""
    return (path.is_symlink() or path.is_junction()) and not Path(os.path.realpath(path)).is_relative_to(os.path.realpath(root))


def _is_requirements(file: Path) -> bool:
    """requirements.txt, requirements-dev.txt, the requirements.in it is made from, and the files of a requirements folder (requirements/base.txt)."""
    name = file.name.lower()
    return name.endswith((".txt", ".in")) and (name.startswith("requirements") or file.parent.name.lower() == "requirements")


DEPENDENCY_FILES = {"package-lock.json", "package.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "requirements.txt", "requirements-dev.txt", "poetry.lock",
                    "uv.lock", "pipfile.lock", "cargo.lock", "go.mod", "go.sum", "gemfile.lock", "composer.lock", "packages.lock.json", "packages.config", "pubspec.lock",
                    "podfile.lock", "pom.xml", "sbom.json", "bom.json", "pyproject.toml", "pdm.lock",
                    "directory.packages.props", "directory.build.props"}
# Package lists nothing here can read: named in the result, so a project that uses one is not called clean without a word.
UNREADABLE_LOCKFILES = {"bun.lock", "bun.lockb", "deno.lock", "gradle.lockfile", "buildscript-gradle.lockfile", "build.gradle", "build.gradle.kts", "libs.versions.toml",
                        "package.resolved", "cartfile.resolved", "mix.lock", "rebar.lock", "conan.lock", "paket.lock", "pylock.toml", "conda-lock.yml", "pixi.lock",
                        "gems.locked", "stack.yaml.lock", "cabal.project.freeze", "renv.lock", "bom.xml"}
# Files that name packages by a range at best: the lockfiles that say which versions those are, and what shows that there are any.
_PYTHON = (("uv.lock", "poetry.lock", "pdm.lock", "pipfile.lock", "requirements.txt"), r"(install|setup|tests)_requires?\b")
NEEDS_LOCKFILE = {"setup.py": _PYTHON, "setup.cfg": _PYTHON, "pipfile": (("pipfile.lock",), r"^\[(dev-)?packages\]\s*\n\s*[\w\"']"),
                  "cargo.toml": (("cargo.lock",), r"^\[(.*\.)?(dev-|build-)?dependencies(\.|\]\s*\n\s*\w)"), "composer.json": (("composer.lock",), r'"[\w.-]+/[\w.-]+"\s*:\s*"'),
                  "gemfile": (("gemfile.lock", "gems.locked"), r"^\s*gem(spec)?\b"), "podfile": (("podfile.lock",), r"^\s*pod\b"),
                  "pubspec.yaml": (("pubspec.lock",), r"^(dev_)?dependencies:"), "mix.exs": (("mix.lock",), r"\{:\w+,")}


class _NotSupported(ValueError):
    """A file the scan understands well enough to know that it cannot read what is in it."""

    def __init__(self, reason: str, why: str = "uncovered"):
        super().__init__(reason)
        self.why = why


def _text(file: Path) -> str:
    """A dependency file as text, also when Windows PowerShell wrote it (``pip freeze > requirements.txt`` gives UTF-16)
    and with the same line ends on every system: Git on Windows gives a lockfile Windows line ends."""
    data = file.read_bytes()
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _xml(file: Path) -> str:
    """The same for a file in XML, without what is commented out."""
    return re.sub(r"<!--.*?-->", "", _text(file), flags=re.DOTALL)


def _without_password(text: str) -> str:
    """An address without the name and password in it: https://me:secret@host/x is https://host/x."""
    return re.sub(r"(?<=//)[^/\s]*@", "", text)


def _parse_dependency_file(file: Path, name: str) -> dict | None:
    text = None
    if name in {"package-lock.json", "npm-shrinkwrap.json"}:
        payload = json.loads(_text(file))
        rows = []
        if isinstance(payload.get("packages"), dict):
            for key, meta in payload["packages"].items():
                if "node_modules/" not in key or not isinstance(meta, dict) or not meta.get("version"):
                    continue
                package_name = meta.get("name") or key.split("node_modules/")[-1]
                rows.append({"ecosystem": "npm", "name": package_name, "version": meta["version"], "dev": bool(meta.get("dev")), "scope": "direct" if key.count("node_modules/") == 1 else "transitive"})
        elif isinstance(payload.get("dependencies"), dict):
            rows.extend(_lock_v1(payload["dependencies"], "direct"))
        return {"kind": "npm-lock", "locked": True, "packages": rows}
    if name == "package.json":
        payload = json.loads(_text(file))
        rows = []
        for section, dev in (("dependencies", False), ("devDependencies", True), ("optionalDependencies", False)):
            for package_name, spec in (payload.get(section) or {}).items():
                exact = re.fullmatch(r"=?v?(\d+\.\d+\.\d+(?:[-+][\w.]+)?)", str(spec).strip())
                rows.append({"ecosystem": "npm", "name": package_name, "version": exact.group(1) if exact else None, "range": str(spec), "dev": dev, "scope": "direct"})
        return {"kind": "npm-manifest", "locked": False, "packages": rows, "own": ("npm", str(payload.get("name")))}
    if name == "yarn.lock":
        text = _text(file)
        rows = []
        for block in re.split(r"\n(?=\S)", text):
            header = block.split("\n", 1)[0].strip().rstrip(":")
            version = re.search(r'^\s+version:?\s+"?([^"\n]+)"?', block, re.MULTILINE)
            if not header or header.startswith("#") or not version:
                continue
            first = header.split(",")[0].strip().strip('"')
            package_name, _, wanted = first[1:].partition("@")
            package_name = first[:1] + package_name
            if alias := re.match(r"npm:(@?[^@]+)@", wanted):  # "short@npm:real@^1" is the package "real"
                package_name = alias.group(1)
            if wanted.startswith("workspace:"):
                continue  # the project itself
            if re.match(r"(?:git|https?|ssh|file|link|portal)\b", wanted):
                rows.append(_uncovered(package_name, "it does not come from the npm registry"))
            else:
                rows.append({"ecosystem": "npm", "name": package_name, "version": version.group(1).strip(), "scope": "transitive"})
        return {"kind": "yarn-lock", "locked": True, "packages": rows}
    if name == "pnpm-lock.yaml":
        text = _text(file)
        rows, section = [], ""
        for line in text.splitlines():
            if line[:1].strip():
                section = line.split(":", 1)[0]
            entry = re.match(r"""^  ['"]?([^\s'"].*?)['"]?:\s*(?:\{\})?\s*$""", line) if section == "packages" else None
            if not entry:
                continue
            # "/name/1.0.0_peer@2" up to version 5 of the file, "/name@1.0.0(peer@2)" in 6, "name@1.0.0" since 9
            exact = re.match(r"/?((?:@[^/@]+/)?[^@/]+)@(\d[^(:_]*)", entry.group(1)) or re.match(r"/((?:@[^/@]+/)?[^@/]+)/(\d[^(:_/]*)", entry.group(1))
            rows.append({"ecosystem": "npm", "name": exact.group(1), "version": exact.group(2), "scope": "transitive"} if exact else
                        _uncovered(entry.group(1), "it does not come from the usual npm registry"))
        return {"kind": "pnpm-lock", "locked": True, "packages": rows}
    if _is_requirements(file):
        rows = []
        prose = not name.startswith("requirements")  # a folder called requirements can also hold ordinary text
        for line in _text(file).splitlines():
            line = _without_password(line.split("#", 1)[0].strip())
            other = re.match(r"(?:-r|--requirement)[\s=]*(\S+)", line)
            if prose and not re.match(r"-|\.{0,2}[\\/]|[\w+]+://|[A-Za-z0-9][\w.-]*\s*(?:\[[^\]]*\]\s*)?(?:[=<>~!;@\\]|$)", line):
                continue
            local = re.match(r"(?:(?:-e|--editable)[\s=]*)?(\.\S*)$", line)
            if other:
                second = Path(os.path.normpath(file.parent / other.group(1).replace("\\", "/")))
                rows.append({**_uncovered(other.group(1), "it is a second list, which the scan does not open"), "list": str(second)})
            elif local and not local.group(1).endswith((".whl", ".zip", ".gz")):
                continue  # the project's own code
            elif re.match(r"-e\b|--editable\b|[./]|[\w+]+://", line):
                rows.append(_uncovered(re.sub(r"^(?:-e|--editable)[\s=]*", "", line), "it does not come from PyPI"))
            elif row := _python_requirement(line):
                rows.append(row)
        return {"kind": "pip-requirements", "locked": False, "packages": rows}
    if name in {"poetry.lock", "uv.lock", "pdm.lock", "cargo.lock"}:
        ecosystem = "crates.io" if name == "cargo.lock" else "PyPI"
        rows = [{"ecosystem": ecosystem, "name": package["name"], "version": package["version"], "scope": "transitive"}
                for package in tomllib.loads(_text(file)).get("package") or [] if package.get("version")]
        return {"kind": name.replace(".", "-"), "locked": True, "packages": rows}
    if name == "pyproject.toml":
        payload = tomllib.loads(_text(file))
        project = payload.get("project") or {}
        lists = [project.get("dependencies") or [], *(project.get("optional-dependencies") or {}).values(), *(payload.get("dependency-groups") or {}).values()]
        rows = [row for items in lists for item in items if isinstance(item, str) and (row := _python_requirement(item))]
        poetry = ((payload.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
        rows += [{"ecosystem": "PyPI", "name": k.lower().replace("_", "-"), "version": None, "range": v if isinstance(v, str) else None, "scope": "direct"} for k, v in poetry.items() if k != "python"]
        return {"kind": "pyproject", "locked": False, "packages": rows, "own": _same("PyPI", str(project.get("name")))}
    if name == "pipfile.lock":
        payload = json.loads(_text(file))
        rows = [{"ecosystem": "PyPI", "name": k.lower(), "version": (v.get("version") or "").lstrip("=") or None, "scope": "direct", "dev": section == "develop"}
                for section in ("default", "develop") for k, v in (payload.get(section) or {}).items() if isinstance(v, dict)]
        return {"kind": "pipfile-lock", "locked": True, "packages": rows}
    if name == "go.mod":
        text = _text(file)
        replaced = {(old, at): (new, version) for old, at, new, version in
                    re.findall(r"^[ \t]*(?:replace[ \t]+)?(\S+)(?:[ \t]+(v\S+))?[ \t]+=>[ \t]+(\S+)(?:[ \t]+(v\S+))?", text, re.MULTILINE)}
        text = re.sub(r"^(?:exclude|replace|retract)[ \t]*\(.*?^[ \t]*\)", "", text, flags=re.MULTILINE | re.DOTALL)  # versions that are not used
        asked = [(m.group(1), m.group(2), "// indirect" in m.group(0)) for m in re.finditer(r"^[ \t]*(?:require[ \t]+)?([\w.\-/~]+\.[\w.\-/~]+)[ \t]+(v[\w.+-]+)(?:[ \t]*//.*)?[ \t]*$", text, re.MULTILINE)]
        used = [(*(replaced.get((module, version)) or replaced.get((module, "")) or (module, version)), indirect) for module, version, indirect in asked]
        rows = [{"ecosystem": "Go", "name": module, "version": version, "scope": "direct", "indirect": indirect} for module, version, indirect in used if version]  # none: a folder of the project
        return {"kind": "go-mod", "locked": False, "packages": rows}
    if name == "go.sum":
        text = _text(file)
        rows = [{"ecosystem": "Go", "name": m.group(1), "version": m.group(2), "scope": "transitive"}  # "/go.mod" behind a version: Go only looked at it while it chose
                for m in re.finditer(r"^(\S+)\s+(v[\w.+-]+)\s+h1:", text, re.MULTILINE)]
        return {"kind": "go-sum", "locked": True, "packages": rows}
    if name == "gemfile.lock":
        text = _text(file)
        rows = [{"ecosystem": "RubyGems", "name": m.group(1), "version": m.group(2), "scope": "transitive"}  # after a "-" stands the system it was built for
                for m in re.finditer(r"^    ([\w\-.]+) \(([\w.]+)(?:-[\w.\-]+)?\)", text, re.MULTILINE)]
        return {"kind": "bundler-lock", "locked": True, "packages": rows}
    if name == "composer.lock":
        payload = json.loads(_text(file))
        rows = [{"ecosystem": "Packagist", "name": p.get("name"), "version": exact.group(1) if (exact := re.match(r"v?(\d.*)", str(p.get("version")))) else None,
                 "range": str(p.get("version")), "scope": "transitive", "dev": section == "packages-dev"}  # "dev-main" is a branch, which no advisory names
                for section in ("packages", "packages-dev") for p in (payload.get(section) or []) if isinstance(p, dict)]
        return {"kind": "composer-lock", "locked": True, "packages": rows}
    if name == "packages.lock.json":
        payload = json.loads(_text(file))
        rows = []
        for framework in (payload.get("dependencies") or {}).values():
            for package_name, meta in (framework or {}).items():
                rows.append({"ecosystem": "NuGet", "name": package_name, "version": (meta or {}).get("resolved"), "scope": "direct" if (meta or {}).get("type") == "Direct" else "transitive"})
        return {"kind": "nuget-lock", "locked": True, "packages": rows}
    if name == "packages.config":
        text = _xml(file)
        rows = []
        for m in re.finditer(r"<package\s([^>]*)>", text):
            own = dict(re.findall(r"""\b(id|version)\s*=\s*["']([^"']+)["']""", m.group(1)))
            if own.get("id"):
                rows.append({"ecosystem": "NuGet", "name": own["id"], "version": own.get("version"), "scope": "direct"})
        return {"kind": "nuget-config", "locked": True, "packages": rows}
    if name.endswith((".csproj", ".fsproj", ".vbproj", ".props")):
        text = _xml(file)
        rows = []
        for m in re.finditer(r"""<Package(?:Reference|Version)\b((?:[^>"']|"[^"]*"|'[^']*')*?)(?:/>|>(.*?)</Package(?:Reference|Version)>)""", text, re.DOTALL):
            included = re.search(r"""\bInclude\s*=\s*["']([^"']+)["']""", m.group(1))
            version = re.search(r"""\bVersion(?:Override)?\s*=\s*["']([^"']+)["']""", m.group(1)) or re.search(r"<Version>\s*([^<]+?)\s*</Version>", m.group(2) or "")
            if included:  # without a version here it is set elsewhere, for example in Directory.Packages.props
                exact = version and re.fullmatch(r"\[?(\d[\w.+-]*)\]?", version.group(1))
                rows.append({"ecosystem": "NuGet", "name": included.group(1), "version": exact.group(1) if exact else None, "range": version.group(1) if version else None, "scope": "direct"})
        return {"kind": "msbuild-project", "locked": False, "packages": rows} if rows else None
    if name.endswith(".deps.json"):
        payload = json.loads(_text(file))
        rows = []
        for key, meta in (payload.get("libraries") or {}).items():
            if "/" in key and isinstance(meta, dict) and meta.get("type") == "package":
                package_name, version = key.split("/", 1)
                rows.append({"ecosystem": "NuGet", "name": package_name, "version": version, "scope": "transitive"})
        return {"kind": "dotnet-deps", "locked": True, "packages": rows}
    if name == "pubspec.lock":
        text = _text(file)
        rows = [{"ecosystem": "Pub", "name": m.group(1), "version": m.group(2), "scope": "transitive"} for m in re.finditer(r'^  ([\w\-]+):\n(?:.*\n){1,6}?\s+version: "([^"]+)"', text, re.MULTILINE)]
        return {"kind": "pub-lock", "locked": True, "packages": rows}
    if name == "podfile.lock":
        text = _text(file)
        rows = [{"ecosystem": "CocoaPods", "name": m.group(1), "version": m.group(2), "scope": "transitive"} for m in re.finditer(r"^  - ([\w\-+./]+) \(([\w.\-]+)\)", text, re.MULTILINE)]
        return {"kind": "cocoapods-lock", "locked": True, "packages": rows}
    if name == "pom.xml":
        text = _xml(file)
        given = {pair for block in re.findall(r"<properties>(.*?)</properties>", text, re.DOTALL) for pair in re.findall(r"<([\w.-]+)>\s*([^<]+?)\s*</", block)}
        values = {key: value for key, value in given if sum(key == other for other, _ in given) == 1}  # a profile can give it another value
        text = re.sub(r"\$\{([\w.-]+)\}", lambda m: values.get(m.group(1), m.group(0)), text)
        rows = []
        for block in re.findall(r"<dependency>(.*?)</dependency>", re.sub(r"<exclusions>.*?</exclusions>", "", text, flags=re.DOTALL), re.DOTALL):
            group, artifact, version = (found and found.group(1) for found in (re.search(rf"<{tag}>\s*([^<]+?)\s*</{tag}>", block) for tag in ("groupId", "artifactId", "version")))
            if group and artifact:
                exact = version and re.fullmatch(r"\[?([^\[\](),$]+)\]?", version)
                rows.append({"ecosystem": "Maven", "name": f"{group}:{artifact}", "version": exact.group(1) if exact else None, "range": version, "scope": "direct"})
        known = {row["name"] for row in rows if row["version"]}  # the version can stand apart, in <dependencyManagement>
        rows = [row for row in rows if row["version"] or row["name"] not in known]
        return {"kind": "maven-pom", "locked": False, "packages": rows}
    if name in {"sbom.json", "bom.json"} or name.endswith((".cdx.json", ".spdx.json")):
        payload = json.loads(_text(file))
        rows = []
        if isinstance(payload.get("sbom"), dict):  # as GitHub hands it out
            payload = payload["sbom"]
        if "@graph" in payload:
            raise _NotSupported("the scan cannot read SPDX 3 lists yet; an SPDX 2 or CycloneDX list works", "unread")
        if not payload.keys() & {"components", "packages", "bomFormat", "spdxVersion"}:
            raise _NotSupported("it is not a CycloneDX or SPDX list, the two kinds of parts list the scan can read")
        for component in _components(payload.get("components")):
            if component.get("purl") or component.get("type") != "file":
                rows.append(_sbom_row(component.get("purl"), component.get("name"), component.get("version"), component.get("group")))
        for package in payload.get("packages") or []:
            purl = next((ref.get("referenceLocator") for ref in package.get("externalRefs") or [] if ref.get("referenceType") == "purl"), None)
            rows.append(_sbom_row(purl, package.get("name"), package.get("versionInfo")))
        return {"kind": "sbom", "locked": True, "packages": rows}
    if name.endswith((".exe", ".dll", ".so", ".dylib")):
        return _binary_dependencies(file)
    return None


def _uncovered(name: str, reason: str) -> dict:
    """A package that is listed but cannot be looked up: it stays in the result, with why."""
    return {"ecosystem": "unknown", "name": name, "version": None, "reason": reason, "scope": "direct"}


def _python_requirement(line: str) -> dict | None:
    match = re.match(r"([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*(?:===?\s*([\w.+!-]+)(?!\s*,|[\w.*+!-]))?", line)
    return match and {"ecosystem": "PyPI", "name": match.group(1).lower().replace("_", "-"), "version": match.group(2), "range": line, "scope": "direct"}


def _components(rows):
    for component in rows or []:
        yield component
        yield from _components(component.get("components"))


def _sbom_row(purl, name, version, group=None) -> dict:
    """One entry of a parts list, under the name the database uses. A CycloneDX ``name`` alone is not that name: the group
    (org.apache.logging.log4j) or scope (@babel) stands apart, and a lookup without it finds nothing, which reads as clean."""
    kind, _, rest = str(purl or "").removeprefix("pkg:").lstrip("/").split("#", 1)[0].split("?", 1)[0].partition("/")
    path, at, stated = rest.rpartition("@")
    if not at or "/" in stated:  # no version; the @ was the one of an npm scope
        path, stated = rest, ""
    kind, parts = kind.lower(), urllib.parse.unquote(path).strip("/").split("/")
    # Linux packages are listed per release of the system (Debian:12, Alpine:v3.20), which a part does not say.
    ecosystem, full = None if kind in {"debian", "alpine"} else ECOSYSTEMS.get(kind), parts[-1]
    if ecosystem == "Maven":
        full = ".".join(parts[:-1]) + ":" + parts[-1] if len(parts) > 1 else ""
    elif ecosystem in {"npm", "Go", "Packagist", "SwiftURL"}:
        full = "/".join(parts)
    if not ecosystem or not full:
        why = f"the scan cannot look up {kind} packages" if kind and not ecosystem else "the list does not say which registry it comes from"
        return {**_uncovered(str(name or purl or "a part without a name"), why), "scope": "sbom"}
    if ecosystem == "Go":  # some tools write the purl in lower case; the database keeps the case (github.com/BurntSushi/toml)
        full = next((own for own in (str(name), f"{group}/{name}") if own.lower() == full.lower()), full)
    return {"ecosystem": ecosystem, "name": full, "version": version or urllib.parse.unquote(stated) or None, "scope": "sbom"}


def _lock_v1(dependencies: dict, scope: str) -> list[dict]:
    rows = []
    for package_name, meta in dependencies.items():
        if isinstance(meta, dict) and meta.get("version"):
            name, version = package_name, str(meta["version"])
            if version.startswith("npm:"):  # installed under another name: "npm:real@1.0.0"
                name, _, version = version[4:].rpartition("@")
            rows.append({"ecosystem": "npm", "name": name, "version": version, "dev": bool(meta.get("dev")), "scope": scope} if version[:1].isdigit() else
                        _uncovered(package_name, "it does not come from the npm registry"))
            rows.extend(_lock_v1(meta.get("dependencies") or {}, "transitive"))
    return rows


def _binary_dependencies(file: Path) -> dict | None:
    from .rea_formats import FormatError, Mapped, cut_off, detect_format, go_buildinfo, parse_elf, parse_macho, parse_pe, rust_audit_info
    kind = detect_format(file)["format"]
    if kind not in {"pe", "elf", "macho"}:
        return None
    rows, missed = [], None  # missed: why a list, or a part of one, could not be read; what was found is still looked up
    try:
        with Mapped(file) as mapped:
            parsed = {"pe": parse_pe, "elf": parse_elf, "macho": parse_macho}[kind](mapped)
            if damage := cut_off(parsed):
                missed = f"the program is cut off, so a list of packages in it may be missing or incomplete ({damage})"
            go = go_buildinfo(mapped)
            if go and go.get("modules"):
                main = go["modules"].get("main")
                if main and main.get("version") and main["version"] != "(devel)":
                    rows.append({"ecosystem": "Go", "name": main["name"], "version": main["version"], "scope": "embedded-main"})
                for dep in go["modules"]["deps"]:
                    rows.append({"ecosystem": "Go", "name": dep["name"], "version": dep["version"], "scope": "embedded"})
                if go.get("version"):
                    rows.append({"ecosystem": "Go", "name": "stdlib", "version": go["version"].replace("go", "", 1), "scope": "toolchain"})
            elif go and go["layout"] == "pointer":
                missed = missed or "this Go program was built before Go 1.18, and the scan cannot read the package list such a program holds"
            if kind == "macho" and any(section["name"] in {".dep-v0", "__dep_v0"} for segment in (parsed["first"] or {}).get("segments", []) for section in segment["sections"]):
                missed = missed or "this Mac program holds a list of its Rust packages, which the scan can only read in Windows and Linux programs"
            rust = rust_audit_info(mapped, parsed, kind)
            if rust:
                if rust["limitations"]:
                    missed = missed or f"the list of Rust packages in this program could not be read ({rust['limitations'][0][:200]})"
                for package in rust["packages"]:
                    if package.get("source") == "crates.io" or package.get("source") == "registry":
                        rows.append({"ecosystem": "crates.io", "name": package["name"], "version": package["version"], "scope": "embedded"})
            # A version alone proves nothing: "logo1.5.png" holds one too. Every Go program names this function.
            if go and go["layout"] == "version-string-only" and not rows and not missed and mapped.data.find(b"runtime.goexit") >= 0:
                raise _NotSupported("this looks like a Go program, but it holds no list of the packages in it")
    except FormatError as error:
        missed = f"the program is damaged or of a kind the scan does not know, such as one for DOS, so a list of packages in it could not be looked for ({str(error)[:200]})"
    if missed and not rows:
        raise _NotSupported(missed, "unread")
    return {"kind": "binary-embedded", "locked": True, "packages": rows, "missed": missed} if rows else None


# ---------------------------------------------------------------- lookups

def osv_query(packages: list[dict], cache: Cache, *, offline: bool = False) -> dict:
    """OSV querybatch for exact (ecosystem, name, version) rows; cached per package for a day."""
    results, pending, errors, parts = {}, [], [], {}
    for row in packages:
        if not row.get("version") or row.get("ecosystem") in {None, "unknown", *NOT_IN_OSV}:
            continue
        key = f"{row['ecosystem']}/{row['name']}@{row['version']}"
        cached = cache.get("osv", key, max_age=float("inf") if offline else None)
        if cached is not None:
            results[key] = cached
        elif not offline:
            pending.append((key, row, {}))
    chunks = [pending[start:start + 500] for start in range(0, len(pending), 500)]
    while chunks:
        chunk = chunks.pop(0)
        body = json.dumps({"queries": [{"package": {"name": r["name"], "ecosystem": r["ecosystem"]}, "version": r["version"], **page} for _, r, page in chunk]}).encode()
        try:
            payload = _http(OSV_QUERY_BATCH, data=body)
        except (urllib.error.URLError, OSError, ValueError) as error:
            kinds = sorted({row["ecosystem"] for _, row, _ in chunk})
            if getattr(error, "code", None) == 400 and len(kinds) > 1:  # one kind it does not take must not hide the others
                chunks[:0] = [[entry for entry in chunk if entry[1]["ecosystem"] == kind] for kind in kinds]
                continue
            errors.append(f"OSV querybatch failed: {error}")
            for key, _, _ in chunk:
                results[key] = None
            continue
        more = []
        for (key, row, _), answer in zip(chunk, payload.get("results") or []):
            answer = answer or {}
            earlier = parts.pop(key, [])
            vulns = earlier + [{"id": v.get("id"), "modified": v.get("modified")} for v in answer.get("vulns") or []]
            if answer.get("next_page_token"):  # only part of the answer
                parts[key] = vulns
                more.append((key, row, {"page_token": answer["next_page_token"]}))
                continue
            results[key] = vulns
            cache.put("osv", key, vulns)
        if more:
            chunks.append(more)
    return {"results": results, "errors": errors, "queried": len(pending), "offlineUnknown": [k for k, r in results.items() if r is None] if offline else []}


def osv_vulnerability(vuln_id: str, cache: Cache, *, offline: bool = False) -> dict | None:
    cached = cache.get("vuln", vuln_id, max_age=float("inf") if offline else None)
    if cached is not None or offline:
        return cached
    try:
        payload = _http(OSV_VULN + urllib.request.quote(vuln_id))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    summary = {"id": payload.get("id"), "summary": (payload.get("summary") or payload.get("details") or "")[:500], "aliases": payload.get("aliases") or [],
               "published": payload.get("published"), "modified": payload.get("modified"),
               "severity": _osv_severity(payload), "affected": [{"package": a.get("package", {}).get("name"), "ecosystem": a.get("package", {}).get("ecosystem"),
                                                                "ranges": [{"type": r.get("type"), "events": r.get("events")} for r in a.get("ranges") or []][:3],
                                                                "versions": (a.get("versions") or [])[:10]} for a in (payload.get("affected") or [])[:5]],
               "references": [r.get("url") for r in (payload.get("references") or [])[:8]], "withdrawn": payload.get("withdrawn")}
    cache.put("vuln", vuln_id, summary)
    return summary


def _osv_severity(payload: dict) -> dict:
    database = payload.get("database_specific") or {}
    label = str(database.get("severity") or "").upper()
    score = None
    for entry in payload.get("severity") or []:
        if entry.get("type", "").startswith("CVSS"):
            score = entry.get("score")
    for affected in payload.get("affected") or []:
        specific = affected.get("ecosystem_specific") or {}
        if not label and specific.get("severity"):
            label = str(specific["severity"]).upper()
    return {"label": label or "UNKNOWN", "cvss": score}


def kev_catalog(cache: Cache, *, offline: bool = False) -> dict:
    cached = cache.get("kev", "catalog", max_age=float("inf") if offline else None)
    if cached is not None or offline:
        return cached or {"byCve": {}, "count": 0, "version": None, "stale": True}
    try:
        payload = _http(KEV_FEED, timeout=40)
    except (urllib.error.URLError, OSError, ValueError):
        stale = cache.get("kev", "catalog", max_age=float("inf"))
        return {**stale, "stale": True} if stale else {"byCve": {}, "count": 0, "version": None, "stale": True, "unavailable": True}
    by_cve = {row["cveID"]: {"vendor": row.get("vendorProject"), "product": row.get("product"), "name": row.get("vulnerabilityName"), "dateAdded": row.get("dateAdded"),
                             "dueDate": row.get("dueDate"), "ransomware": row.get("knownRansomwareCampaignUse"), "action": (row.get("requiredAction") or "")[:300]}
              for row in payload.get("vulnerabilities") or [] if row.get("cveID")}
    value = {"byCve": by_cve, "count": len(by_cve), "version": payload.get("catalogVersion"), "released": payload.get("dateReleased"), "stale": False}
    cache.put("kev", "catalog", value)
    return value


def nvd_lookup(*, cve: str | None = None, keyword: str | None = None, cache: Cache, offline: bool = False, limit: int = 10) -> dict:
    key = f"cve:{cve}" if cve else f"kw:{keyword}:{limit}"
    cached = cache.get("nvd", key, max_age=float("inf") if offline else None)
    if cached is not None or offline:
        return cached or {"items": [], "unavailable": True, "offline": True}
    query = f"?cveId={urllib.request.quote(cve)}" if cve else f"?keywordSearch={urllib.request.quote(keyword or '')}&resultsPerPage={max(1, min(limit, 50))}"
    headers = {"apiKey": os.environ["NVD_API_KEY"]} if os.environ.get("NVD_API_KEY") else None
    try:
        payload = _http(NVD_API + query, timeout=40, headers=headers)
    except (urllib.error.URLError, OSError, ValueError) as error:
        return {"items": [], "unavailable": True, "error": str(error)[:200]}
    items = []
    for wrapper in payload.get("vulnerabilities") or []:
        item = wrapper.get("cve") or {}
        metrics = item.get("metrics") or {}
        score = None
        for family in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
            entries = metrics.get(family) or []
            if entries:
                data = entries[0].get("cvssData") or {}
                score = {"version": data.get("version"), "base": data.get("baseScore"), "severity": data.get("baseSeverity") or entries[0].get("baseSeverity"), "vector": data.get("vectorString")}
                break
        description = next((d.get("value") for d in item.get("descriptions") or [] if d.get("lang") == "en"), "")
        items.append({"id": item.get("id"), "published": item.get("published"), "lastModified": item.get("lastModified"), "status": item.get("vulnStatus"),
                      "description": description[:600], "cvss": score, "cwe": [d.get("value") for w in item.get("weaknesses") or [] for d in w.get("description") or []][:5],
                      "references": [r.get("url") for r in (item.get("references") or [])[:6]]})
    value = {"items": items, "totalResults": payload.get("totalResults"), "unavailable": False}
    cache.put("nvd", key, value)
    return value


def epss_scores(cves: list[str], cache: Cache, *, offline: bool = False) -> dict:
    scores, pending = {}, []
    for cve in cves:
        cached = cache.get("epss", cve, max_age=float("inf") if offline else None)
        if cached is not None:
            scores[cve] = cached
        elif not offline:
            pending.append(cve)
    for start in range(0, len(pending), 100):
        chunk = pending[start:start + 100]
        try:
            payload = _http(EPSS_API + "?cve=" + ",".join(chunk))
        except (urllib.error.URLError, OSError, ValueError):
            break
        for row in payload.get("data") or []:
            value = {"epss": float(row.get("epss") or 0), "percentile": float(row.get("percentile") or 0), "date": row.get("date")}
            scores[row["cve"]] = value
            cache.put("epss", row["cve"], value)
    return scores


def vuln_lookup(root: Path, *, package: str | None = None, version: str | None = None, ecosystem: str | None = None, cve: str | None = None,
                keyword: str | None = None, offline: bool = False, limit: int = 10) -> dict:
    cache = Cache(root)
    result = {"query": {"package": package, "version": version, "ecosystem": ecosystem, "cve": cve, "keyword": keyword, "offline": offline}, "sources": {}}
    kev = kev_catalog(cache, offline=offline)
    result["sources"]["kev"] = {"count": kev.get("count"), "version": kev.get("version"), "stale": kev.get("stale"), "unavailable": kev.get("unavailable", False)}
    if cve:
        cve = cve.upper().strip()
        nvd = nvd_lookup(cve=cve, cache=cache, offline=offline)
        result["nvd"] = nvd
        result["kev"] = kev["byCve"].get(cve)
        result["epss"] = epss_scores([cve], cache, offline=offline).get(cve)
        result["osv"] = osv_vulnerability(cve, cache, offline=offline)
    if package:
        eco = ECOSYSTEMS.get((ecosystem or "").lower(), ecosystem) if ecosystem else None
        if not eco:
            raise ValueError("ecosystem is required with package (npm, PyPI, crates.io, Go, NuGet, Maven, RubyGems, Packagist, Pub)")
        if not version:
            raise ValueError("version is required with package; OSV matches exact versions")
        row = {"ecosystem": eco, "name": package, "version": version}
        answer = osv_query([row], cache, offline=offline)
        key = f"{eco}/{package}@{version}"
        vulns = answer["results"].get(key)
        details = []
        for item in (vulns or [])[:limit]:
            detail = osv_vulnerability(item["id"], cache, offline=offline) or {"id": item["id"], "summary": None, "aliases": []}
            cves = [a for a in [detail["id"], *detail.get("aliases", [])] if a.startswith("CVE-")]
            detail["kev"] = next((kev["byCve"][c] | {"cve": c} for c in cves if c in kev["byCve"]), None)
            details.append(detail)
        cves_all = sorted({a for d in details for a in [d["id"], *d.get("aliases", [])] if a.startswith("CVE-")})
        epss = epss_scores(cves_all, cache, offline=offline)
        for detail in details:
            detail["epss"] = max((epss[c] for c in [detail["id"], *detail.get("aliases", [])] if c in epss), key=lambda e: e["epss"], default=None)
        errors = [f"the database does not cover {eco}"] if eco in NOT_IN_OSV else answer["errors"]
        result["package"] = {"key": key, "known": vulns is not None, "vulnerabilityCount": len(vulns) if vulns is not None else None, "vulnerabilities": details, "errors": errors}
    if keyword and not cve:
        result["nvd"] = nvd_lookup(keyword=keyword, cache=cache, offline=offline, limit=limit)
    result["cache"] = cache.stats()
    result["limitations"] = ["Absence of a match is not proof of safety: only exact versions are matched and databases lag disclosures",
                             "Severity labels come from the database that published them; verify consequential findings against the advisory text"]
    return result


# ---------------------------------------------------------------- scan

SUBJECT_FILE_LIMIT = 200_000
SUBJECT_CONTENT_LIMIT = 256 * 1024 * 1024
SUBJECT_METHOD = ("SHA-256 over every file under the target (relative path, size, modification time) plus the full content of every "
                  "file the scan reads (dependency files and binaries); Neyvia's own rea state under the state root is excluded")


def subject_digest(target: Path, *, exclude=(), binary_limit: int = 60) -> dict:
    """One hash of the subject as the scan sees it, taken before and after a scan to report whether it changed.

    Every file's relative path, size and modification time (cheap, covers the whole tree), plus the content of every
    file the scan parses (the same walks the inventory and the hardening pass use). Never follows links out of the tree."""
    target = Path(target)
    excluded = {os.path.normcase(str(Path(p).resolve())) for p in exclude}
    digest = hashlib.sha256()
    files, hashed, complete, skipped = 0, 0, True, []

    def content(file: Path):
        nonlocal hashed
        try:
            size = file.stat().st_size
            if size > SUBJECT_CONTENT_LIMIT:
                skipped.append(str(file))
                return
            with file.open("rb") as stream:
                for block in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(block)
            hashed += 1
        except OSError as error:
            digest.update(f"unreadable:{type(error).__name__}".encode())

    if target.is_file():
        stat = target.stat()
        digest.update(f"{target.name}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", "surrogatepass"))
        content(target)
        files = 1
    elif target.is_dir():
        for directory, folders, names in os.walk(target, followlinks=False):
            folders[:] = sorted(f for f in folders if os.path.normcase(str((Path(directory) / f).resolve())) not in excluded)
            for name in sorted(names):
                files += 1
                if files > SUBJECT_FILE_LIMIT:
                    complete = False
                    break
                path = Path(directory) / name
                try:
                    stat = path.lstat()
                except OSError:
                    continue
                relative = path.relative_to(target).as_posix()
                digest.update(f"{relative}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", "surrogatepass"))
            if not complete:
                break
        read = sorted({str(p) for p in _walk(target)} | {str(p) for p in _walk_binaries(target, binary_limit)})
        for name in read:
            if not any(os.path.normcase(str(Path(name).resolve())).startswith(prefix) for prefix in excluded):
                digest.update(("\0content\0" + Path(name).relative_to(target).as_posix() + "\0").encode("utf-8", "surrogatepass"))
                content(Path(name))
    else:
        digest.update(b"missing")
    return {"sha256": digest.hexdigest(), "files": min(files, SUBJECT_FILE_LIMIT), "contentHashed": hashed,
            "complete": complete and not skipped, "contentSkipped": skipped[:20]}


def security_scan(root: Path, target: Path, *, offline: bool = False, max_packages: int = MAX_PACKAGES, detail_limit: int = 60, include_binaries: bool = True) -> dict:
    """Read-only scan: dependency inventory → OSV → KEV/EPSS enrichment, plus binary hardening observations.

    ``readOnly`` is observed, not asserted: the subject is hashed before and after the scan (``subjectHash``) and
    ``readOnly`` is true only when the two hashes are equal."""
    cache = Cache(root)
    own_state = Path(root) / ".neyvia" / "rea"  # the cache and Evidence ledger: Neyvia's own writes, never the subject's
    before = subject_digest(target, exclude=[own_state])
    started = time.time()
    inventory = inventory_dependencies(target, max_packages=max_packages)
    answer = osv_query(inventory["packages"], cache, offline=offline)
    kev = kev_catalog(cache, offline=offline)
    # Files first: one that could not be read can hide more than one package without a version.
    unknown = [{"package": Path(row["file"]).name, **row} for row in sorted(inventory["unread"], key=lambda r: r["why"] != "unread")]
    vulnerable_ids, answered, undetailed = [], 0, 0
    for row in inventory["packages"]:
        if row.get("ecosystem") in {None, "unknown", *NOT_IN_OSV}:
            unknown.append({"package": row["name"], "ecosystem": row.get("ecosystem"), "why": "uncovered", "reason": row.get("reason") or f"the database does not cover {row.get('ecosystem')}"})
            continue
        if not row.get("version"):
            unknown.append({"package": row["name"], "ecosystem": row.get("ecosystem"), "why": "unpinned", "reason": "no exact version (range or unresolved manifest)", "range": row.get("range"), "settled": row["settled"]})
            continue
        key = f"{row['ecosystem']}/{row['name']}@{row['version']}"
        vulns = answer["results"].get(key)
        if vulns is None:
            unknown.append({"package": key, "why": "unanswered", "reason": "not queried (offline and not cached, or OSV unavailable)"})
            continue
        answered += 1
        for item in vulns:
            vulnerable_ids.append((item["id"], row, key))
    detailed, seen = [], set()
    for vuln_id, row, key in vulnerable_ids[:detail_limit]:
        detail = osv_vulnerability(vuln_id, cache, offline=offline) if (vuln_id, key) not in seen else None
        undetailed += detail is None and (vuln_id, key) not in seen
        seen.add((vuln_id, key))
        detail = detail or {"id": vuln_id, "summary": None, "aliases": [], "severity": {"label": "UNKNOWN", "cvss": None}}
        cves = [a for a in [detail["id"], *detail.get("aliases", [])] if a.startswith("CVE-")]
        kev_hit = next(({**kev["byCve"][c], "cve": c} for c in cves if c in kev["byCve"]), None)
        detailed.append({"package": key, "ecosystem": row["ecosystem"], "scope": row.get("scope"), "dev": row.get("dev", False), "sources": row.get("sources", [])[:3],
                         "id": detail["id"], "aliases": detail.get("aliases", []), "summary": detail.get("summary"), "severity": detail.get("severity", {}).get("label", "UNKNOWN"),
                         "cvss": detail.get("severity", {}).get("cvss"), "kev": kev_hit, "published": detail.get("published"), "references": detail.get("references", [])[:3],
                         "confidence": "observed" if row.get("version") else "inferred"})
    cves_all = sorted({a for d in detailed for a in [d["id"], *d["aliases"]] if a.startswith("CVE-")})
    epss = epss_scores(cves_all, cache, offline=offline)
    for row in detailed:
        row["epss"] = max((epss[c] for c in [row["id"], *row["aliases"]] if c in epss), key=lambda e: e["epss"], default=None)
    binaries = _binary_hardening(target) if include_binaries else {"binaries": [], "findings": []}
    listed = {row.get("file") for row in unknown}
    unknown[:0] = [{"package": Path(row["path"]).name, "file": row["path"], "why": "unread", "reason": row["error"]}
                   for row in binaries["findings"] if row["kind"] == "unreadable" and row["path"] not in listed]
    detailed.sort(key=lambda r: (0 if r["kev"] else 1, -SEVERITY_ORDER.get(r["severity"], 0), -(r["epss"] or {}).get("epss", 0), r["package"]))
    summary = {"packages": inventory["count"], "queried": answered, "vulnerablePackages": len({d["package"] for d in detailed}),
               "advisories": len(vulnerable_ids), "detailed": len(detailed), "kevMatches": sum(1 for d in detailed if d["kev"]),
               "bySeverity": {label: sum(1 for d in detailed if d["severity"] == label) for label in ("CRITICAL", "HIGH", "MEDIUM", "MODERATE", "LOW", "UNKNOWN") if any(d["severity"] == label for d in detailed)},
               "unknown": len(unknown), "notChecked": {why: sum(1 for u in unknown if u["why"] == why) for why in ("unread", "uncovered", "unpinned", "unanswered")},
               "settled": sum(1 for u in unknown if u.get("settled")),
               "stoppedEarly": inventory["stopped"], "undetailed": undetailed + max(0, len(vulnerable_ids) - detail_limit), "binaryFindings": len(binaries["findings"]), "offline": offline, "durationMs": int((time.time() - started) * 1000)}
    limitations = inventory["limitations"] + answer["errors"] + ["Exact-version matching only; vendored/compiled-in code without metadata is invisible",
                                                                  "Advisory severity and KEV status are as published; confirm exploitability for the deployed configuration"]
    if binaries.get("more"):
        limitations.append(f"Only the first {len(binaries['binaries'])} programs were looked at for missing protections")
    if kev.get("stale"):
        limitations.append("KEV catalogue is stale or unavailable; exploited-in-the-wild flags may be missing")
    if len(vulnerable_ids) > detail_limit:
        limitations.append(f"Only the first {detail_limit} of {len(vulnerable_ids)} advisories were detailed")
    after = subject_digest(target, exclude=[own_state])
    unchanged = before["sha256"] == after["sha256"]
    if not unchanged:
        limitations.append("The subject changed during the scan (its before and after hashes differ): something wrote to it while it was read, "
                           "so the findings may describe neither state")
    if not after["complete"]:
        limitations.append(f"The subject hash covers file names, sizes and times of the first {SUBJECT_FILE_LIMIT} files; files over "
                           f"{SUBJECT_CONTENT_LIMIT // (1024 * 1024)} MB are hashed by size and time only")
    subject_hash = {"before": before["sha256"], "after": after["sha256"], "unchanged": unchanged, "files": after["files"],
                    "contentHashed": after["contentHashed"], "complete": after["complete"], "method": SUBJECT_METHOD}
    return {"target": str(target), "startedAt": started, "summary": summary, "findings": detailed, "unknown": unknown[:500], "inventorySources": inventory["sources"][:200],
            "binaries": binaries["binaries"][:200], "binaryFindings": binaries["findings"][:500],
            "sources": {"osv": {"queried": answer["queried"], "errors": answer["errors"]}, "kev": {"count": kev.get("count"), "version": kev.get("version"), "stale": kev.get("stale")}, "epss": {"scored": len(epss)}},
            "cache": cache.stats(), "limitations": limitations, "subjectHash": subject_hash, "readOnly": unchanged}


DANGEROUS_IMPORTS = {"URLDownloadToFileA", "URLDownloadToFileW", "WinExec", "ShellExecuteA", "ShellExecuteW", "CreateRemoteThread", "WriteProcessMemory", "VirtualAllocEx",
                     "SetWindowsHookExA", "SetWindowsHookExW", "IsDebuggerPresent", "AdjustTokenPrivileges", "NtUnmapViewOfSection", "CryptEncrypt"}


def _binary_hardening(target: Path, limit: int = 60) -> dict:
    binaries, findings, stopped = [], [], 0
    files = [target] if target.is_file() else [p for p in _walk_binaries(target, limit + 1)]
    more, files = len(files) > limit, files[:limit]
    for file in files:
        if stopped >= MAX_STOPPED:
            findings.append({"kind": "unreadable", "path": str(file), "error": f"not looked at: {MAX_STOPPED} programs before it could not be read in time"})
            continue
        try:
            found = read_apart("rea_security", "program_protections", str(file), seconds=FILE_SECONDS)
        except (OSError, ValueError) as error:
            stopped += isinstance(error, ReadingStopped)
            found = {"findings": [{"kind": "unreadable", "path": str(file), "error": str(error)[:200]}]}
        binaries += found.get("binaries", [])
        findings += found["findings"]
    return {"binaries": binaries, "findings": findings, "more": more}


def program_protections(path: str) -> dict:
    """The protections one program is built with and what stands out in it. Runs in a reader process, away from the service."""
    from .rea_formats import FormatError, Mapped, cut_off, detect_format, parse_elf, parse_pe
    findings = []
    kind = detect_format(Path(path))["format"]
    if kind not in {"pe", "elf"}:
        return {"findings": []}
    with Mapped(Path(path)) as mapped:
        parsed = parse_pe(mapped) if kind == "pe" else parse_elf(mapped)
    if damage := cut_off(parsed):
        raise FormatError(f"the program is cut off ({damage})")
    missing = [name for name, value in parsed["mitigations"].items() if value is False and name in {"aslr", "dep", "nx", "pie", "relro", "controlFlowGuard", "stackCanary"}]
    if missing:
        findings.append({"kind": "missing-mitigations", "path": path, "missing": missing, "confidence": "observed", "note": "Header flags only; some toolchains omit flags while still hardened"})
    if kind == "pe":
        if not parsed["signature"]["authenticodePresent"]:
            findings.append({"kind": "unsigned", "path": path, "confidence": "observed"})
        hits = sorted({f.get("name") for lib in parsed["imports"] for f in lib["functions"] if f.get("name")} & DANGEROUS_IMPORTS)
        if hits:
            findings.append({"kind": "sensitive-imports", "path": path, "imports": hits, "confidence": "observed", "note": "Capability indicator, not malice"})
    for section in parsed["sections"]:
        if section["executable"] and section["writable"]:
            findings.append({"kind": "writable-executable-section", "path": path, "section": section["name"], "confidence": "observed"})
        if kind == "pe" and section["entropy"] and section["entropy"] > 7.2 and section["rawSize"] > 64 * 1024 and section["name"] not in {".rsrc"}:
            findings.append({"kind": "high-entropy-section", "path": path, "section": section["name"], "entropy": section["entropy"], "confidence": "derived", "note": "Packed or compressed data; not proof of packing"})
    return {"binaries": [{"path": path, "format": kind, "mitigations": parsed["mitigations"]}], "findings": findings}


def _walk_binaries(root: Path, limit: int):
    count = 0
    for directory, folders, files in os.walk(root, followlinks=False):
        folders[:] = sorted(f for f in folders if f not in SKIP_DIRECTORIES and not f.startswith("."))
        for name in sorted(files):
            if name.lower().endswith((".exe", ".dll", ".so", ".node", ".sys")) or "." not in name:
                path = Path(directory) / name
                try:
                    if path.stat().st_size < 64:
                        continue
                except OSError:
                    continue
                count += 1
                if count > limit:
                    return
                yield path
