# voice_reply

Spoken replies for Talk mode (plan 40 idea 60): the agent's answer read aloud by a local voice.

- **Public API:** `VoiceReplyError`, `available`, `enabled`, `for_status`, `record_round`, `serve_http`, `speak`, `spoken_form`, `why_not`.
- **Manual:** [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track2.voice-reply-local`.
- **Dependencies:** [backend.neyvia_prompt_dictation](../backend.neyvia_prompt_dictation/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / mission-timeline.
- **Files:** [src/grant_agent/voice_reply.py](../../src/grant_agent/voice_reply.py).
