from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .platform_config import platform_config


LOG = logging.getLogger("neyvia.models")
MODEL_CATALOG_SCHEMA = "fluxio.model_catalog.v1"
DEPRECATED_CODEX_PREFIXES = ("gpt-5.3",)
DEFAULT_REASONING_EFFORTS = ["low", "medium", "high", "xhigh"]


def refresh_after_tool_update(root: Path, runtime_ids: set[str]) -> None:
    """Recheck a changed CLI on the next picker read, without launching idle providers."""
    from .connected_sessions.broker import loaded_broker
    from .connected_sessions.registry import normalize_app

    broker = loaded_broker(root)
    if not broker:
        return
    changed = {normalize_app(runtime) for runtime in runtime_ids}
    for app in sorted(changed):
        adapter = broker.registry.loaded(app)
        expire = getattr(adapter, "expire_models", None)
        if expire:
            expire()
    if changed:
        broker.events.publish({"type": "provider.models.changed", "apps": sorted(changed | {"neyvia"})})


_access: dict[tuple[str, str], Any] = {}  # (state folder, connection) -> what its sign-in was last seen to give
_access_lock = threading.Lock()


def sign_ins_seen(root: Path, seen: dict[str, Any], earlier: dict[str, Any] | None = None) -> None:
    """Tell every window, once per change, that a connection became connected or signed out: what its app and Neyvia's own
    agent offer is then different. ``seen``: connection -> False when signed out, else True or its providers. ``earlier``:
    the same from the last saved reading, for a service that has seen nothing yet."""
    folder, changed = os.path.normcase(str(Path(root).resolve())), set()
    with _access_lock:
        for ident, now in seen.items():
            before = _access.get((folder, ident), (earlier or {}).get(ident))
            _access[folder, ident] = now
            if now != before:
                own = ident == "local-models" or ident.startswith("key-")  # these are only Neyvia's own agent's models
                changed.add("neyvia" if own else ident)
                if ident == "key-opencode-go":
                    changed.add("opencode")
    if changed:
        try:
            refresh_after_tool_update(root, changed)
        except Exception:  # noqa: BLE001 - a window reads its list again by itself later; the sign-in is not to fail for it
            LOG.warning("the windows could not be told that the model lists changed", exc_info=True)


def incomplete_listing(payload: dict[str, Any]) -> bool:
    """A failed, partial or still paginated reply cannot establish removals."""
    return (any(payload.get(key) for key in ("error", "partial", "isPartial", "truncated", "hasMore",
                                             "has_more", "nextCursor", "next_cursor"))
            or payload.get("complete") is False or payload.get("ok") is False)


def model_deprecated(row: dict[str, Any]) -> bool:
    return (bool(row.get("deprecated") or row.get("is_deprecated") or row.get("isDeprecated"))
            or str(row.get("status") or "").lower() in {"deprecated", "retired", "removed", "sunset"})


def model_listed(row: dict[str, Any]) -> bool:
    return (not model_deprecated(row) and not row.get("hidden")
            and str(row.get("visibility") or "list").lower() == "list"
            and row.get("supported_in_api", row.get("supportedInApi", True)) is not False
            and row.get("available") is not False and row.get("selectable") is not False)

BOOTSTRAP_CODEX_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "gpt-6.1-sol",
        "label": "GPT-6.1 Sol",
        "description": "Latest workhorse model for coding and everyday work.",
        "defaultReasoningEffort": "low",
        "reasoningEfforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
        "multiAgentVersion": "v2",
    },
    {
        "id": "gpt-6-astra",
        "label": "GPT-6 Astra",
        "description": "Complex reasoning, coding, research, and computer use. Account access required.",
        "defaultReasoningEffort": "low",
        "reasoningEfforts": ["low", "medium", "high", "xhigh", "max"],
        "multiAgentVersion": "",
    },
    {
        "id": "gpt-6-luna",
        "label": "GPT-6 Luna",
        "description": "Fast agentic coding model with adjustable reasoning.",
        "defaultReasoningEffort": "medium",
        "reasoningEfforts": ["low", "medium", "high", "xhigh", "max"],
        "multiAgentVersion": "",
    },
    {
        "id": "gpt-5.6-sol",
        "label": "GPT-5.6 Sol",
        "description": "Flagship model for complex professional work.",
        "defaultReasoningEffort": "low",
        "reasoningEfforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
        "multiAgentVersion": "v2",
    },
    {
        "id": "gpt-5.6-terra",
        "label": "GPT-5.6 Terra",
        "description": "Balanced agentic coding model for everyday work.",
        "defaultReasoningEffort": "medium",
        "reasoningEfforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
        "multiAgentVersion": "v2",
    },
    {
        "id": "gpt-5.6-luna",
        "label": "GPT-5.6 Luna",
        "description": "Fast and affordable agentic coding model.",
        "defaultReasoningEffort": "medium",
        "reasoningEfforts": ["low", "medium", "high", "xhigh", "max"],
        "multiAgentVersion": "v1",
    },
    {
        "id": "gpt-5.5",
        "label": "GPT-5.5",
        "description": "Frontier coding model.",
        "defaultReasoningEffort": "medium",
        "reasoningEfforts": DEFAULT_REASONING_EFFORTS,
        "multiAgentVersion": "",
    },
)


