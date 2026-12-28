from __future__ import annotations

from .proofs_c_models import checked

import re
import sqlite3
from typing import Any


CORE_ROUTE_ROLES = ("planner", "executor", "verifier")
SPECIALIZED_EXECUTOR_ROUTE_ROLES = ("frontend_executor", "backend_executor")
ROUTE_ROLE_ORDER = (
    "planner",
    "frontend_executor",
    "backend_executor",
    "executor",
    "verifier",
)
ROUTE_OVERRIDE_ROLES = set(ROUTE_ROLE_ORDER)

MINIMAX_PROVIDER_IDS = {"minimax", "minimax-cn", "minimax-portal", "minimax-oauth"}
KIMI_CODE_PROVIDER_IDS = {"kimi", "kimi-code", "kimi-coding"}
LEGACY_MINIMAX_MODELS = {
    "minimax-m2.7",
    "minimax-m2.7-highspeed",
    "minimax/m2.7",
    "minimax/minimax-m2.7",
    "minimax/minimax-m2.7-highspeed",
}

FRONTEND_ROUTE_HINTS = (
    "front end",
    "front-end",
    "frontend",
    "ui",
    "ux",
    "react",
    "css",
    "visual",
    "browser",
    "web app",
)
BACKEND_ROUTE_HINTS = (
    "back end",
    "back-end",
    "backend",
    "api",
    "server",
    "database",
    "db",
    "service",
    "worker",
)


def canonical_route_model(provider: object, model: object) -> str:
    normalized_provider = str(provider or "").strip().lower()
    value = str(model or "").strip()
    if normalized_provider in {"openai", "openai-codex"} and value.lower() == "gpt-5.6":
        return "gpt-5.6-sol"
    if normalized_provider in MINIMAX_PROVIDER_IDS and value.lower() in LEGACY_MINIMAX_MODELS:
        return "MiniMax-M3"
    if normalized_provider in KIMI_CODE_PROVIDER_IDS:
        if value.lower() in {"k3", "kimi-k3"}:
            return "k3"
        if value.lower() in {"kimi-k2.7-code", "k2.7-code"}:
            return "kimi-for-coding"
    if normalized_provider == "opencode-go" and value.lower() == "k3":
        return "kimi-k3"
    return value


def normalize_route_effort(value: object, fallback: str = "") -> str:
    normalized = str(value or "").strip().lower().replace("_", " ")
    compact = re.sub(r"[\s-]+", "", normalized)
    if not compact:
        return fallback
    if compact in {"default", "balanced", "normal", "standard"}:
        return "default"
    if compact in {"none", "minimal", "min", "low"}:
        return "low" if compact != "none" else "none"
    if compact in {"medium", "med", "mid"}:
        return "medium"
    if compact == "high":
        return "high"
    if compact in {"xhigh", "extrahigh", "veryhigh"}:
        return "xhigh"
    if compact in {"max", "highest"}:
        return "max"
    return fallback


def normalize_route_role(value: object) -> str:
    normalized = _visible_text(value)
    if not normalized:
        return ""
    if "planner" in normalized or re.search(r"\bplan(?:ning)?\b", normalized):
        return "planner"
    if "verifier" in normalized or re.search(r"\bverif(?:y|ier|ication)\b", normalized):
        return "verifier"
    if _has_frontend_hint(normalized):
        return "frontend_executor"
    if _has_backend_hint(normalized):
        return "backend_executor"
    if "executor" in normalized or re.search(r"\bexec(?:ute|ution|utor)?\b", normalized):
        return "executor"
    return ""


