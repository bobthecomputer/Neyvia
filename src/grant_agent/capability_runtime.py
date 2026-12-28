"""Permission, preview, and performance runtime for capability plans."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, TypeVar

from .capability_contracts import (
    CAPABILITY_RUN_SCHEMA,
    PermissionDecision,
    PreviewEvent,
    TELEMETRY_RECEIPT_SCHEMA,
    canonical_hash,
    normalized_strings,
    utc_now,
)
from .proofs_a_capabilities import checked_action, check_run_record


T = TypeVar("T")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def process_memory_bytes() -> int | None:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                handle,
                ctypes.byref(counters),
                counters.cb,
            )
            if ok:
                return int(counters.WorkingSetSize)
        except Exception:
            return None
        return None
    try:
        import resource

        maximum_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return maximum_rss if os.uname().sysname == "Darwin" else maximum_rss * 1024
    except Exception:
        return None


class CapabilityPermissionEngine:
    """Translate profile permission modes into explicit per-action decisions."""

    READ_PERMISSIONS = frozenset(
        {"context.read", "artifact.read", "workspace.read", "network.read"}
    )
    LOCAL_MUTATIONS = frozenset(
        {"artifact.write", "workspace.write", "process.execute"}
    )
    HIGH_RISK = frozenset(
        {
            "secret.use",
            "network.write",
            "external.side_effect",
            "compute.spend",
            "device.control",
            "security.assess",
            "tool.manage",
            "destructive",
        }
    )
    MODE_ALIASES = {
        "strict": "always_ask",
        "tiered": "workspace_safe",
        "hands_free": "autonomous_scoped",
        "guided": "always_ask",
        "default": "workspace_safe",
    }

    def normalize_mode(self, mode: object) -> str:
        normalized = str(mode or "workspace_safe").strip().lower()
        return self.MODE_ALIASES.get(normalized, normalized)

    def decide(
        self,
        permissions: list[str] | tuple[str, ...],
        *,
        mode: str = "workspace_safe",
        approved_permissions: list[str] | tuple[str, ...] | None = None,
        workspace_scoped: bool = True,
    ) -> list[PermissionDecision]:
        normalized_mode = self.normalize_mode(mode)
        approved = {
            item.lower()
            for item in normalized_strings(approved_permissions)
        }
        decisions: list[PermissionDecision] = []
        for raw_permission in normalized_strings(permissions):
            permission = raw_permission.lower()
            if permission in approved:
                decisions.append(
                    PermissionDecision(
                        permission=permission,
                        status="allowed",
                        reason="The user explicitly approved this permission for the run.",
                    )
                )
                continue
            if permission in self.READ_PERMISSIONS:
                decisions.append(
                    PermissionDecision(
                        permission=permission,
                        status="allowed",
                        reason="Read-only context is allowed by the selected permission mode.",
                    )
                )
                continue
            if normalized_mode == "review_only":
                decisions.append(
                    PermissionDecision(
                        permission=permission,
                        status="denied",
                        reason="Review-only mode forbids mutations and execution.",
                    )
                )
                continue
            if permission in self.HIGH_RISK:
                decisions.append(
                    PermissionDecision(
                        permission=permission,
                        status="approval_required",
                        reason="Sensitive, external, paid, or destructive work requires approval.",
                        requires_approval=True,
                    )
                )
                continue
            if permission in self.LOCAL_MUTATIONS:
                if normalized_mode == "always_ask":
                    decisions.append(
                        PermissionDecision(
                            permission=permission,
                            status="approval_required",
                            reason="Always-ask mode requires approval for local changes and execution.",
                            requires_approval=True,
                        )
                    )
                elif not workspace_scoped:
                    decisions.append(
                        PermissionDecision(
                            permission=permission,
                            status="approval_required",
                            reason="The requested action is outside the selected workspace scope.",
                            requires_approval=True,
                        )
                    )
                else:
                    decisions.append(
                        PermissionDecision(
                            permission=permission,
                            status="allowed",
                            reason="The action is scoped to the selected workspace.",
                        )
                    )
                continue
            decisions.append(
                PermissionDecision(
                    permission=permission,
                    status="approval_required",
                    reason="The permission is not covered by a low-risk automatic policy.",
                    requires_approval=True,
                )
            )
        from .proofs_a_capabilities import check_permissions
        check_permissions(self, permissions, mode, approved_permissions, workspace_scoped, decisions)
        return decisions

    def summarize(self, decisions: list[PermissionDecision]) -> dict[str, Any]:
        rows = [item.as_dict() for item in decisions]
        return {
            "modeledPermissions": rows,
            "allowed": [item.permission for item in decisions if item.status == "allowed"],
            "approvalRequired": [
                item.permission
                for item in decisions
                if item.status == "approval_required"
            ],
            "denied": [item.permission for item in decisions if item.status == "denied"],
            "canStart": not any(item.status == "denied" for item in decisions),
            "canRunWithoutApproval": not any(
                item.status != "allowed" for item in decisions
            ),
        }


class CapabilityTelemetryStore:
    """Append-only operation receipts with duration and process memory deltas."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.path = (
            self.root
            / ".agent_control"
            / "mission_artifacts"
            / "capability_os"
            / "telemetry.jsonl"
        )
        self._lock = threading.Lock()

    def record(
        self,
        operation: str,
        *,
        duration_ms: float,
        ok: bool,
        started_memory_bytes: int | None = None,
        finished_memory_bytes: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        receipt = {
            "schema": TELEMETRY_RECEIPT_SCHEMA,
            "receiptId": f"telemetry_{uuid.uuid4().hex}",
            "operation": str(operation or "operation"),
            "ok": bool(ok),
            "durationMs": round(float(duration_ms), 3),
            "startedMemoryBytes": started_memory_bytes,
            "finishedMemoryBytes": finished_memory_bytes,
            "memoryDeltaBytes": (
                None
                if started_memory_bytes is None or finished_memory_bytes is None
                else finished_memory_bytes - started_memory_bytes
            ),
            "metadata": dict(metadata or {}),
            "recordedAt": utc_now(),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(receipt, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return receipt

    def measure(
        self,
        operation: str,
        handler: Callable[[], T],
        *,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[T, dict[str, Any]]:
        started_memory = process_memory_bytes()
        started = time.perf_counter()
        ok = False
        try:
            result = handler()
            ok = True
            return result, self.record(
                operation,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                ok=True,
                started_memory_bytes=started_memory,
                finished_memory_bytes=process_memory_bytes(),
                metadata=metadata,
            )
        except Exception:
            self.record(
                operation,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                ok=ok,
                started_memory_bytes=started_memory,
                finished_memory_bytes=process_memory_bytes(),
                metadata=metadata,
            )
            raise

    def recent(self, limit: int = 40) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 500))
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").rstrip("\n").split("\n")
        except OSError:
            return []
        for line in lines[-bounded:]:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                rows.append(payload)
        return rows


class CapabilityRunStore:
    """Durable plan/live/result preview lifecycle used by workers and the UI."""

    TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.directory = (
            self.root
            / ".agent_control"
            / "mission_artifacts"
            / "capability_os"
            / "runs"
        )
        self._lock = threading.RLock()

    def _path(self, run_id: str) -> Path:
        normalized = str(run_id or "").strip()
        if not normalized or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in normalized):
            raise ValueError("Invalid runId")
        return self.directory / f"{normalized}.json"

    @checked_action(check_run_record)
    def create(
        self,
        plan: dict[str, Any],
        *,
        permission_summary: dict[str, Any],
    ) -> dict[str, Any]:
        plan_id = str(plan.get("planId") or "").strip()
        if not plan_id:
            raise ValueError("planId is required")
        run_id = f"caprun_{uuid.uuid4().hex[:20]}"
        plan_event = PreviewEvent(
            run_id=run_id,
            phase="plan",
            kind="execution_plan",
            summary=str(plan.get("summary") or plan.get("goal") or "Capability plan"),
            payload={
                "planId": plan_id,
                "capabilityIds": list(plan.get("capabilityIds") or []),
                "permissions": permission_summary,
                "estimated": dict(plan.get("estimated") or {}),
            },
        ).as_dict()
        payload = {
            "schema": CAPABILITY_RUN_SCHEMA,
            "runId": run_id,
            "planId": plan_id,
            "planHash": str(plan.get("planHash") or canonical_hash(plan)),
            "status": (
                "awaiting_approval"
                if permission_summary.get("approvalRequired")
                else "ready"
            ),
            "goal": str(plan.get("goal") or ""),
            "capabilityIds": list(plan.get("capabilityIds") or []),
            "permissionSummary": dict(permission_summary),
            "previewEvents": [plan_event],
            "artifactIds": [],
            "createdAt": utc_now(),
            "updatedAt": utc_now(),
            "completedAt": "",
        }
        with self._lock:
            _atomic_json(self._path(run_id), payload)
        return payload

    def get(self, run_id: str) -> dict[str, Any]:
        path = self._path(run_id)
        if not path.exists():
            raise KeyError(f"Unknown capability run: {run_id}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Capability run could not be read: {run_id}") from exc
        if not isinstance(payload, dict) or payload.get("schema") != CAPABILITY_RUN_SCHEMA:
            raise RuntimeError(f"Invalid capability run payload: {run_id}")
        return payload

    @checked_action(check_run_record)
    def append_preview(self, event: PreviewEvent) -> dict[str, Any]:
        with self._lock:
            payload = self.get(event.run_id)
            if payload.get("status") in self.TERMINAL_STATUSES:
                raise RuntimeError("Cannot append preview to a terminal capability run")
            row = event.as_dict()
            payload.setdefault("previewEvents", []).append(row)
            for artifact_id in event.artifact_ids:
                if artifact_id not in payload.setdefault("artifactIds", []):
                    payload["artifactIds"].append(artifact_id)
            if event.phase == "live":
                payload["status"] = "running"
            payload["updatedAt"] = utc_now()
            _atomic_json(self._path(event.run_id), payload)
            return payload

    @checked_action(check_run_record)
    def finish(
        self,
        run_id: str,
        *,
        status: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        artifact_ids: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        normalized_status = str(status or "").strip().lower()
        if normalized_status not in self.TERMINAL_STATUSES:
            raise ValueError(f"Unsupported terminal status: {normalized_status}")
        with self._lock:
            current = self.get(run_id)
            if current.get("status") in self.TERMINAL_STATUSES:
                return current
            event = PreviewEvent(
                run_id=run_id,
                phase="result",
                kind=normalized_status,
                summary=str(summary or normalized_status),
                payload=dict(payload or {}),
                artifact_ids=tuple(normalized_strings(artifact_ids)),
            ).as_dict()
            current.setdefault("previewEvents", []).append(event)
            for artifact_id in event["artifactIds"]:
                if artifact_id not in current.setdefault("artifactIds", []):
                    current["artifactIds"].append(artifact_id)
            current["status"] = normalized_status
            current["updatedAt"] = utc_now()
            current["completedAt"] = current["updatedAt"]
            _atomic_json(self._path(run_id), current)
            return current

    def list_runs(self, limit: int = 40) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 200))
        if not self.directory.exists():
            return []
        rows: list[dict[str, Any]] = []
        for path in sorted(
            self.directory.glob("caprun_*.json"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        )[:bounded]:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("schema") == CAPABILITY_RUN_SCHEMA:
                rows.append(payload)
        return rows


def discovery_tool_receipts(items):
    """Names from successful provider tool items only, never assistant prose."""
    names = set()
    for item in items:
        if item.get('kind') != 'tool':
            continue
        data = item.get('data') or {}
        if data.get('status') not in {'ok', 'completed', 'done', 'success'}:
            continue
        name = str(data.get('name') or data.get('title') or '').lower().replace('_', '.').replace('-', '.')
        raw_output = data.get('output')
        try:
            output = json.loads(raw_output) if isinstance(raw_output, str) else raw_output
        except ValueError:
            output = None
        def failed(value):
            if not isinstance(value, dict):
                return False
            return (value.get('ok') is False or value.get('isError') is True
                    or value.get('status') in {'failed', 'error', 'denied', 'approval_required'}
                    or any(failed(value.get(k)) for k in ('result', 'structuredContent', 'toolResult')))
        if failed(output):
            continue
        names.add(name)
        # Tool wrappers name their actual target in the structured input.
        if any(name.endswith(suffix) for suffix in ('tools.call', 'native.call', 'tools.invoke')):
            raw = data.get('input')
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
            except ValueError:
                args = None
            if isinstance(args, dict):
                target = args.get('toolId') or args.get('name') or args.get('tool') or ''
                names.add(str(target).lower().replace('_', '.').replace('-', '.'))
    return names


def check_discoverability(client, *, cwd, apps=('neyvia', 'codex', 'claude-code', 'opencode'), timeout=180, only=()):
    """Real provider turns through the installed broker; no fallback or model-text passes.

    Lists the registered catalogs and calls one harmless observer plus an executable
    manual. This is transport/discovery coverage, not permission to run every effect.
    """
    results = []
    catalog_failures = []
    prompt = ('Check Neyvia tool discovery using real tool calls. Do not edit files, use shell commands, or delegate. '
              'First list/search registered Neyvia tools using neyvia.tools.search (query="time manual"). '
              'Call neyvia.manual.index to list the registered manuals. Describe neyvia.time.now and call it. '
              'Load tools-depth chapter tools with neyvia.manual.load. Tool transports may replace dots by underscores '
              'and prefix mcp__neyvia__ or native_. Use the discovered callTarget and callArguments; native.call takes toolId and arguments, tools.invoke or tools_call takes tool and arguments. '
              'Stop after these calls. If unavailable, state the exact discovery/schema/permission/auth obstacle. '
              'Do not claim a call you did not execute.')
    for app in apps:
        try:
            catalog = client.providers(app)
            models = catalog.get('models') or []
            if not models:
                raise ValueError('Provider returned no model catalog')
        except Exception as exc:
            catalog_failures.append({'app': app, 'reason': str(exc)[:300]})
            continue
        seen = set()
        for model in models:
            model_id = str(model.get('id') or '')
            if not model_id or model_id in seen or (only and model_id not in only):
                continue
            seen.add(model_id)
            row = {'app': app, 'model': model_id, 'provider': model.get('provider') or app,
                   'status': 'failed', 'reason': '', 'checks': {}, 'runId': None}
            results.append(row)
            started = time.monotonic()
            run = None
            try:
                if model.get('available') is False:
                    raise ValueError(model.get('reason') or 'Configured model unavailable')
                turn_options = {'model': model_id, 'modelPicked': True, 'routing': 'off', 'attempts': 1,
                                'permissionMode': 'read-only'}
                if app == 'claude-code':
                    # Claude plan mode may substitute Sonnet. Quiet read-only uses
                    # don't-ask plus enforced denied tools and retains --model.
                    turn_options['toolScope'] = {'name': 'read-only', 'tools': [], 'quiet': True}
                run = client.command('connected_session_new_command', {
                    'app': app, 'cwd': str(Path(cwd).resolve()), 'message': prompt,
                    'requestId': 'discovery-' + uuid.uuid4().hex,
                    'options': turn_options})
                row['runId'] = run['runId']
                session = run.get('sessionId')
                if not session:
                    raise ValueError('Provider did not create a session within admission deadline')
                deadline = time.monotonic() + timeout
                while True:
                    page = client.command('connected_session_read_command', {'id': session, 'limit': 200})
                    current = page.get('run') or run
                    if current.get('state') not in {'queued', 'running'}:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Model discovery deadline exceeded')
                    time.sleep(.5)
                names = discovery_tool_receipts(page.get('items') or [])
                # Read all pages so a long model/tool transcript cannot erase early calls.
                for _ in range(20):
                    if not (page.get('hasEarlier') or page.get('has_earlier')):
                        break
                    seqs = [i.get('seq') for i in page.get('items', []) if isinstance(i.get('seq'), int)]
                    if not seqs or time.monotonic() >= deadline:
                        raise ValueError('Incomplete tool history within discovery deadline')
                    page = client.command('connected_session_read_command', {'id': session, 'beforeSeq': min(seqs), 'limit': 200})
                    names |= discovery_tool_receipts(page.get('items') or [])
                else:
                    raise ValueError('Tool history exceeded bounded discovery coverage')
                checks = {label: any(n.endswith(suffix) for n in names) for label, suffix in (
                    ('toolsListed', 'tools.search'), ('manualsListed', 'manual.index'),
                    ('schemaDescribed', 'tools.describe'), ('toolCalled', 'time.now'), ('manualLoaded', 'manual.load'))}
                row['checks'] = checks
                row['calledTools'] = sorted(names)
                row['outcome'] = current.get('state')
                row['costUsd'] = (current.get('modelRouting') or {}).get('costUsd')
                row['identityEvidence'] = 'Explicit requested model; deployed weights are not attested by this check'
                missing = [k for k, v in checks.items() if not v]
                if current.get('state') != 'completed':
                    raise ValueError(current.get('error') or 'Provider ended in ' + str(current.get('state')))
                if missing:
                    failures = [str((i.get('data') or {}).get('error') or (i.get('data') or {}).get('output') or '')[:300]
                                for i in page.get('items', []) if i.get('kind') == 'tool' and (i.get('data') or {}).get('status') in {'error', 'failed', 'declined'}]
                    raise ValueError('Missing successful receipts: ' + ', '.join(missing) + ('; ' + '; '.join(failures[-2:]) if failures else '; model did not execute the required calls'))
                row['status'] = 'passed'
            except Exception as exc:
                row['reason'] = str(exc)[:700]
            finally:
                if run:
                    try:
                        client.command('connected_session_stop_command', {'runId': run['runId']})
                    except Exception:
                        pass  # completed runs need no stop; timeout/error still attempted it
                row['seconds'] = round(time.monotonic() - started, 3)
    return {'schema': 'neyvia.model_discoverability.v1', 'checkedAt': utc_now(), 'models': results,
            'catalogFailures': catalog_failures, 'scope': 'catalog listing, schema, safe observer, manual load per model',
            'filtered': bool(only), 'configuredModelsChecked': len(results),
            'passed': bool(results) and not catalog_failures and all(r['status'] == 'passed' for r in results),
            'failures': [{'app': r['app'], 'model': r['model'], 'reason': r['reason']} for r in results if r['status'] != 'passed']}


def _discovery_main():
    import argparse
    from neyvia_sdk.client import NeyviaClient
    parser = argparse.ArgumentParser(description='Check installed provider/model tool and manual discovery with real turns.')
    parser.add_argument('--backend', required=True, help='Explicit local scratch backend URL, e.g. http://127.0.0.1:48297')
    parser.add_argument('--cwd', type=Path, required=True, help='Workspace for fresh model sessions')
    parser.add_argument('--output', type=Path, required=True, help='Short JSON report, including all failures')
    parser.add_argument('--apps', nargs='+', default=['neyvia', 'codex', 'claude-code', 'opencode'])
    parser.add_argument('--model', action='append', default=[], help='Optional exact model id filter; reports partial coverage')
    parser.add_argument('--timeout', type=int, default=180)
    args = parser.parse_args()
    client = NeyviaClient(args.backend, timeout=45)
    try:
        client.sign_in()
        result = check_discoverability(client, cwd=args.cwd, apps=args.apps, timeout=args.timeout, only=args.model)
    except Exception as exc:
        result = {'passed': False, 'reason': str(exc), 'models': [], 'schema': 'neyvia.model_discoverability.v1'}
    _atomic_json(args.output, result)
    print(json.dumps({'passed': result['passed'], 'report': str(args.output), 'failures': result.get('failures'),
                      'catalogFailures': result.get('catalogFailures'), 'reason': result.get('reason')}))
    raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    _discovery_main()
