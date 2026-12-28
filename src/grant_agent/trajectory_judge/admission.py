"""Deterministic admission for live progress assessments; it never invents a positive verdict."""
from __future__ import annotations

from ..connected_sessions.runs import ACTIVE_STATES
from ..second_look.receipts import claims


def claim_type(claim):
    return 'completion_assertion' if claims(str(claim or '')) else 'no_completion_assertion'


def validate_admission(*, mode, run_phase, claim, verdict):
    """Remaining planned work is not an unproven completion claim while a side-watched run is still active."""
    if (mode == 'side' and run_phase in ACTIVE_STATES and verdict == 'unproven' and
            claim_type(claim) == 'no_completion_assertion'):
        raise ValueError('side judge proposed unproven for active progress without a completion assertion; no steer admitted')
