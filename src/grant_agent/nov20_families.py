"""One registration point for the tool families added on 20 Nov, so neyvia_workspace_tools.py names them once.

Each owner module keeps its own DEFINITIONS (name, description, properties, required), MUTABILITY (name -> class) and
``call(service, name, args)``; this file only joins them and routes a call to its owner. The modules are imported
lazily for calls, eagerly only for their small definition tables.
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

OWNERS = ("gemini_google", "model_toolbelt", "morning_brief", "card_sense", "roblox_studio", "roblox_run", "engine_scene", "antigravity_acp",
          "app_desks")

DEFINITIONS: list[tuple] = []
MUTABILITY: dict[str, str] = {}
_ROUTE: dict[str, str] = {}
for _owner in OWNERS:
    _module = import_module("." + _owner, __package__)
    DEFINITIONS.extend(_module.DEFINITIONS)
    MUTABILITY.update(_module.MUTABILITY)
    _ROUTE.update({row[0]: _owner for row in _module.DEFINITIONS})


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return import_module("." + _ROUTE[name], __package__).call(service, name, args or {})