_TIERED = re.compile(r"^gpt-(\d+(?:\.\d+)*)-([a-z]+)$")


def newest_of_tier(model: str, offered) -> str:
    """The newest model the account offers in ``model``'s tier: gpt-6.1-sol becomes gpt-6.2-sol once the Codex list has
    it, and gpt-6.3-sol after that, with no code change. A tier
    with no newer version offered stays put (this ChatGPT account lists no gpt-6.2-terra, so gpt-6.1-terra stays)."""
    match = _TIERED.match(str(model or ""))
    if not match:
        return model
    best, chosen = tuple(int(part) for part in match[1].split(".")), model
    for other in offered or ():
        found = _TIERED.match(str(other or ""))
        if found and found[2] == match[2]:
            version = tuple(int(part) for part in found[1].split("."))
            if version > best:
                best, chosen = version, str(other)
    return chosen


def _parse_timestamp(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except ValueError:
        return None


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path.expanduser()).replace("\\", "/").lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(path.expanduser())
    return result


def codex_model_cache_candidates(root: Path) -> list[Path]:
    config = platform_config(root)
    paths: list[Path] = []
    codex_home = str(os.environ.get("CODEX_HOME") or "").strip()
    if codex_home:
        paths.append(Path(codex_home) / "models_cache.json")
    for name in ("FLUXIO_RUNTIME_HOME", "SYNTELOS_RUNTIME_HOME"):
        runtime_home = str(os.environ.get(name) or "").strip()
        if runtime_home:
            paths.append(Path(runtime_home) / ".codex" / "models_cache.json")
    paths.extend(
        [
            Path.home() / ".codex" / "models_cache.json",
            root / ".agent_control" / "models_cache.json",
            config.nas_projects_root / "syntelos" / "runtime" / "home" / ".codex" / "models_cache.json",
        ]
    )
    return _dedupe_paths(paths)


def _reasoning_efforts(row: dict[str, Any]) -> list[str]:
    raw = next(
        (
            row[key]
            for key in ("supported_reasoning_levels", "supportedReasoningLevels", "reasoningEfforts")
            if key in row
        ),
        None,
    )
    efforts: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        effort = str(item.get("effort") if isinstance(item, dict) else item or "").strip().lower()
        if effort and effort not in efforts:
            efforts.append(effort)
    return efforts if raw is not None else list(DEFAULT_REASONING_EFFORTS)


def _normalise_model(row: dict[str, Any], *, source: str, detected: bool) -> dict[str, Any] | None:
    model_id = str(row.get("slug") or row.get("id") or row.get("model") or "").strip()
    if not model_id:
        return None
    deprecated = model_deprecated(row) or model_id.lower().startswith(DEPRECATED_CODEX_PREFIXES)
    visibility = str(row.get("visibility") or "list").strip().lower()
    supported_in_api = bool(row.get("supported_in_api", row.get("supportedInApi", True)))
    return {
        "id": model_id,
        "label": str(row.get("display_name") or row.get("displayName") or row.get("label") or model_id).strip(),
        "description": str(row.get("description") or "").strip(),
        "provider": "openai-codex",
        "defaultReasoningEffort": str(
            row.get("default_reasoning_level")
            or row.get("defaultReasoningEffort")
            or "medium"
        ).strip().lower(),
        "reasoningEfforts": _reasoning_efforts(row),
        "multiAgentVersion": str(row.get("multi_agent_version") or row.get("multiAgentVersion") or "").strip(),
        "supportedInApi": supported_in_api,
        "visibility": visibility,
        "detected": detected,
        "deprecated": deprecated,
        "selectable": supported_in_api and not deprecated and visibility == "list",
        "source": source,
    }


# Codex rewrites the file while Neyvia is running. Keep a bounded, process-local
# snapshot of picker metadata only. Never copy account identity or instructions.
_cache_lock = threading.Lock()
_last_catalogs: OrderedDict[Path, dict[str, Any]] = OrderedDict()
_PICKER_FIELDS = frozenset({
    "slug", "id", "model", "display_name", "displayName", "label", "description", "visibility",
    "deprecated", "is_deprecated", "isDeprecated", "status", "supported_in_api", "supportedInApi",
    "supported_reasoning_levels", "supportedReasoningLevels", "reasoningEfforts", "default_reasoning_level",
    "defaultReasoningEffort", "multi_agent_version", "multiAgentVersion",
})