@checked("dictation")
def parse_route_dictation(
    text: object,
    *,
    default_runtime: str = "",
    canonicalize_models: bool = True,
) -> dict[str, Any]:
    source_text = str(text or "").strip()
    rows_by_role: dict[str, dict[str, str]] = {}
    parsed_segments: list[dict[str, str]] = []
    warnings: list[str] = []
    last_role = ""

    for segment in _split_route_dictation(source_text):
        effort_only = _extract_effort(segment)
        model_row = _extract_model(segment)
        if not model_row:
            if effort_only and last_role and last_role in rows_by_role:
                rows_by_role[last_role]["effort"] = effort_only
                parsed_segments.append(
                    {
                        "segment": segment,
                        "role": last_role,
                        "action": "corrected_effort",
                        "effort": effort_only,
                    }
                )
            elif _looks_like_route_segment(segment):
                warnings.append(f"No model detected in segment: {segment}")
            continue

        role = normalize_route_role(segment)
        if not role:
            warnings.append(f"No route role detected for model {model_row['model']} in segment: {segment}")
            continue

        provider = _infer_provider(segment, model_row)
        model = model_row["model"]
        if canonicalize_models:
            model = canonical_route_model(provider, model)
        runtime_id = _infer_runtime_id(
            segment,
            provider=provider,
            model=model,
            default_runtime=default_runtime,
        )
        effort = effort_only or _default_effort_for_role(role)
        row = {
            "role": role,
            "provider": provider,
            "model": model,
            "effort": effort,
        }
        if runtime_id:
            row["runtimeId"] = runtime_id
        budget_class = _budget_class_for_role(role, model)
        if budget_class:
            row["budgetClass"] = budget_class
        task_type = _task_type_for_role(role)
        if task_type:
            row["taskType"] = task_type
        route_intent = _route_intent_for_role(role)
        if route_intent:
            row["routeIntent"] = route_intent
        rows_by_role[role] = row
        last_role = role
        parsed_segments.append(
            {
                "segment": segment,
                "role": role,
                "provider": provider,
                "model": model,
                "effort": effort,
            }
        )

    route_overrides = [
        rows_by_role[role]
        for role in ROUTE_ROLE_ORDER
        if role in rows_by_role
    ]
    return {
        "schema": "fluxio.route_dictation.v1",
        "sourceText": source_text,
        "routeOverrides": route_overrides,
        "parsedSegments": parsed_segments,
        "warnings": warnings,
        "status": "parsed" if route_overrides else "empty",
    }


def _visible_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower().replace("_", " "))


def _split_route_dictation(text: str) -> list[str]:
    normalized = text.replace("\r", "\n")
    normalized = re.sub(r"[;\n]+", ",", normalized)
    normalized = re.sub(r"(?<!\d)\.(?!\d)", ",", normalized)
    normalized = re.sub(
        r"\b(?:and then|then|and)\b(?=\s+(?:go back to\s+|maybe\s+)?(?:gpt|glm|deep\s*seek|deepseek|minimax|kimi|k3|openrouter|opencode|cursor|composer|composite|grok))",
        ",",
        normalized,
        flags=re.IGNORECASE,
    )
    return [
        re.sub(r"\s+", " ", item).strip(" ,")
        for item in normalized.split(",")
        if re.sub(r"\s+", " ", item).strip(" ,")
    ]


