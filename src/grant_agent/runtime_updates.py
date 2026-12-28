from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

_CACHE_TTL_SECONDS = 1800.0
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

_HERMES_RELEASE_PATTERN = re.compile(r"^RELEASE_v(\d+)\.(\d+)\.(\d+)\.md$")


def _cached(name: str, builder) -> dict[str, Any]:
    now = time.monotonic()
    cached = _CACHE.get(name)
    # A failed lookup must be retried on the next scheduled backoff, even before a normal cache TTL.
    if cached and now - cached[0] < (_CACHE_TTL_SECONDS if cached[1].get("version") else 60):
        return dict(cached[1])
    payload = dict(builder())
    _CACHE[name] = (now, payload)
    return dict(payload)


def _get_json(url: str, timeout: float = 5.0) -> dict[str, Any] | list[Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "fluxio-control-room/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def normalize_openclaw_version(value: object) -> str:
    text = str(value or "").strip()
    match = re.search(r"(\d{4}\.\d{1,2}\.\d{1,2})", text)
    return match.group(1) if match else text


def normalize_hermes_version(value: object) -> str:
    text = str(value or "").strip()
    match = re.search(r"v(\d+\.\d+\.\d+)", text, flags=re.IGNORECASE)
    if match:
        return f"v{match.group(1)}"
    match = re.search(r"(?<!\d)(\d+\.\d+\.\d+)", text)
    if match:
        return f"v{match.group(1)}"
    return text


def compare_version_tokens(current: str, latest: str) -> int:
    current_tokens = _parse_version_tokens(current)
    latest_tokens = _parse_version_tokens(latest)
    result = (current_tokens > latest_tokens) - (current_tokens < latest_tokens)
    from .proofs_d_runtime import check
    check("d.runtime.version.order", {"current": current, "latest": latest}, result)
    return result


def compare_npm_versions(current: str, latest: str) -> int:
    """A final release sorts above its release candidates, even when the candidate ends in a number."""
    from .github_release_source import compare_versions
    order = compare_versions(current, latest)
    return order if order is not None else compare_version_tokens(current, latest)


def _parse_version_tokens(value: object) -> tuple[int, ...]:
    text = str(value or "").strip().lower()
    if not text:
        return ()
    if text.startswith("v"):
        text = text[1:]
    parts: list[int] = []
    for chunk in re.split(r"[^0-9]+", text):
        if chunk:
            parts.append(int(chunk))
    return tuple(parts)


def latest_openclaw_release() -> dict[str, Any]:
    def _builder() -> dict[str, Any]:
        try:
            payload = _get_json("https://registry.npmjs.org/openclaw/latest")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return {"version": "", "sourceUrl": "https://www.npmjs.com/package/openclaw"}
        version = normalize_openclaw_version(payload.get("version", ""))
        return {
            "version": version,
            "sourceUrl": "https://www.npmjs.com/package/openclaw",
        }

    return _cached("openclaw", _builder)


def latest_hermes_release() -> dict[str, Any]:
    def _builder() -> dict[str, Any]:
        source_url = "https://github.com/NousResearch/hermes-agent"
        try:
            payload = _get_json("https://api.github.com/repos/NousResearch/hermes-agent/contents/")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return {"version": "", "sourceUrl": source_url}

        release_names = []
        if isinstance(payload, list):
            for item in payload:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", "")).strip()
                match = _HERMES_RELEASE_PATTERN.match(name)
                if not match:
                    continue
                release_names.append(
                    (
                        tuple(int(part) for part in match.groups()),
                        name,
                    )
                )
        if not release_names:
            return {"version": "", "sourceUrl": source_url}
        release_names.sort()
        latest_name = release_names[-1][1]
        latest_version = latest_name.replace("RELEASE_", "").replace(".md", "")
        return {
            "version": latest_version,
            "sourceUrl": f"https://github.com/NousResearch/hermes-agent/blob/main/{latest_name}",
        }

    return _cached("hermes", _builder)


def latest_npm_release(package: str, *, channel: str = "latest") -> dict[str, Any]:
    """Resolve the selected npm dist-tag. Never substitute latest for a missing stable tag."""
    if channel not in {"latest", "stable"}:
        return {"version": "", "sourceUrl": ""}
    if not re.fullmatch(r"(?:@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*", package or ""):
        return {"version": "", "sourceUrl": ""}

    def _builder() -> dict[str, Any]:
        source_url = f"https://www.npmjs.com/package/{package}"
        try:
            payload = _get_json(f"https://registry.npmjs.org/{package}/{channel}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            return {"version": "", "sourceUrl": source_url}
        version = str(payload.get("version") or "").strip() if isinstance(payload, dict) else ""
        engines = payload.get("engines") if isinstance(payload, dict) else None
        node = str(engines.get("node") or "").strip() if isinstance(engines, dict) else ""
        return {"version": version, "sourceUrl": source_url, "nodeEngine": node}

    return _cached(f"npm:{package}" if channel == "latest" else f"npm:{package}:{channel}", _builder)


def latest_pypi_release(package: str) -> str:
    """The newest version of a Python tool, or "" while nobody can say."""
    def _builder() -> dict[str, Any]:
        try:
            payload = _get_json(f"https://pypi.org/pypi/{package}/json")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            payload = {}
        info = payload.get("info") if isinstance(payload, dict) else None
        return {"version": str(info.get("version") or "").strip() if isinstance(info, dict) else ""}

    return _cached(f"pypi:{package}", _builder)["version"]


def _version_tuple(text: str) -> tuple[int, int, int] | None:
    match = re.match(r"^v?(\d+)(?:\.(\d+|x|\*))?(?:\.(\d+|x|\*))?", text.strip())
    if not match:
        return None
    return tuple(int(part) if part and part.isdigit() else 0 for part in match.groups())  # type: ignore[return-value]


def node_engine_satisfied(engine: str, node_version: str) -> bool:
    """Whether ``node_version`` meets an npm ``engines.node`` range such as ``>=24.22.1 <25 || >=26.12.1``.

    Only comparators, ``^``, ``~`` and ``x`` ranges are read; anything else counts as satisfied so an
    unusual range never blocks an update by itself.
    """
    have = _version_tuple(node_version)
    if not engine.strip() or have is None:
        return True
    for alternative in engine.split("||"):
        parts = alternative.replace(">= ", ">=").replace("<= ", "<=").replace("> ", ">").replace("< ", "<").split()
        ok = True
        for part in parts or ["*"]:
            match = re.match(r"^(>=|<=|>|<|=|\^|~)?(.*)$", part)
            op, text = match.group(1) or "", match.group(2)
            if text in {"*", "x", ""}:
                continue
            want = _version_tuple(text)
            if want is None:
                return True
            if op == ">=": ok = have >= want
            elif op == ">": ok = have > want
            elif op == "<=": ok = have <= want
            elif op == "<": ok = have < want
            elif op == "^": ok = have >= want and have[0] == want[0]
            elif op == "~": ok = have >= want and have[:2] == want[:2]
            else:  # "22", "22.x" or "22.4.1": the parts given must match
                given = len(re.findall(r"\d+", text.split("-")[0]))
                ok = have[:given] == want[:given]
            if not ok:
                break
        if ok:
            return True
    return False


def latest_compatible_npm_version(package: str, installed: str, latest: str, node: str) -> str:
    """Choose a newer npm build the current Node can launch, bounded by the package's latest tag.

    Only used when latest declares a newer Node. Do not cross preview channels, downgrade,
    follow a nonstandard version string or infer compatibility from an unrecognized range.
    """
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", node):
        return ""

    def candidate_version(text):
        return re.fullmatch(r"(\d+\.\d+\.\d+)(?:-([a-z]+)\.(\d+)|-\d+)?", text)

    current, limit = candidate_version(installed), candidate_version(latest)
    if not current or not limit:
        return ""

    def find():
        from urllib.parse import quote

        try:
            listing = _get_json(f"https://registry.npmjs.org/{quote(package, safe='@')}", timeout=15)
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return {}
        versions = listing.get("versions") if isinstance(listing, dict) else None
        if not isinstance(versions, dict) or listing.get("name") != package:
            return {}
        best = installed
        for version, meta in versions.items():
            parsed = candidate_version(version)
            if not parsed or not isinstance(meta, dict) or meta.get("deprecated"):
                continue
            if meta.get("name") != package or meta.get("version") != version:
                continue
            if parsed[2] and (parsed[2] != current[2] or parsed[2] != limit[2]):
                continue
            if compare_npm_versions(version, best) <= 0 or compare_npm_versions(version, latest) >= 0:
                continue
            engines = meta.get("engines", {})
            if not isinstance(engines, dict):
                continue
            engine = engines.get("node", "")
            if not isinstance(engine, str):
                continue
            if engine and any(not part.strip() or any(
                not re.fullmatch(r"(?:>=?|<=?|=|\^|~)?v?(?:\d+|[x*])(?:\.(?:\d+|[x*])){0,2}", token)
                for token in part.split()) for part in engine.split("||")):
                continue
            if node_engine_satisfied(engine, node):
                best = version
        return {"version": best if best != installed else ""}

    return _cached(f"npm-compatible:{package}:{installed}:{latest}:{node}", find).get("version", "")


def latest_opencode_release() -> dict[str, Any]:
    def _builder() -> dict[str, Any]:
        try:
            payload = _get_json("https://registry.npmjs.org/opencode-ai/latest")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return {"version": "", "sourceUrl": "https://www.npmjs.com/package/opencode-ai"}
        version = str(payload.get("version") or "").strip()
        return {
            "version": version,
            "sourceUrl": "https://www.npmjs.com/package/opencode-ai",
        }

    return _cached("opencode", _builder)
