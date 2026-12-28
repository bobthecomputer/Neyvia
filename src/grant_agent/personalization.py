"""Operator-edited workspace preferences for future Neyvia conversations.

Preferences shape presentation and design judgment. They are never an execution
policy, a verified observation, or permission to act outside a task's scope.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .durability import append_jsonl_durable, atomic_write_json
from .harness_jobs import _exclusive_job_lock
from .state_recovery import read_saved


SCHEMA = "neyvia.personalization.v1"
FIELDS = ("workingStyle", "visualDirection", "visualAvoid")
MAX_FIELD_CHARS = 1200


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class PersonalizationStore:
    """One local workspace profile, edited only by an authenticated operator."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.base = self.root / ".agent_control" / "personalization"
        self.path = self.base / "profile.json"
        self.events_path = self.base / "profile.events.jsonl"
        self.base.mkdir(parents=True, exist_ok=True)
        with _exclusive_job_lock(self.path):
            if not self.path.exists():
                self._write(self._empty())

    @staticmethod
    def _empty() -> dict:
        return {"schema": SCHEMA, "revision": 0,
            "preferences": {key: "" for key in FIELDS},
            "updatedAt": None, "updatedBy": None}

    @staticmethod
    def _sealed(state: dict) -> dict:
        state["integritySha256"] = _digest({key: value for key, value in state.items()
            if key != "integritySha256"})
        return state

    def _write(self, state: dict) -> None:
        atomic_write_json(self.path, self._sealed(state))

    def _read(self) -> dict:
        try:
            state = read_saved(self.path, self.root, "What you told Neyvia about how you like to work could not be read, so it starts empty. "
                               "Fill it in again.", instead=self._sealed(self._empty()))
        except OSError as exc:
            raise ValueError("Personalization profile is unavailable or corrupt") from exc
        if (not isinstance(state, dict) or state.get("schema") != SCHEMA
                or state.get("integritySha256") != _digest({key: value for key, value in state.items()
                    if key != "integritySha256"})):
            raise ValueError("Personalization profile integrity mismatch")
        preferences = state.get("preferences")
        if not isinstance(preferences, dict) or set(preferences) != set(FIELDS):
            raise ValueError("Personalization profile fields are invalid")
        return state

    def snapshot(self) -> dict:
        return copy.deepcopy(self._read())

    def update(self, preferences: dict, *, expected_revision: int, operator_identity: str) -> dict:
        if not isinstance(operator_identity, str) or not operator_identity.strip():
            raise PermissionError("An authenticated operator must edit personalization")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("A profile revision is required")
        if not isinstance(preferences, dict) or not preferences or set(preferences) - set(FIELDS):
            raise ValueError("Choose one or more supported preference fields")
        normalized = {}
        for key, value in preferences.items():
            if not isinstance(value, str) or len(value) > MAX_FIELD_CHARS:
                raise ValueError(f"{key} must be text of at most {MAX_FIELD_CHARS} characters")
            normalized[key] = value.strip()
        with _exclusive_job_lock(self.path):
            state = self._read()
            if state["revision"] != expected_revision:
                raise ValueError("Preferences changed; reload before saving")
            state["preferences"].update(normalized)
            state["revision"] += 1
            state["updatedAt"] = _now()
            state["updatedBy"] = operator_identity.strip()
            self._write(state)
            append_jsonl_durable(self.events_path, {
                "schema": SCHEMA + ".event", "revision": state["revision"],
                "changedFields": sorted(normalized), "updatedAt": state["updatedAt"],
                "updatedBy": state["updatedBy"], "stateSha256": state["integritySha256"],
            })
        return copy.deepcopy(state)

    def prompt_packet(self) -> dict:
        state = self.snapshot()
        return {"schema": SCHEMA, "revision": state["revision"],
            "preferences": {key: value for key, value in state["preferences"].items() if value},
            "source": "authenticated_operator_workspace_profile",
            "updatedAt": state["updatedAt"], "integritySha256": state["integritySha256"],
            "authorityGranted": False,
            "boundary": "Subjective preferences only; current task instructions and action permissions take precedence."}


__all__ = ["PersonalizationStore", "SCHEMA", "FIELDS"]