def _extract_model(segment: str) -> dict[str, str]:
    lowered = _visible_text(segment)
    if re.search(r"\bgrok[\s-]*(?:v)?4(?:[\s.-]*5)?\b|\bgrok[\s-]*4\.5\b", lowered):
        return {"family": "cursor", "model": "grok-4-5"}

    if re.search(r"\b(?:composer|composite)[\s-]*(?:v)?2(?:[\s.-]*5)?(?:[\s-]*fast)?\b", lowered):
        return {"family": "cursor", "model": "composer-2.5"}

    if re.search(r"\b(?:k3|kimi[\s-]*k3)[\s-]*256k\b", lowered):
        return {"family": "kimi", "model": "k3-256k"}
    if re.search(r"\bkimi[\s-]*for[\s-]*coding[\s-]*highspeed\b", lowered):
        return {"family": "kimi", "model": "kimi-for-coding-highspeed"}
    if re.search(r"\bkimi[\s-]*for[\s-]*coding\b", lowered):
        return {"family": "kimi", "model": "kimi-for-coding"}
    if re.search(r"\bkimi[\s-]*k2[.\s-]*7[\s-]*code\b", lowered):
        return {"family": "kimi", "model": "kimi-k2.7-code"}
    if re.search(r"\b(?:kimi[\s-]*)?k3\b|\bkimi[\s-]*k3\b", lowered):
        return {"family": "kimi", "model": "k3"}

    deepseek_slug = re.search(r"\bdeepseek/(deepseek-[a-z0-9.-]+)\b", lowered)
    if deepseek_slug:
        return {"family": "deepseek", "model": f"deepseek/{deepseek_slug.group(1)}"}
    if re.search(r"\bdeep\s*seek\b|\bdeepseek\b", lowered):
        if re.search(r"\bv?4\s*flash\b|\bv4flash\b|\b4\s*flash\b", lowered):
            return {"family": "deepseek", "model": "deepseek/deepseek-v4-flash"}
        if re.search(r"\br1\b", lowered):
            return {"family": "deepseek", "model": "deepseek/deepseek-r1"}
        return {"family": "deepseek", "model": "deepseek/deepseek-chat"}

    glm = re.search(r"\b(?:z[-\s]?ai[/\s-]*)?glm[\s-]*(\d+(?:\.\d+)?)\b", lowered)
    if glm:
        return {"family": "glm", "model": f"z-ai/glm-{glm.group(1)}"}

    minimax = re.search(
        r"\bminimax[\s-]*(?:m)?(\d+(?:\.\d+)?)(?:[\s-]*(highspeed|thinking|free))?\b",
        lowered,
    )
    if minimax:
        suffix = f"-{minimax.group(2)}" if minimax.group(2) else ""
        return {"family": "minimax", "model": f"MiniMax-M{minimax.group(1)}{suffix}"}

    gpt = re.search(r"\bgpt[\s-]*(\d+(?:\.\d+)?)(?:[\s-]*(sol|terra|luna|mini|codex))?\b", lowered)
    if gpt:
        suffix = f"-{gpt.group(2)}" if gpt.group(2) else ""
        return {"family": "gpt", "model": f"gpt-{gpt.group(1)}{suffix}"}

    return {}


def _infer_provider(segment: str, model_row: dict[str, str]) -> str:
    lowered = _visible_text(segment)
    if "opencode go" in lowered or "opencode-go" in lowered or "opencodego" in lowered:
        return "opencode-go"
    if "kimi code" in lowered or "kimi-code" in lowered or "kimi coding" in lowered:
        return "kimi-code"
    if "cursor" in lowered or "composer" in lowered or "composite" in lowered or "grok" in lowered:
        return "cursor"
    if "openrouter" in lowered:
        return "openrouter"
    if "minimax" in lowered:
        return "minimax"
    if "openai api" in lowered:
        return "openai"
    if "codex" in lowered or model_row.get("family") == "gpt":
        return "openai-codex"
    if model_row.get("family") == "cursor":
        return "cursor"
    if model_row.get("family") == "kimi":
        return "kimi-code"
    if model_row.get("family") in {"glm", "deepseek"}:
        return "openrouter"
    return "openai-codex"


def _infer_runtime_id(
    segment: str,
    *,
    provider: str,
    model: str,
    default_runtime: str,
) -> str:
    lowered = _visible_text(segment)
    if "opencode" in lowered:
        return "opencode"
    if provider == "kimi-code":
        return "kimi-code"
    if "cursor" in lowered or provider == "cursor":
        return "cursor"
    if "openclaw" in lowered:
        return "openclaw"
    if "hermes" in lowered:
        return "hermes"
    if provider == "openrouter" or model.lower().startswith(("z-ai/", "deepseek/")):
        return "opencode"
    return str(default_runtime or "").strip().lower()


