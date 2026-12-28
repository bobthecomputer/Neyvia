# model_routing

Only advertised effort values are sent. A picker value is never adjusted.

- **Public API:** `AdvisoryRouter`, `bind_advice`, `canonical_route_model`, `finish_turn_policy`, `normalize_route_effort`, `normalize_route_role`, `parse_route_dictation`, `prepare_broker_effort`, `prepare_effort`, `run_advice`, `start_model_turn`, `task_profile`, `with_model_help`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `model-routing.adaptive-effort`, `model-routing.opt-in-advice`, `model-routing.selected-kept`, `model-routing.visible-cost`, `proofs-c.models.dictation`, `runtime-provider.advice-boundary`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.projectless](../backend.connected_sessions.projectless/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.model_router](../backend.model_router/README.md), [backend.model_tool_intelligence](../backend.model_tool_intelligence/README.md), [backend.model_toolbelt](../backend.model_toolbelt/README.md), [backend.proofs_c_models](../backend.proofs_c_models/README.md), [backend.tool_corrections](../backend.tool_corrections/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/model_routing.py](../../src/grant_agent/model_routing.py).
