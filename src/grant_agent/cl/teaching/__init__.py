"""Opt-in first encounters with small, offline terminals, scoped to one CL host."""

from .gate import encounter
from .library import Guide, restore
from .surface import Surface, capture

__all__ = ["Surface", "capture", "encounter", "Guide", "restore"]