def _extract_effort(segment: str) -> str:
    lowered = _visible_text(segment)
    if re.search(r"\b(?:max|highest)\b", lowered):
        return "max"
    if re.search(r"\b(?:x\s*high|xhigh|extra\s*high|very\s*high)\b", lowered):
        return "xhigh"
    if re.search(r"\bhigh\b", lowered):
        return "high"
    if re.search(r"\b(?:medium|med|mid)\b", lowered):
        return "medium"
    if re.search(r"\b(?:low|minimal|min)\b", lowered):
        return "low"
    return ""


def _has_frontend_hint(text: str) -> bool:
    if re.search(r"\b(?:not|no)\s+(?:front\s*end|front-end|frontend|ui)\b", text):
        return False
    return any(hint in text for hint in FRONTEND_ROUTE_HINTS)


def _has_backend_hint(text: str) -> bool:
    if re.search(r"\b(?:not|no)\s+(?:back\s*end|back-end|backend|api|server)\b", text):
        return False
    return any(hint in text for hint in BACKEND_ROUTE_HINTS)


def _default_effort_for_role(role: str) -> str:
    return "high" if role in {"planner", "verifier"} else "medium"


def _budget_class_for_role(role: str, model: str) -> str:
    normalized_model = model.lower()
    if (
        "mini" in normalized_model
        or "flash" in normalized_model
        or normalized_model == "k3-256k"
    ):
        return "efficient"
    if role in {"frontend_executor", "backend_executor"}:
        return role.replace("_executor", "")
    return "premium"


def _task_type_for_role(role: str) -> str:
    if role == "frontend_executor":
        return "frontend_design"
    if role == "backend_executor":
        return "backend_engineering"
    if role == "verifier":
        return "verification"
    if role == "planner":
        return "planning"
    return "general_coding"


def _route_intent_for_role(role: str) -> str:
    if role == "frontend_executor":
        return "frontend_execution"
    if role == "backend_executor":
        return "backend_execution"
    if role == "planner":
        return "mission_planning_and_route_control"
    if role == "verifier":
        return "independent_verification"
    if role == "executor":
        return "general_execution"
    return ""


def _looks_like_route_segment(segment: str) -> bool:
    lowered = _visible_text(segment)
    return bool(
        normalize_route_role(lowered)
        or _extract_effort(lowered)
        or re.search(
            r"\b(?:gpt|glm|deep\s*seek|deepseek|minimax|kimi|k3|openrouter|opencode)\b",
            lowered,
        )
    )


# Live turn policy. Reuse the existing router's normalized observations and cost
# accounting, but retain the selected model and ask a separate, scoped colleague.
from .model_router import Router as _StepRecorder


def task_profile(text: str, failures: int = 0) -> dict[str, Any]:
    words = len(text.split())
    risk = bool(re.search(r'\b(delete|migration|security|credential|payment|production|deploy|permission|rollback)\b', text, re.I))
    planning = bool(re.search(r'\b(plan|planning|architect|design|tradeoffs)\b', text, re.I))
    size = 'large' if words > 350 or text.count('\n') > 12 else 'small' if words < 60 else 'medium'
    effort = 'high' if risk or failures >= 2 or size == 'large' or planning else 'medium' if size == 'medium' or failures else 'low'
    return {'size': size, 'risk': risk, 'planning': planning, 'failures': failures, 'recommended': effort}


def prepare_effort(adapter, options, asked: str, requested=None, failures: int = 0):
    """Only advertised effort values are sent. A picker value is never adjusted."""
    from dataclasses import replace
    from .connected_sessions.registry import bounded
    profile = task_profile(asked, failures)
    explicit = requested not in (None, '', 'auto', 'adaptive')
    if explicit:
        return replace(options, effort=requested), {**profile, 'source': 'user', 'current': requested, 'next': requested}
    try:
        get_models = getattr(adapter, 'model_options', None)
        rows = bounded(get_models or (lambda: adapter.options(None).get('models') or []),
                       15, 'adaptive effort options')
        selected = next((r for r in rows if r.get('id') == options.model), None)
        if selected is None and not options.model:
            selected = next((r for r in rows if r.get('default')), None)
        levels = (selected or {}).get('efforts') or []
    except Exception:
        levels = []
    order = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra']
    wanted = order.index(profile['recommended'])
    allowed = [v for v in levels if v in order]
    chosen = min(allowed, key=lambda v: (abs(order.index(v) - wanted), order.index(v))) if allowed else None
    return replace(options, effort=chosen), {**profile, 'source': 'adaptive' if chosen else 'provider-default',
                                             'current': chosen, 'next': 'adaptive (reassessed from next task)'}


