"""Generate practice views for an observed, version-pinned application."""

from __future__ import annotations

import hashlib

from ....cua_adaptation import Adaptation
from ...manuals import render_chapter
from .learn import VARIANTS, draft, render


def prepare(capture, documentation):
    """Render the same baseline and empirical treatments as the study."""
    name = capture["name"]
    if (
        hashlib.sha256(documentation.encode()).hexdigest()
        != capture["identity"][name + ".doc"]
    ):
        raise ValueError("Reference changed during exploration")
    candidate = draft(capture)
    controls = capture["page"]["controls"]
    first = Adaptation.chapter(None, {"processName": name}, controls)
    return {
        "none": "",
        "first": render_chapter(
            first, {}, layer="computer-use", tool_metadata={}, source_version="1.1"
        ),
        **{v: render(candidate, v) for v in VARIANTS},
    }