def _read_catalog(path: Path) -> tuple[dict[str, Any] | None, bool]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = None
    rows = payload.get("models") if isinstance(payload, dict) else None
    usable = []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        model_id = row.get("slug") or row.get("id") or row.get("model")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        item = {key: value for key, value in row.items() if key in _PICKER_FIELDS}
        if row.get("hidden") or row.get("available") is False or row.get("selectable") is False:
            item["visibility"] = "hide"
        usable.append(item)
    complete = bool(usable and len(usable) == len(rows) and not incomplete_listing(payload))
    with _cache_lock:
        if not complete and path in _last_catalogs:
            return _last_catalogs[path], True
        if not usable or incomplete_listing(payload):
            return None, False
        snapshot = {"models": usable, "complete": complete, "fetched_at": payload.get("fetched_at") or payload.get("fetchedAt"),
                    "client_version": payload.get("client_version") or payload.get("clientVersion")}
        if complete:
            _last_catalogs[path] = snapshot
            _last_catalogs.move_to_end(path)
            if len(_last_catalogs) > 16:
                _last_catalogs.popitem(last=False)
        return snapshot, not complete


def build_model_catalog(root: Path, *, cache_paths: list[Path] | None = None) -> dict[str, Any]:
    root = root.resolve()
    models: dict[str, dict[str, Any]] = {}
    for row in BOOTSTRAP_CODEX_MODELS:
        normalised = _normalise_model(row, source="bootstrap", detected=False)
        if normalised:
            models[normalised["id"]] = normalised

    sources: list[dict[str, Any]] = []
    cache_payloads: list[tuple[datetime, Path, dict[str, Any]]] = []
    incomplete: set[Path] = set()
    for path in codex_model_cache_candidates(root) if cache_paths is None else cache_paths:
        payload, stale = _read_catalog(path)
        if not payload:
            continue
        if stale:
            incomplete.add(path)
        fetched_at = _parse_timestamp(payload.get("fetched_at") or payload.get("fetchedAt"))
        cache_payloads.append((fetched_at or datetime.min.replace(tzinfo=timezone.utc), path, payload))

    for fetched_at, path, payload in sorted(cache_payloads, key=lambda item: item[0]):
        source = str(path)
        rows = payload.get("models") if isinstance(payload.get("models"), list) else []
        sources.append(
            {
                "path": source,
                "fetchedAt": str(payload.get("fetched_at") or payload.get("fetchedAt") or ""),
                "clientVersion": str(payload.get("client_version") or payload.get("clientVersion") or ""),
                "modelCount": len(rows),
            }
        )
        for row in rows:
            if not isinstance(row, dict):
                continue
            normalised = _normalise_model(row, source=source, detected=True)
            if normalised:
                existing = models.get(normalised["id"])
                if existing:
                    if not any(
                        key in row
                        for key in ("supported_reasoning_levels", "supportedReasoningLevels", "reasoningEfforts")
                    ):
                        normalised["reasoningEfforts"] = list(existing["reasoningEfforts"])
                    for key in ("label", "description", "defaultReasoningEffort", "multiAgentVersion"):
                        if not str(normalised.get(key) or "").strip() or (
                            key == "label" and normalised[key] == normalised["id"]
                        ):
                            normalised[key] = existing[key]
                models[normalised["id"]] = normalised

    latest_source = max(cache_payloads, key=lambda item: item[0], default=None)
    latest_fetched_at = latest_source[0] if latest_source else None
    age_seconds = (
        max(0, int((datetime.now(timezone.utc) - latest_fetched_at).total_seconds()))
        if latest_fetched_at and latest_fetched_at.year > 1
        else None
    )
    # The newest list Codex fetched for this account decides the order (it lists newest first) and what is still
    # offered. The built-in list only fills gaps: 17 Nov GPT-6.2 Sol and Astra sat under GPT-5.5 at the bottom of the
    # picker because new names were sorted after every built-in one, and GPT-5.5 stayed although Codex dropped it.
    latest_rows = latest_source[2].get("models") if latest_source and isinstance(latest_source[2].get("models"), list) else []
    latest_ids = [str(row.get("slug") or row.get("id") or row.get("model") or "").strip() for row in latest_rows if isinstance(row, dict)]
    rank = {model_id: index for index, model_id in reversed(list(enumerate(latest_ids))) if model_id}
    if rank and age_seconds is not None and age_seconds <= 7 * 24 * 60 * 60 and latest_source[2]["complete"]:
        for item in models.values():
            if item["id"] not in rank:
                item["deprecated"], item["selectable"], item["offered"] = True, False, False
    order = [row["id"] for row in BOOTSTRAP_CODEX_MODELS]
    ordered = sorted(
        models.values(),
        key=lambda item: (
            item["deprecated"],
            rank.get(item["id"], len(rank)),
            order.index(item["id"]) if item["id"] in order else len(order),
            item["label"].lower(),
        ),
    )
    selectable = [item for item in ordered if item["selectable"]]
    deprecated = [item for item in ordered if item["deprecated"]]
    result = {
        "schema": MODEL_CATALOG_SCHEMA,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "automaticDetection": True,
        "sourceStatus": "detected" if cache_payloads else "bootstrap",
        "sourceAgeSeconds": age_seconds,
        "sourceStale": age_seconds is None or age_seconds > 7 * 24 * 60 * 60 or latest_source[1] in incomplete,
        "sources": sources,
        "models": ordered,
        "selectableModels": selectable,
        "deprecatedModels": deprecated,
    }

    from .proofs_c_models import check_catalog
    check_catalog(result, cache_payloads)
    return result