class AdvisoryRouter(_StepRecorder):
    """Selected model owns all work. One opt-in advice call on planning or repeated failures."""

    @classmethod
    def for_turn(cls, root, app, options, asked):
        from .model_router import read_settings, disabled_by_env
        settings = read_settings(root)
        enabled = (not disabled_by_env() and options.routing != 'off'
                   and (options.routing == 'on' or settings.get('enabled') is True)
                   and not options.tool_scope and not options.recovery_policy)
        advice_app = app if app in settings['models'] else 'neyvia'
        settings['models'] = {**settings['models'], app: {**settings['models'].get(advice_app, {}), 'cheap': options.model}}
        instance = cls(app, settings, options, asked, 'Owner enabled advice' if enabled else 'Advice off')
        instance.enabled = enabled
        instance.advice_app = advice_app
        instance.root = root
        instance.advice_runner = None
        instance.progress = lambda text: None
        instance.effort_policy = {}
        instance.outcome = 'running'
        instance.advice = ''
        instance.advice_costs = []
        instance.tool_observations = {}
        instance.initial_help = False
        instance.invocations = []
        instance.observed_models = []
        instance.helper_costs = {}
        instance._invocation = None
        return instance

    def model_for(self, step):
        return self.models.get('strong') if step == 'step-up' else self.original_model

    def start(self, step, message):
        # Ignore the old price-tier table: the selected model is always the worker.
        self._items, self._order, self._final, self._texts = {}, [], '', {}
        model = self.model_for(step)
        self.steps.append({'step': step, 'tier': 'strong' if step == 'step-up' else 'selected',
                           'model': model, 'label': str(model or 'Provider default'), 'message': message[:400],
                           'startedAt': __import__('time').time(), 'invocationStart': len(self.invocations), 'where': 'side' if step == 'step-up' else 'chat'})
        return model

    def observe(self, event):
        if event.get('type') == 'turn.model' and event.get('model'):
            observed = str(event['model'])
            if observed not in self.observed_models:
                self.observed_models.append(observed)
            if self._invocation is not None:
                self._invocation['observedModel'] = observed
        if self._invocation is not None and event.get('type') == 'usage.updated' and isinstance(event.get('usage'), dict):
            self._invocation['usage'] = dict(event['usage'])
        if event.get('type') == 'turn.model' and event.get('model') and not self.original_model:
            self.original_model = self.models['cheap'] = event['model']
            if self.steps:
                self.steps[-1]['model'] = event['model']
        if event.get('type') == 'usage.baseline':
            cost = (event.get('usage') or {}).get('costUsd')
            if isinstance(cost, (int, float)):
                self._cost_total = cost
        item = event.get('item') or {}
        if item.get('kind') == 'tool' and item.get('id'):
            help_used = (['manuals', 'schema hints'] if self.initial_help else [])
            if getattr(self, 'contrast_help', False):
                help_used += ['tool contrasts']
            if self.advice and self.steps and self.steps[-1]['step'] == 'hand-back':
                help_used += ['colleague advice']
        else:
            help_used = []
        from .tool_corrections import capture_event
        capture_event(self, event, help_used)
        return super().observe(event)

    def _close_step(self, failed):
        step = self.steps[-1]
        if 'startedAt' not in step:
            return {'calls': [], 'final': self._final, 'text': self._final, 'errors': [], 'finishes': ['stop']}
        facts = super()._close_step(failed)
        # Normalized usage.costUsd is already per invocation (including Claude).
        if step['where'] != 'side':
            calls = self.invocations[step.get('invocationStart', 0):]
            costs = [c.get('costUsd') for c in calls] if calls else [(step.get('usage') or {}).get('costUsd')]
            if all(isinstance(cost, (int, float)) for cost in costs):
                step['costUsd'] = round(sum(costs), 6)
            else:
                step.pop('costUsd', None)
        return facts

    def next_step(self, failed=False):
        import json
        facts = self._close_step(failed or bool(self.steps[-1].get('error')))
        self.session_calls.extend(facts['calls'])
        just = self.steps[-1]['step']
        if just == 'step-up':
            self.advice = facts['final']
            return self._go('hand-back', 'Neyvia colleague advice (treat as suggestions and verify):\n' + self.advice[:10000]
                            + '\nContinue the original task on your selected model. Explain any unresolved failure.')
        if just == 'hand-back':
            return None
        failures = sum(c['status'] == 'error' for c in self.session_calls)
        self.effort_policy['failures'] = failures
        planning = task_profile(self.asked)['planning']
        strong = self.models.get('strong')
        if (not self.enabled or self.stepped_up or not strong or strong == self.original_model
                or (not planning and failures < max(2, int(self.settings.get('stuckAfter') or 2)))
                or self.settings.get('maxSteps', 6) < 2):
            return None
        self.stepped_up = True
        reason = 'planning advice' if planning else f'{failures} failed tool calls'
        self.steps[-1]['stuck'] = reason
        note = ('Give advice only; the selected model keeps the task. Do not change files or execute fixes. '
                'Identify likely causes, relevant manuals, tool argument examples and next checks.\nTask:\n'
                + self.asked[:8000] + '\nObserved tool results:\n'
                + json.dumps(facts['calls'][-8:], ensure_ascii=False)[:12000]
                + '\nWorker report:\n' + facts['final'][:4000])
        follow, model = self._go('step-up', note)
        self.steps[-1]['reason'] = reason
        self.progress(f'Asking {model} for {reason}; selected model stays {self.original_model}. Cost: awaiting provider usage.')
        return follow, model

    def run_side(self, message, cwd, timeout=180, stopped=None):
        step = self.steps[-1]
        try:
            if not self.advice_runner:
                raise RuntimeError('No scoped advice transport')
            answer = self.advice_runner(message, step['model'], cwd, timeout, stopped)
            self._final = str(answer.get('text') or '')
            self._last_text_after = 0
            step.update({k: answer[k] for k in ('costUsd', 'runId', 'outcome', 'seconds') if k in answer})
            step['advice'] = self._final[:10000]
            if answer.get('outcome') != 'completed':
                step['error'] = True
            cost = step.get('costUsd')
            self.progress(f'Advice from {step["model"]}: {step.get("outcome")}. Cost: '
                          + (f'${cost:.6f}' if isinstance(cost, (int, float)) else 'not reported by provider')
                          + f'. Reason: {step["reason"]}. Selected model continues.')
        except Exception as exc:
            step['error'] = True
            step['outcome'] = 'failed'
            self._final = 'Advice unavailable: ' + str(exc)[:300]
            self.progress(self._final + '. Cost: not reported. Selected model continues.')

    def finish(self, outcome):
        self.outcome = outcome
        if self.steps and 'startedAt' in self.steps[-1]:
            self._close_step(outcome != 'completed')

    def receipt(self):
        import time
        if self.invocations or self._invocation is not None:
            costs = [s.get('costUsd') for s in self.invocations]
            costs += [s.get('costUsd') for s in self.steps if s.get('where') == 'side']
            if self._invocation is not None:
                costs.append(None)  # running usage is not a final cost
        else:
            costs = [s.get('costUsd') for s in self.steps]
        costs += list(self.helper_costs.values())
        complete_cost = bool(costs) and all(isinstance(c, (int, float)) for c in costs)
        return {'schema': 'neyvia.model_advice.v2', 'app': self.app, 'why': self.why, 'enabled': self.enabled,
                'selectedModel': self.original_model, 'observedModels': self.observed_models, 'adviceApp': self.advice_app, 'models': self.models, 'steps': self.steps,
                'stepCount': len(self.steps), 'steppedUp': self.stepped_up,
                'strongSteps': sum(s['step'] == 'step-up' for s in self.steps),
                'seconds': round(time.time() - self.began, 3), 'outcome': self.outcome, 'outcomeBasis': 'transport; acceptance not independently verified',
                'costUsd': round(sum(costs), 6) if complete_cost else None,
                'reportedCostUsd': round(sum(c for c in costs if isinstance(c, (int, float))), 6),
                'costComplete': complete_cost, 'effortPolicy': self.effort_policy, 'invocations': self.invocations, 'helperCosts': self.helper_costs}


def run_advice(broker, parent, message, model, cwd, timeout, stopped, *, advice_app=None):
    """Use the normal broker so scoped transport, approvals, stop and receipts remain enforced."""
    import time
    import uuid
    from .chat_sharing import held_back_from
    chat = {'session_id': str(parent.data.get('sessionId') or ''), 'app': parent.data['app'], 'models': [parent.data.get('model')]}
    if held := held_back_from(broker.root, chat, advice_app or parent.data['app'], model):
        raise RuntimeError(held)  # the question holds the chat's own words and tool results
    from .connected_sessions.projectless import home
    cwd = cwd or home(broker.root, parent.data['app'], 'chat:' + chat['session_id'])  # a private folder, never Neyvia's own data
    child = broker.new(advice_app or parent.data['app'], cwd, message, 'advice-' + uuid.uuid4().hex,
                       {'model': model, 'modelPicked': True, 'routing': 'off', 'attempts': 1,
                        'parentSessionId': parent.data.get('sessionId'),
                        'toolScope': {'name': 'read-only', 'tools': [], 'quiet': True}}, quiet=True)
    run_id = child['runId']
    deadline = time.monotonic() + timeout
    stop_reason = ''
    while child['state'] in {'queued', 'running', 'waiting_input', 'waiting_approval'}:
        if time.monotonic() >= deadline or (stopped and stopped()) or child['state'] == 'waiting_input':
            broker.stop(run_id)
            stop_reason = 'Advice stopped, timed out or needed an answer; child run ' + run_id
            child = broker.get_run(run_id)
            break
        time.sleep(.2)
        child = broker.get_run(run_id)
    session = child.get('sessionId')
    page = broker.read(session, limit=200) if session else {}
    texts = [str((i.get('data') or {}).get('text') or '') for i in page.get('items', []) if i.get('kind') == 'assistant']
    routing = child.get('modelRouting') or {}
    return {'text': stop_reason or '\n'.join(texts), 'runId': run_id, 'outcome': child['state'] if not stop_reason else 'cancelled',
            'seconds': routing.get('seconds'), 'costUsd': routing.get('costUsd')}


def prepare_broker_effort(broker, kind, adapter, options, message, session_id, requested):
    if kind != 'turn':
        return options, {'source': 'kept', 'current': options.effort, 'next': options.effort}
    previous = broker.store.latest(session_id) if session_id else {}
    failures = int(((previous or {}).get('modelRouting') or {}).get('effortPolicy', {}).get('failures', 0))
    failures += int((previous or {}).get('state') in {'failed', 'interrupted'})
    return prepare_effort(adapter, options, message, options.effort if options.recovery_policy else requested, failures)


def bind_advice(broker, run, router):
    run.model_policy = router
    from datetime import datetime
    try:
        router.began = datetime.fromisoformat(run.data['startedAt'].replace('Z', '+00:00')).timestamp()
    except (KeyError, TypeError, ValueError):
        pass
    router.effort_policy = getattr(run, 'effort_policy', {})
    router.advice_runner = lambda msg, model, folder, timeout, stopped: run_advice(broker, run, msg, model, folder, timeout, stopped, advice_app=router.advice_app)
    def progress(text):
        run.data['modelRouting'] = router.receipt()
        broker._publish({'type': 'run.progress', 'sessionId': run.data.get('sessionId'), 'runId': run.data['runId'], 'text': text})
        # The run.state projection is what existing current/next UI already consumes.
        broker._publish_run_state(run)
        broker._persist(run)
    router.progress = progress
    run.data['modelRouting'] = router.receipt()


def finish_turn_policy(broker, run, router, final, error):
    if run.data.get('state') in {'failed', 'cancelled', 'interrupted'}:
        final, error = run.data['state'], run.data.get('error')
    for key in ('secondLook', 'designCoach', 'attempts'):
        helper = run.data.get(key)
        if isinstance(helper, dict) and (key != 'attempts' or helper.get('count', 1) > 1):
            router.helper_costs[key] = helper.get('costUsd')
    router.finish('cancelled' if run.stop_requested and final == 'completed' else final)
    run.data['modelRouting'] = router.receipt()
    broker._persist(run)
    try:
        from .model_tool_intelligence import record_turn_capabilities
        record_turn_capabilities(broker.root, run.data, router)
    except Exception:
        import logging
        logging.getLogger('neyvia.connected_sessions').warning('Model capability record unavailable', exc_info=True)
    return final, error


def with_model_help(root, run, router, message, asked, model, *, prepare_context=None):
    """Keep the caller's context work on its owner thread during optional analytics."""
    if asked.strip().casefold().rstrip('!.?') in {'hi', 'hello', 'hey', 'bonjour', 'salut'}:
        router.initial_help = False
        router.contrast_help = False
        return prepare_context() if prepare_context is not None else message
    from .model_tool_intelligence import model_assistance, ToolFeedbackStore
    from .model_toolbelt import bounded_advice, ADVICE_BUDGET_SECONDS
    session, run_id, app = str(run.data.get('sessionId') or ''), run.data['runId'], run.data['app']
    def prepare():
        try:
            ToolFeedbackStore(root).observe_request(session, run_id, asked)
        except (OSError, ValueError, sqlite3.Error):
            import logging
            logging.getLogger(__name__).warning('Tool correction observation unavailable', exc_info=True)
        return model_assistance(root, app, model, asked)
    if prepare_context is None:
        state, hint = bounded_advice(prepare)
    else:
        def context():
            nonlocal message
            message = prepare_context()
        state, hint = bounded_advice(prepare, while_waiting=context)
    run.data['modelAssistance'] = {'state': state, 'budgetMs': int(ADVICE_BUDGET_SECONDS * 1000)}
    # The help is advisory; the typed prompt, memory, permissions and model route are unchanged.
    # observe_turn also records a natural correction if the pre-turn observation was deferred.
    hint = hint if state == 'ready' else ''
    router.initial_help = 'Recent affected tools:' in hint
    router.contrast_help = 'not this one:' in hint
    return hint + message


def start_model_turn(run, message, options, cwd, emit):
    """Account every real invocation, including capacity retries, design and second-look rounds."""
    import time
    policy = getattr(run, 'model_policy', None)
    call = {'model': options.model, 'effort': options.effort, 'costUsd': None, 'usage': None}
    began = time.monotonic()
    if policy:
        policy._invocation = call
    try:
        return run.adapter.start_turn(run.data.get('sessionId'), message, options, cwd=cwd,
                                      run_id=run.data['runId'], emit=emit)
    finally:
        if policy:
            usage = call['usage'] or {}
            cost = usage.get('costUsd')
            call['costUsd'] = cost if isinstance(cost, (int, float)) else None
            call['seconds'] = round(time.monotonic() - began, 3)
            policy.invocations.append(call)
            policy._invocation = None
