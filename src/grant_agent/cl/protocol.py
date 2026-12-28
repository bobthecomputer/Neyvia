"""The single CL tool over the existing native permission and manual seams."""
from __future__ import annotations

import json
import hashlib
from copy import deepcopy
from pathlib import Path
import re
import threading
import uuid
from .measured_context import PRIMER_O200K_SHA256, PRIMER_O200K_TOKENS
from .parser import BareWord, CLParseError, Handle, logical_lines, parse_action
from ..manual_versions import version_context

REPO = Path(__file__).resolve().parents[3]
MANUAL_ALIASES = {"3d":"forge", "laya-3d":"forge", 'image':'image-studio', 'app_sdk':'app-sdk', 'artifact':'outputs', 'gamedev':'game-dev',
                  'timer':'neyvia-reference', 'schedule':'neyvia-reference', 'watch':'neyvia-reference',
                  'work':'awareness', 'plan':'agents', 'view':'neyvia', 'cua':'computer-use',
                  'pane':'neyvia-reference', 'terminal':'workspace', 'mission':'mission-plan'}
ADAPTIVE_WORK_TOOLS = {'work.focus', 'work.problem', 'work.constraint', 'work.update_problem'}
_SOURCE_DIGESTS = {}


def _source_digest(path):
    state = path.stat()
    stamp = (state.st_mtime_ns, state.st_ctime_ns, state.st_size, state.st_ino)
    cached = _SOURCE_DIGESTS.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    after = path.stat()
    if stamp == (after.st_mtime_ns, after.st_ctime_ns, after.st_size, after.st_ino):
        if len(_SOURCE_DIGESTS) >= 1024:
            _SOURCE_DIGESTS.pop(next(iter(_SOURCE_DIGESTS)))
        _SOURCE_DIGESTS[path] = (stamp, digest)
    return digest


# Layers that exist to prove the product (generated contract cases, proof families, edge fixtures). An agent never picks
# one from the menu to do a person's task, so each line was ~20 tokens of every request for nothing. They fold into one
# line; help("<name>") still loads any of them.
_CONTRACT_LAYER = re.compile(r"^L (C7e-|proofs-|local-)")


def agent_index_lines(lines):
    kept, folded = [], []
    for line in lines:
        (folded if _CONTRACT_LAYER.match(line) else kept).append(line)
    if folded:
        kept.append('L contract-layers v2 -- %d test layers: C7e, proofs-b, local' % len(folded))
    return kept


STORAGE_NOTE = ("Use one task-specific neyvia-cl-* directory under system temp for disposable scratch files. "
                "Reuse unchanged builds and downloads. Remove your disposable intermediates at completion. "
                "Keep source, user data, requested outputs and necessary evidence outside scratch.")


def primer_context(*, include_index=True):
    from .integration import index_lines
    primer = (REPO / "docs/standard/1.1/primer.md").read_text(encoding="utf-8").strip()
    if hashlib.sha256(primer.encode("utf-8")).hexdigest() != PRIMER_O200K_SHA256:
        raise ValueError("CL primer changed; run scripts/build_cl_context.py before use")
    if PRIMER_O200K_TOKENS > 300:
        raise ValueError("CL 1.1 R16: primer exceeds 300 tokens")
    from ..neyvia_awareness import GENUI_PROMPT  # the Intelligent UI catalog, for every harness given the primer
    from ..intent_brief import manual_note
    layers = ("\n".join(agent_index_lines(index_lines())) if include_index else
              "Call neyvia.cl.describe() for the layer index, then help(\"layer\") for its procedures.")
    return primer + "\n" + layers + "\n" + STORAGE_NOTE + "\n" + GENUI_PROMPT + "\n" + manual_note() + "\n"


def unwrap(value):
    from ..neyvia_manuals import unwrap as native_unwrap
    return native_unwrap(value)


def _written(value):
    """A value as a CL line writes it; a ref stays a bare name."""
    if isinstance(value, (BareWord, Handle)): return str(value)
    if isinstance(value, dict): return '{' + ', '.join(json.dumps(str(key), ensure_ascii=False) + ': ' + _written(item) for key, item in value.items()) + '}'
    if isinstance(value, (list, tuple)): return '[' + ', '.join(map(_written, value)) + ']'
    return json.dumps(value, ensure_ascii=False, default=str)


class Protocol:
    def __init__(self, gateway, *, lazy_manuals=False, beside=None):
        """``beside``: run one direct call next to this interpreter, with its gateway, grants, loaded manuals and refs,
        but none of its goals or pending changes, and without saving completion state."""
        self.gateway = gateway
        self.lazy_manuals = lazy_manuals
        self.beside = beside is not None
        self.whole_rows = None
        self.contracts = {}
        self.manual_actions = {}
        self.manual_documents = {}
        self.manual_catalog_stamp = None
        from . import effects
        self.effect_source_sha256 = _source_digest(Path(effects.__file__))
        self.effect_source_bindings = self._effect_sources()
        self.scope = None
        self.lock = threading.RLock()
        if not lazy_manuals:
            self._load_contracts()
        from .integration import make_host
        self.host = make_host(self) if not lazy_manuals else None
        self.running_procedure = ''
        if self.host is not None:
            self.host.step_refusal = self.step_refusal
        if beside is not None:
            self._adopt(beside)
        elif getattr(gateway, 'agent_binding_key', None):
            from ..chat_work_recovery import restore_bound_successor
            restore_bound_successor(gateway, self)

    def _adopt(self, other):
        self.contracts = {name: {**row, 'checks': list(row['checks'])} for name, row in other.contracts.items()}
        self.manual_actions = {name: list(rows) for name, rows in other.manual_actions.items()}
        self.manual_documents = dict(other.manual_documents)
        self.manual_catalog_stamp = other.manual_catalog_stamp
        if other.host is not None:
            from .integration import make_host
            self.host = make_host(self)
            self.host.own_ids = True
            self.host.step_refusal = self.step_refusal
            self.host.restore_completion_bindings({key: value for key, value in other.host.completion_bindings().items()
                                                   if key not in {'effects', 'pendingActions'}})

    def grant_refusal(self, name, args=None):
        """One plain sentence when this caller may not make this change at all, else None. Asked before anything loads:
        session.archive through CL used to load manuals and snapshots for 90 s and only then meet its missing grant."""
        from ..native_access import allowed_without_grant
        gateway = self.gateway
        if gateway.allow_mutations and (gateway.allowed_mutation_tools is None or name in gateway.allowed_mutation_tools
                                        or allowed_without_grant(gateway, name, args)):
            return None
        short = name.removeprefix('neyvia.')
        what = self.gateway.native._specs[name].description.split('. ')[0].split(': ')[0].strip().rstrip('.')
        from ..native_access import ALWAYS_FULL_ACCESS, FULL_ACCESS_DENIED, FULL_ACCESS_ONLY_TOOLS
        if not gateway.allow_mutations and name not in FULL_ACCESS_DENIED:
            return (short + ' did not run: this chat is read-only. Ask the person to give it write access, or to do this '
                    'themselves in Neyvia (' + what + ').')
        if name in FULL_ACCESS_ONLY_TOOLS and name not in FULL_ACCESS_DENIED:
            return short + ' did not run: it needs Full access, which the person sets in the composer. Ask them, or use your own terminal.'
        if name in ALWAYS_FULL_ACCESS:
            return short + ' did not run: it needs Full access, which the person can choose for a chat in Neyvia. Ask them: ' + what + '.'
        return short + ' did not run: this chat may not do it, the person can, in Neyvia. Ask them: ' + what + '.'

    def _open_doors(self, text):
        """(program, what was read, question): a door written as a CL line, change(do="move", ...), becomes the exact tool
        it stands for, so that tool's own grant, check and receipt apply. A door that does not name one job asks which."""
        from ..tool_doors import table
        opens = re.compile(r'^(?:do |run )?(?:neyvia\.)?(' + '|'.join(table()) + r')\((?!\s*\))')
        try:
            rows, read = list(logical_lines(text)), []
        except CLParseError:
            return text, [], ''
        for index, line in enumerate(rows):
            found = opens.match(line)
            if not found:
                continue
            try:
                tool, args, notes = self._behind_door(found.group(1), parse_action(line[found.start(1):]))
            except (ValueError, KeyError, TypeError) as exc:
                return text, [], f'line {index + 1} -> {str(exc)[:600]}'
            rows[index] = 'do ' + tool.removeprefix('neyvia.') + '(' + ', '.join(key + '=' + _written(value) for key, value in args.items()) + ')'
            read.append('read ' + found.group(1) + '(...) as ' + tool.removeprefix('neyvia.') + (', ' + ', '.join(notes) if notes else ''))
        return ('\n'.join(rows) if read else text), read, ''

    def _behind_door(self, door, action):
        from .. import tool_doors
        from ..caller_paths import CALLER_FOLDER
        specs = self.gateway.native._specs
        given = {**dict(zip(('do',), action.positional)), **action.arguments}
        have = set(specs) - set(tool_doors.tool_names())
        meant = tool_doors.choose(door, given, have, specs, CALLER_FOLDER.get())
        tool, op = meant.get('tool'), meant.get('op') or {}
        if tool == 'neyvia.cl':
            raise ValueError('this is already CL: write the lines themselves here')
        jobs = ', '.join(row['do'] for row in tool_doors.table()[door]['ops'])
        if not tool:
            near = ', '.join(row['name'].removeprefix('neyvia.') for row in meant.get('choices', [])[:4])
            raise ValueError(meant.get('elsewhere') or door + ' needs its job: ' + door + '(do="...") with one of ' + jobs + (', or call one of ' + near if near else ''))
        reads = specs[tool].mutability_class == 'read'
        if door in tool_doors.READ_DOORS and not tool_doors.may_look(door, tool, specs[tool]) or meant.get('guessed') and not reads:
            raise ValueError('say which change you mean: write ' + tool.removeprefix('neyvia.') + '(...) itself if that is the one')
        args, notes, strangers = tool_doors.fit(specs[tool], meant['given'], op=op, words=meant['words'], do=meant.get('do', ''), door=True)
        if strangers and not reads:
            raise ValueError(tool.removeprefix('neyvia.') + ' has no input named ' + ', '.join(strangers))
        return tool, args, notes

    def _ensure_manuals(self, lines="", *, layer=None):
        if not self.lazy_manuals:
            return
        from ..neyvia_manuals import compiled_manual_owners, records, catalog_stamp
        # Calls inside quoted arguments are data, not actions: a terminal command such as python -c "Path(...)"
        # named no manual action, so it loaded all 156 manuals (seconds per batch, 21 Oct).
        # A literal help line names its manual before quoted arguments are
        # removed. Treating help as a tool used to select every manual and turn
        # a small live journey into a multi-minute cold load.
        help_layers = re.findall(r'''(?m)^[^\S\n]*help\(\s*(["'])([\w.-]+)\1\s*\)''', lines)
        lines = re.sub(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'', '""', lines)
        admission_stamp = catalog_stamp(include_manifest=True)
        known = {record['id'] for record in records()}
        requested_procedures = set(re.findall(r'\brun\s+([A-Za-z_][\w.-]*)\s*\(', lines))
        # The host accepts a manual alias on a procedure. Use its canonical
        # owner during lazy lookup too, before resolving raw tool names.
        procedure_aliases = {}
        for requested in requested_procedures:
            family, dot, member = requested.partition(".")
            if dot and family in MANUAL_ALIASES:
                procedure_aliases[requested] = MANUAL_ALIASES[family] + "." + member
        requested_procedures.update(procedure_aliases.values())
        owners = compiled_manual_owners()
        if owners is None:
            from .manual_routing import source_owners
            owners = source_owners()
        selected = {MANUAL_ALIASES.get(name, name) for _, name in help_layers}
        selected.intersection_update(known)
        parallel_calls = re.findall(r'(?<![\w.-])(?:[.-]|[^\WA-Za-z_]\w*)*+([A-Za-z_][\w.-]*)\s*\(', lines)
        if owners is None and ((parallel_calls and all(
                name in {'done', 'matches'} or name.startswith(('parallel.', 'neyvia.parallel.'))
                for name in parallel_calls)) or (not parallel_calls and layer == 'parallel')):
            # This new manual may precede the release's global cache regeneration.
            # Its own source, schemas and observers still undergo strict grounding.
            selected = {'parallel'}
        elif owners is None and ((parallel_calls and all(
                name in {'done', 'matches'} or name.startswith(('comments.', 'neyvia.comments.'))
                for name in parallel_calls)) or (not parallel_calls and layer == 'comments')):
            # New comments contracts are strictly grounded before the release cache refresh.
            selected = {'comments'}
        elif owners is None:
            selected = known  # Source/manifest drift keeps the full strict path.
        else:
            tool_owners, procedure_owners = owners
            sources = [lines]
            if layer:
                sources.append(layer + '.inspect()')
            for source in sources:
                for name in re.findall(r'(?<![\w.-])(?:[.-]|[^\WA-Za-z_]\w*)*+([A-Za-z_][\w.-]*)\s*\(', source):
                    if name in {'done', 'matches', 'help'}:
                        continue
                    procedure = procedure_aliases.get(name, name)
                    if procedure in procedure_owners:
                        selected.update(procedure_owners[procedure])
                        continue
                    try:
                        exact = self.resolve_name(name)
                    except ValueError:
                        # A name that does not exist: load the manuals of the closest ones, enough to name them.
                        # Loading all 193 took two minutes to answer "unknown action" (15 Dec).
                        from difflib import get_close_matches
                        short = name.removeprefix('neyvia.')
                        last = short.rsplit('.', 1)[-1]
                        near = get_close_matches(short, [tool.removeprefix('neyvia.') for tool in tool_owners] + list(procedure_owners), 6, 0.5)
                        near += [item for item in procedure_owners if item.rsplit('.', 1)[-1] == last][:4]
                        family = short.split('.')[0]
                        selected.update({MANUAL_ALIASES.get(family, family)} & known)
                        for item in near:
                            selected.update(procedure_owners.get(item) or tool_owners.get(item) or tool_owners.get('neyvia.' + item) or ())
                        continue
                    # A registered tool no manual names (46 of 1,066) needs none: the host's own check covers it.
                    selected.update(tool_owners.get(exact) or ())
            if layer:
                manual_layer = MANUAL_ALIASES.get(layer, layer)
                if manual_layer in known:
                    selected.add(manual_layer)
                selected.update(owner for name, group in procedure_owners.items()
                                if name.startswith(manual_layer + '.') for owner in group)
                selected.update(owner for name, group in tool_owners.items()
                                if name.removeprefix('neyvia.').startswith(layer + '.') for owner in group)
        missing = (selected - self.manual_documents.keys()) & known
        loaded_any = bool(missing)
        while missing:
            self._load_contracts(missing)
            dependencies = set()
            for manual_id in missing:
                model_layer = 'cua' if manual_id == 'computer-use' else manual_id
                for chapter in self.manual_documents[manual_id]['chapters'].values():
                    for procedure_name, procedure in chapter['procedures'].items():
                        if model_layer + '.' + procedure_name not in requested_procedures:
                            continue
                        for step in procedure['steps']:
                            if 'action' not in step:
                                continue
                            tool = chapter['actions'][step['action']]['tool']
                            family = tool.removeprefix('neyvia.').split('.')[0]
                            owner = MANUAL_ALIASES.get(family, family)
                            if tool in ADAPTIVE_WORK_TOOLS: owner = 'adaptive-work'
                            if tool == 'neyvia.workspace.patch': owner = 'tools-depth'
                            if tool == 'neyvia.view.transparency': owner = 'transparency'
                            if tool == 'neyvia.sidebar.policy': owner = 'neyvia'
                            if owner in known:
                                dependencies.add(owner)
            missing = dependencies - self.manual_documents.keys()
        if self.host is None or loaded_any:
            from .integration import make_host
            updated = make_host(self)
            if self.host is None:
                self.host = updated
                self.host.own_ids = self.beside
                self.host.step_refusal = self.step_refusal
            else:
                # Preserve action identities, refs, goals, effects and pending
                # acknowledgements while adding only new manual procedures.
                self.host.procedures.update(updated.procedures)
                self.host.manual_view = updated.manual_view
        self.manual_catalog_stamp = (admission_stamp if admission_stamp ==
                                     catalog_stamp(include_manifest=True) else None)

    @staticmethod
    def _effect_sources():
        return {path.name: _source_digest(path)
                for path in Path(__file__).parent.glob('*effects.py')}

    def _goal_bus(self):
        from ..ui_command_bus import bus_for
        return bus_for(getattr(self.gateway, 'task_goal_root', self.gateway.root))

    def _sync_task_goals(self):
        if self.beside:
            return
        session = self.gateway.work_scope or 'unscoped'
        authored = self._goal_bus().get('cl:task-goals:' + session, [])
        if authored != self.host.task_goals:
            for expression in authored:
                checked = self.host.evaluate(expression)
                if not checked['observed']:
                    raise ValueError('Task doneWhen must read a grounded observer')
            self.host.invalidate_done()
            self.host.task_goals = list(authored)

    def _completion_snapshot(self):
        return {'active': self.host.task_active, 'goals': list(self.host.goals),
                'hostGoals': list(self.host.default_goals.values()), 'started': self.host.started,
                'taskGoals': list(self.host.task_goals), 'doneStatus': self.host.done_status,
                'generation': self.host.completion_generation, 'doneGeneration': self.host.done_generation,
                'tasteState': self.host.taste.export_state(),
                'bindings': self.host.completion_bindings(),
                'skillReceipts': self.host.skill_receipts,
                'outputPaths': list(self.host.output_paths)}

    # Internal host persistence only: no CL action or model-facing restore tool.
    # Keep this inventory explicit. A new interpreter field must be classified
    # before snapshots can claim complete coverage, rather than silently vanish.
    _PROTECTED_FIELDS = (
        'observation_mode', 'loaded', 'refs', 'latest', 'reads', 'counts',
        'generations', 'identities', 'paused', 'completed_procedures', 'goals',
        'default_goals', 'task_goals', 'task_active', 'completion_generation',
        'goal_states', 'effect_bindings', 'pending_actions', 'goal_observers',
        'subject_generations', 'observation_subjects', 'observation_states',
        'observation_snapshots', 'observation_baselines', 'metrics', 'started',
        'language_refusals', 'laya_route_verdict', 'laya_route_learned',
        'memory_tokens', 'skill_receipts', 'output_paths', 'lesson_fires')
    _HOST_RUNTIME_FIELDS = frozenset((
        'tools', 'dispatch', 'contracts', 'readonly_classifier', 'procedures',
        'procedure_aliases', 'root', 'task_root', 'manual_view', 'awareness',
        'types', 'index', 'done_status', 'done_generation', 'taste', 'task_text',
        'lesson_provider', 'memory_context', 'memory_packet', 'lock', 'codecs',
        'lesson_root', 'routed_by_laya', 'route_uses', 'task_id', 'last_done_evidence', 'done_scan'))

    @staticmethod
    def _state_encode(value, depth=0):
        # A tagged tree preserves tuple dictionary keys and set membership.
        # Never pickle/import objects or interpret a tag as executable code.
        import math
        if depth > 48:
            raise ValueError('Protected CL state exceeds depth limit')
        if value is None or type(value) in (str, int, bool):
            return value
        if type(value) is float and math.isfinite(value):
            return value
        if type(value) in (dict, list, tuple, set):
            kind = type(value).__name__
            items = ([[Protocol._state_encode(k, depth + 1), Protocol._state_encode(v, depth + 1)]
                      for k, v in value.items()] if kind == 'dict' else
                     [Protocol._state_encode(v, depth + 1) for v in value])
            return {'kind': kind, 'items': items}
        raise ValueError('Unsupported protected CL state value: ' + type(value).__name__)

    @staticmethod
    def _state_decode(value, depth=0):
        import math
        if depth > 48:
            raise ValueError('Protected CL state exceeds depth limit')
        if value is None or type(value) in (str, int, bool):
            return value
        if type(value) is float and math.isfinite(value):
            return value
        if (not isinstance(value, dict) or set(value) != {'kind', 'items'}
                or not isinstance(value['items'], list)):
            raise ValueError('Invalid protected CL state encoding')
        items = value['items']
        if value['kind'] == 'dict':
            result = {}
            for pair in items:
                if not isinstance(pair, list) or len(pair) != 2:
                    raise ValueError('Invalid protected CL dictionary')
                key, item = (Protocol._state_decode(v, depth + 1) for v in pair)
                if key in result:
                    raise ValueError('Duplicate protected CL dictionary key')
                result[key] = item
            return result
        decoded = [Protocol._state_decode(v, depth + 1) for v in items]
        if value['kind'] == 'list': return decoded
        if value['kind'] == 'tuple': return tuple(decoded)
        if value['kind'] == 'set':
            result = set(decoded)
            if len(result) != len(decoded): raise ValueError('Duplicate protected CL set member')
            return result
        raise ValueError('Unknown protected CL state encoding')

    def _protected_identity(self):
        # Authority is reconstructed from the actual gateway, never restored
        # from a model body. This contract currently permits only the SAME run.
        # A different successor still requires a canonical broker claim path.
        from . import host
        run_id = getattr(self.gateway, 'cl_task_id', '')
        if (not isinstance(run_id, str) or not run_id or not self.gateway.work_scope):
            raise ValueError('Protected CL state requires an exact run and conversation')
        native = {name: spec.input_schema for name, spec in self.gateway.native._specs.items()}
        canonical = lambda value: hashlib.sha256(json.dumps(value, sort_keys=True,
            separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        return {'runId': run_id,
                'conversation': self.gateway.work_scope,
                'executionRoot': str(self.gateway.root.resolve()),
                'taskRoot': str(self.host.task_root.resolve()),
                'stateRoot': str(Path(getattr(self.gateway, 'task_goal_root', self.gateway.root)).resolve()),
                'taskSha256': canonical(getattr(self.gateway, 'cl_task_text', self.host.task_text)),
                'taskGoalsSha256': canonical(self._goal_bus().get(
                    'cl:task-goals:' + self.gateway.work_scope, [])),
                'nativeCatalogSha256': canonical(native),
                'mutationTools': sorted(self.gateway.allowed_mutation_tools)
                    if self.gateway.allowed_mutation_tools is not None else None,
                'allowMutations': self.gateway.allow_mutations,
                'permissionMode': self.gateway.permission_mode,
                'tastePolicySha256': canonical(self.host.taste.policy),
                'tasteManualOverlaySha256': canonical(self.host.taste.manual_overlay),
                'hostSourceSha256': hashlib.sha256(Path(host.__file__).read_bytes()).hexdigest(),
                'protocolSourceSha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                'effectSources': dict(self.effect_source_bindings)}

    def export_protected_state(self):
        """Capture a complete same-run interpreter state, not resumability proof."""
        import time
        with self.lock:
            if self.host is None:
                raise ValueError('No initialized CL interpreter snapshot exists')
            unknown = set(vars(self.host)) - set(self._PROTECTED_FIELDS) - self._HOST_RUNTIME_FIELDS
            if unknown:
                raise ValueError('Unclassified protected CL host fields: ' + ', '.join(sorted(unknown)))
            state = {key: getattr(self.host, key) for key in self._PROTECTED_FIELDS}
            state['routed_by_laya'] = getattr(self.host, 'routed_by_laya', None)
            state['codecIdentities'] = self.host.codecs.identities
            state['taste'] = self.host.taste.export_state()
            state['tasteSince'] = self.host.taste.since
            state['tasteElapsed'] = max(0, time.monotonic() - self.host.taste.started)
            state['tasteAnchorProjections'] = self.host.taste.anchor_projections
            state['memoryRevocation'] = (self.host.memory_packet or {}).get('revocation')
            payload = {'schema': 'neyvia.cl-protected-state.v1', 'status': 'captured',
                       'identity': self._protected_identity(),
                       'manuals': sorted(self.manual_documents),
                       'manualCatalogStamp': self._state_encode(self.manual_catalog_stamp),
                       'state': self._state_encode(state)}
            raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError('Protected CL state exceeds16MiB limit')
            # This separate hash detects accidental corruption, not ownership.
            payload['sha256'] = hashlib.sha256(raw).hexdigest()
            return payload

    def restore_protected_state(self, snapshot):
        """Internal SAME-run restore; never grants another run or credits done.

        This does not itself authorize cancellation, continuation or a successor.
        Callers must first close producers and establish actual quiescence.
        """
        import time
        with self.lock:
            if (not isinstance(snapshot, dict) or set(snapshot) !=
                    {'schema', 'status', 'identity', 'manuals', 'manualCatalogStamp', 'state', 'sha256'}
                    or snapshot['schema'] != 'neyvia.cl-protected-state.v1' or snapshot['status'] != 'captured'):
                raise ValueError('A complete protected CL snapshot is required')
            payload = {key: value for key, value in snapshot.items() if key != 'sha256'}
            raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
            if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != snapshot['sha256']:
                raise ValueError('Protected CL snapshot hash/size mismatch')
            if self.host is None:
                self._ensure_manuals()
            if (self.host.task_active or self.host.goals or self.host.task_goals
                    or self.host.refs or self.host.reads or self.host.identities
                    or self.host.pending_actions or self.host.effect_bindings):
                raise ValueError('Protected CL restore requires a fresh interpreter; existing work must not be rolled back')
            if snapshot['identity'] != self._protected_identity():
                raise ValueError('Protected CL snapshot run, root, tools or source changed')
            if (not isinstance(snapshot['manuals'], list)
                    or any(not isinstance(name, str) for name in snapshot['manuals'])
                    or len(set(snapshot['manuals'])) != len(snapshot['manuals'])):
                raise ValueError('Invalid protected CL manual identity')
            self._load_contracts(set(snapshot['manuals']) - self.manual_documents.keys())
            from ..neyvia_manuals import catalog_stamp
            sealed_stamp = self._state_decode(snapshot['manualCatalogStamp'])
            if not sealed_stamp or sealed_stamp != catalog_stamp(include_manifest=True):
                raise ValueError('Protected CL manual catalogue changed or was not sealed')
            state = self._state_decode(snapshot['state'])
            required = set(self._PROTECTED_FIELDS) | {'routed_by_laya', 'codecIdentities', 'taste',
                'tasteSince', 'tasteElapsed', 'tasteAnchorProjections', 'memoryRevocation'}
            if not isinstance(state, dict) or set(state) != required:
                raise ValueError('Protected CL state fields are incomplete')
            # Validate taste seals and current memory authority before changing
            # any host state. Restore runtime policy/budget from this gateway.
            from ..taste_gate import TasteGate
            taste = TasteGate(self.host.root, state['tasteSince'])
            taste.restore_state(state['taste'])
            taste.started = time.monotonic() - state['tasteElapsed']
            taste.anchor_projections = state['tasteAnchorProjections']
            taste.model_budget = self.host.taste.model_budget
            packet = self.host.refresh_memory()
            if packet.get('revocation') != state['memoryRevocation']:
                raise ValueError('Protected CL memory authority changed; reconcile its references')
            if (type(state['completion_generation']) is not int or state['completion_generation'] < 0
                    or type(state['task_active']) is not bool):
                raise ValueError('Invalid protected CL completion generation')
            # Build the correct manual procedures before replacing dynamic
            # state. Contract code/callables are never deserialized.
            from .integration import make_host
            refreshed = make_host(self)
            self.host.procedures.update(refreshed.procedures)
            self.host.manual_view = refreshed.manual_view
            for key in self._PROTECTED_FIELDS:
                setattr(self.host, key, state[key])
            self.host.codecs.identities = state['codecIdentities']
            if state['routed_by_laya'] is not None:
                self.host.routed_by_laya = state['routed_by_laya']
            else:
                self.host.__dict__.pop('routed_by_laya', None)
            self.host.taste = taste
            self.host.done_status = None
            self.host.done_generation = None
            # Prior final-check diagnostics must not look like a fresh finish.
            # Goals, effects and pending obligations themselves were preserved.
            self.host.__dict__.pop('last_done_evidence', None)
            self.host.completion_generation += 1
            self.manual_catalog_stamp = sealed_stamp

    def _save_completion(self):
        if self.host is None:
            return
        task_id = getattr(self.gateway, 'cl_task_id', '')
        if task_id:
            # Per-turn records stay out of the window-wide UI state (ui_command_bus turn_records).
            bus, chat = self._goal_bus(), self.gateway.work_scope or 'unscoped'
            bus.put_turn_record('completion', chat, task_id, self._completion_snapshot())
            # A failed full export supersedes any prior snapshot explicitly;
            # never reuse an older successful export after unrecorded effects.
            try:
                protected = self.export_protected_state()
            except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
                protected = {'schema': 'neyvia.cl-protected-state.v1', 'status': 'unavailable',
                             'reason': str(exc), 'runId': task_id}
            bus.put_turn_record('protected', chat, task_id, protected)

    @staticmethod
    def closes_itself(snapshot):
        """True when every change of the task was one the host checked as it ran: nobody wrote a goal, nothing is
        pending and done() was not tried. Such a task needs no done() from the model; completion() runs it."""
        return bool(snapshot.get('active') and snapshot.get('doneStatus') is None and not snapshot.get('taskGoals')
                    and not (snapshot.get('bindings') or {}).get('pendingActions')
                    and set(snapshot.get('goals') or []) <= set(snapshot.get('hostGoals') or []))

    def _close(self, saved):
        """done() on the host's own behalf, with every check it always runs (effects read again, words, pages, pictures)."""
        if saved is not None:
            self.host.goals, self.host.started = list(saved.get('goals', [])), saved.get('started', self.host.started)
        closed = self.host._execute_one('done()', 'host-close')
        if saved is None:
            self._save_completion()
        return {'active': True, 'status': 'completed' if closed['ok'] else 'incomplete', 'doneStatus': closed['status'],
                'goalChecks': closed['goalChecks'], 'taste': closed['taste'], 'skillReceipts': closed['skillReceipts'],
                'outputPaths': closed['outputPaths'], 'reason': '' if closed['ok'] else closed['cl'].partition('\n')[2][:1500]}

    def completion(self, *, saved=None):
        """A task with a goal ends through explicit done and a fresh observer G; one whose every change the host
        checked as it ran is closed here by the same done(), without asking the model for a line.

        A saved MCP snapshot is bound to a fresh product-run token by its caller.
        """
        with self.lock:
            if self.lazy_manuals:
                # No host means no CL execution or restored work on this
                # protocol. A plan may still have installed observer goals
                # externally. Read those before considering the task idle.
                if self.host is None and saved is None:
                    session = self.gateway.work_scope or 'unscoped'
                    if self._goal_bus().get('cl:task-goals:' + session, []) == []:
                        return {'active': False, 'status': 'not_applicable'}
                expressions = ([*saved.get('goals', []), *saved.get('taskGoals', [])]
                               if saved is not None else list(self.host.goals) if self.host else [])
                self._ensure_manuals('\n'.join(expressions))
            if saved is None:
                self.host.learn_route()  # the turn is over
            else:
                self.host.restore_completion_bindings(saved.get('bindings', {}))
                if saved.get('tasteState'):
                    try:
                        self.host.taste.restore_state(saved['tasteState'])
                    except (KeyError, TypeError, ValueError) as exc:
                        return {'active': True, 'status': 'incomplete', 'reason': 'Invalid persisted taste evidence: ' + str(exc)}
                elif saved.get('tasteRounds'):
                    return {'active': True, 'status': 'incomplete', 'reason': 'Unsealed legacy taste evidence requires new reviews'}
            self._sync_task_goals()
            snapshot = saved if saved is not None else self._completion_snapshot()
            active = bool(snapshot.get('active') or self.host.task_goals)
            if not active:
                return {'active': False, 'status': 'not_applicable'}
            denied = [{'action': row.get('name'), 'actionIdentity': identity,
                       'reason': row['permissionRefusal']}
                      for identity, row in (snapshot.get('bindings', {}).get('pendingActions') or {}).items()
                      if isinstance(row, dict) and isinstance(row.get('permissionRefusal'), str)
                      and row['permissionRefusal']]
            if denied:
                # This is incomplete, never successful done. The same immutable
                # run cannot acquire the missing authority by retrying or by
                # answering an approval that the host did not create.
                return {'active': True, 'status': 'blocked', 'code': 'permission_preflight_refused',
                        'doneStatus': snapshot.get('doneStatus') or 'unverified',
                        'permissionRefusals': denied, 'automaticRetry': False,
                        'reason': 'Requested action was refused by this run permission before execution; '
                                  'no approval request was created. Goals and pending intents remain unresolved. '
                                  'The current turn is incomplete; do not retry done or wait for a nonexistent approval.'}
            if self.closes_itself(snapshot) and not self.host.task_goals:
                return self._close(saved)
            if (snapshot.get('doneStatus') != 'ok' or snapshot.get('doneGeneration') != snapshot.get('generation')
                    or snapshot.get('taskGoals', []) != self.host.task_goals):
                return {'active': True, 'status': 'incomplete', 'reason': 'Explicit successful done required for the current task',
                        'doneStatus': snapshot.get('doneStatus') or 'unverified'}
            goals = [*snapshot.get('taskGoals', []), *snapshot.get('goals', [])]
            checks = [self.host.evaluate(goal) for goal in goals] + self.host.evaluate_effects()
            # Matches done(): with no G and no requested change there is nothing to verify, and an explicit done stands.
            passed = (not goals and not checks) or bool(checks) and all(row['passed'] and row['observed'] for row in checks)
            # The scoped done() file set, not a walk of the service root (7 Dec: 2-4 min under this lock).
            taste, taste_text = self.host.taste.gate(candidates=self.host.done_files({'.html', '.htm'})[0])
            passed = passed and taste is not False
            if not passed and saved is None:
                self.host.done_status = 'refused'
                self.host.done_generation = None
                self._save_completion()
            return {'active': True, 'status': 'completed' if passed else 'incomplete',
                    'doneStatus': 'ok' if passed else 'refused', 'goalChecks': checks,
                    'taste': taste,
                    'skillReceipts': snapshot.get('skillReceipts', {}), 'outputPaths': snapshot.get('outputPaths', []),
                    # Undecided taste carries a note, not a refusal: it must not stand in for the goal that failed.
                    'reason': '' if passed else taste is False and taste_text or 'Current observer G no longer passes'}

    @version_context
    def _load_contracts(self, manual_ids=None):
        from ..neyvia_manuals import records, get_manual
        for record in records():
            if manual_ids is not None and record['id'] not in manual_ids:
                continue
            if record['id'] in self.manual_documents:
                continue
            _, digest, data = get_manual(record["id"], self.gateway.root / ".neyvia")
            self.manual_documents[record["id"]] = data
            source_digest = _source_digest(REPO / record.get("clSource", record["path"]))
            artifact_digest = _source_digest(REPO / record["path"])
            from ..manual_versions import binding_sources
            pinned_sources = binding_sources(self.gateway.root / '.neyvia', record['id'], source_digest, artifact_digest)
            for chapter_name, chapter in data["chapters"].items():
                for action_id, action in chapter["actions"].items():
                    binding = {"manual": record["id"], "source": record.get("clSource", record["path"]),
                               **pinned_sources,
                               "artifact":record["path"],
                               "manualSha256": digest, "chapter": chapter_name, "action": action_id,
                               "tool": action["tool"], "procedures": []}
                    for procedure_id, procedure in chapter["procedures"].items():
                        for ordinal, step in enumerate(procedure["steps"]):
                            if step.get("action") == action_id:
                                binding["procedures"].append({"id": procedure_id, "step": ordinal,
                                    "args": step["args"], "check": step.get("check")})
                    self.manual_actions.setdefault(action["tool"], []).append(binding)
                    self.contracts.setdefault(action["tool"], {"action": action, "checks": [], "chapter": chapter,
                        "manual": record["id"], "manualSource": record.get("clSource", record["path"])})
                for procedure in chapter["procedures"].values():
                    for step in procedure["steps"]:
                        if step.get("action") and step.get("check"):
                            action = chapter["actions"][step["action"]]
                            self.contracts[action["tool"]]["checks"].append((step, chapter["checks"][step["check"]], procedure))

    @staticmethod
    def _owning_manual(name):
        if name == 'neyvia.session.new':
            return 'runtime-provider'  # the executable launch procedure, not the sidebar-only session contracts
        if name in ADAPTIVE_WORK_TOOLS: return 'adaptive-work'
        family = name.removeprefix('neyvia.').split('.')[0]
        return {'neyvia.mission.create': 'neyvia-reference', 'neyvia.workspace.patch': 'tools-depth', 'workspace.patch': 'tools-depth',
                'neyvia.view.transparency': 'transparency', 'neyvia.sidebar.policy': 'neyvia'}.get(name) or MANUAL_ALIASES.get(family, family)

    def _current_binding(self, binding):
        from ..manual_versions import pinned_binding
        if pinned_binding(self.gateway.root / '.neyvia', binding):
            return True
        if hashlib.sha256((REPO / binding["source"]).read_bytes()).hexdigest() != binding["sourceSha256"]:
            return False
        if hashlib.sha256((REPO / binding['artifact']).read_bytes()).hexdigest() != binding['artifactSha256']:
            return False
        versions = self.gateway.root / '.neyvia/manual-versions'
        pointer = versions / (binding['manual'] + '.json')
        if pointer.exists():
            current_sha = json.loads(pointer.read_text(encoding='utf-8'))['sha256']
            version = versions / binding['manual'] / (current_sha + '.json')
            if current_sha != binding['manualSha256'] or hashlib.sha256(version.read_bytes()).hexdigest() != current_sha:
                return False
        return True

    def stale_instructions(self, name):
        """Why a change may not run on this interpreter's instructions ('' when it may): the checks or the owning manual
        changed on disk after this chat loaded them. A tool no manual procedure names is not stale."""
        if self._effect_sources() != self.effect_source_bindings:
            return 'Neyvia was updated while this chat was open, so its checks are out of date; nothing ran. A new chat, or a Neyvia restart, loads the new ones.'
        owning = self._owning_manual(name)
        rows = [row for row in self.manual_actions.get(name, []) if row['manual'] == owning]
        if rows and not any(self._current_binding(row) for row in rows):
            return 'The ' + owning + ' manual changed after this chat loaded it; nothing ran. A new chat, or a Neyvia restart, loads the new one.'
        return ''

    def manual_use(self, name, arguments, *, procedure=None, identity=""):
        """The current manual procedure this action follows, as a receipt; None when no current procedure names it."""
        if self._effect_sources() != self.effect_source_bindings:
            return None
        owning, aliases, current = self._owning_manual(name), MANUAL_ALIASES, self._current_binding
        if procedure:
            prefix, _, procedure_id = procedure.rpartition('.')
            procedure = aliases.get(prefix, prefix) + '.' + procedure_id
        owner = procedure.rsplit('.', 1)[0] if procedure else owning
        bindings = self.manual_actions.get(name, [])
        if owner not in self.manual_documents:
            owners = {binding['manual'] for binding in bindings}
            owner = next(iter(owners)) if len(owners) == 1 else None
        owning_bindings = [binding for binding in bindings if binding['manual'] == owning]
        owning_binding = next((binding for binding in owning_bindings if current(binding)), None)
        if owning_bindings and owning_binding is None:
            return None  # An explicit workflow cannot bypass stale owner instructions.
        for binding in bindings:
            if binding['manual'] != owner or not current(binding):
                continue
            applicable = []
            def matches_step(expected, actual):
                if isinstance(expected, dict):
                    if not expected:
                        return actual == {}
                    if len(expected) == 1 and set(expected) & {'$input', '$path', '$result'}:
                        return True
                    return isinstance(actual, dict) and all(key in actual and matches_step(value, actual[key]) for key,value in expected.items())
                if isinstance(expected, list):
                    return isinstance(actual, list) and len(actual) == len(expected) and all(matches_step(a,b) for a,b in zip(expected,actual))
                return expected == actual
            for candidate in binding["procedures"]:
                if procedure and procedure != binding["manual"] + "." + candidate["id"]:
                    continue
                if any(key not in arguments and not (isinstance(value, dict) and set(value) & {'$input', '$path', '$result'})
                       or key in arguments and not matches_step(value, arguments[key])
                       for key,value in candidate['args'].items()):
                    continue
                applicable.append(candidate)
            if self._mutating(name, arguments) and not applicable:
                continue
            receipt = {key: binding[key] for key in ("manual", "source", "sourceSha256", "manualSha256", "chapter", "action", "tool")}
            if owning_binding:
                receipt['owningManual'] = {key:owning_binding[key] for key in ('manual','source','sourceSha256','manualSha256')}
            receipt.update(session=self.gateway.work_scope or "unscoped", actionIdentity=identity,
                           effectSourceSha256=self.effect_source_sha256,
                           effectSourceBindings=self.effect_source_bindings,
                           procedure=procedure or (binding["manual"] + "." + applicable[0]["id"] if applicable else None),
                           checkIds=sorted({row["check"] for row in applicable if row["check"]}),
                           status="admitted", usageId="manual-use-" + uuid.uuid4().hex)
            return receipt
        return None

    def record_manual_use(self, receipt):
        if receipt:
            from ..ui_command_bus import bus_for
            bus_for(self.gateway.root).emit("cl.manual.use", receipt)

    def action_output(self, name, output):
        """Resolve a gateway's metadata receipt for host checks, never as proof.

        The at-most-once gateway deliberately projects away native result data.
        CL needs the saved subject/hash to compare with a fresh owning observer.
        Only the exact registry receipt directory and matching tool are admitted.
        """
        from ..neyvia_manuals import checked_action_output
        return checked_action_output(self.gateway.native, name, output)

    def resolve_name(self, name):
        if name in self.gateway.native._specs:
            return name
        candidate = "neyvia." + name
        if candidate in self.gateway.native._specs:
            return candidate
        # Suite names are not silently converted to an arbitrary operation.
        raise ValueError("Unknown exact CL action: " + name)

    @version_context
    def describe(self, *, level=0, layer=None, chapter=None, name=None, primer=False, query=None):
        if query:
            return self.run('help(query=' + json.dumps(str(query), ensure_ascii=False) + ')')['text']
        if self.lazy_manuals:
            self._ensure_manuals((name + '()') if name else '', layer=layer)
        if primer:
            if level != 0 or layer or chapter or name:
                raise ValueError("Primer is the standalone L0 context")
            primer_text = self.host.cold_start() + "\n" + STORAGE_NOTE + "\n"
            profile = getattr(self.gateway, 'cl_offline_profile', None)
            if profile is not None:
                primer_text += profile.guidance(self.host.task_text)
            return primer_text
        if layer:
            text = self.host.help(layer, level or 1)
            return text if self.host.says_something(text) else self.host.no_manual(layer)
        if name:
            layer = self.host.layer(name)
            return '\n'.join(line for line in self.host.help(layer, level or 1).splitlines()
                              if name.removeprefix('neyvia.') in line or line.startswith('Q level ')) + '\n'
        if level != 0:
            from .host import LEVELS
            raise ValueError("Levels 1 and up read one layer or action: add layer= or name=. " + LEVELS)
        return '\n'.join(self.host.index) + '\n'

    def _checks(self, name, arguments):
        if not self._mutating(name, arguments):
            from . import video_effects
            if name in video_effects.SUPPORTED:
                return video_effects.checks_for(self, name, arguments)
            if name == 'neyvia.manual.project':
                from .manual_projection_effects import checks_for
                return checks_for(self, name, arguments)
            return []
        from .effects import checks_for
        try:
            rows = checks_for(self, name, arguments)
        except KeyError as exc:  # an effect module reading a nested argument the caller left out
            raise ValueError(name.removeprefix('neyvia.') + ' needs ' + str(exc.args[0]) + ' in its arguments') from None
        if not any(row.get('observer') for row in rows) and not self._has_adapter(name, arguments):
            from .host_effects import checks_for
            rows = checks_for(self, name, arguments)
        return rows

    @staticmethod
    def _has_adapter(name, args):
        """A change with its own effect module keeps that module's answer, a refusal included."""
        from .effects import supported
        return supported(name, args)

    def _snapshot(self, name, args, previous=None, after=False):
        from .effects import snapshot_for, _item
        if self._mutating(name, args) and not self._has_adapter(name, args):
            from .host_effects import snapshot_for
            return None if after else snapshot_for(self, name, args)
        if after and name == 'neyvia.files.undo' and previous and previous.get('action'):
            operation = previous['action']
            path = operation.get('from') if operation['op'] == 'move' else operation['path']
            return {'action':None, 'restored':_item(self,args.get('path') or path)}
        if after and name == 'neyvia.browser.action':
            from .browser_effects import snapshot_for as browser_snapshot
            return browser_snapshot(self, name, args, after=True)
        return snapshot_for(self, name, args)
    def _observer_inputs(self, name, arguments):
        """Bind the native value check to the same freshly observed target."""
        if name != 'neyvia.cua.action' or arguments.get('tool') != 'set_value':
            return {}
        nested = arguments.get('args', {})
        token = nested.get('element_token')
        if not token or not isinstance(nested.get('value'), str):
            return {}
        for (observer, encoded), value in reversed(list(self.host.reads.items())):
            if observer != 'cua.inspect' or not isinstance(value, dict): continue
            element = next((row for row in value.get('elements', []) if row.get('element_token') == token), None)
            if element is not None:
                return {'window_id':json.loads(encoded)['window_id'],
                        'label':element.get('label',element.get('name','')), 'role':element.get('role',''), 'expected':nested['value']}
        return {}

    def step_refusal(self, step, args):
        """Why a procedure's step does not run for this chat: a chat with less access wrote it (manual_versions)."""
        self.running_procedure = step['procedure']  # bound_check makes this step's check next
        return self._written_refusal(step['procedure'], self.resolve_name(step['tool']), args)

    def _written_refusal(self, procedure, tool, args):
        from ..manual_versions import procedure_limit, step_refusal
        layer, _, name = procedure.partition('.')  # a procedure's own name may hold dots, a manual's never does
        data = self.manual_documents['computer-use' if layer == 'cua' else layer]
        chapter = [key for key, row in data['chapters'].items() if name in row['procedures']][-1]  # as make_host reads them
        limit = procedure_limit(self.gateway.root / '.neyvia', data, chapter, name)
        return step_refusal(self.gateway._runs_as(), limit, tool, args, self.gateway.native)

    def bound_check(self, step, check, inputs):
        """Run exactly the authored procedure observer within the caller scope."""
        from ..neyvia_manuals import resolve, expect
        if self.scope is not None and check['tool'] not in self.scope:
            raise ValueError('Procedure observer is outside this adapter scope: ' + check['tool'])
        procedure = self.running_procedure
        def verify(args, value, previous):
            # A later observer may reference any earlier saved procedure result.
            # Keep that environment and overlay the current step's result.
            results = dict(inputs)
            if step.get('save'): results[step['save']] = value
            given = resolve(check['args'], inputs, results, self.gateway.root)
            refused = self._written_refusal(procedure, check['tool'], given) if procedure else ''
            if refused:
                raise PermissionError(refused)
            observed = unwrap(self.gateway.call_native(check['tool'], given))
            return expect(observed, check['expect'], inputs, results, self.gateway.root)
        return {'name':step['check'], 'observer':True, 'check':verify}

    def default_goal(self, name, args):
        """Bind the authored simple-write check to the requested full bytes: UTF-8, or the format an existing file has."""
        if name.startswith('neyvia.parallel.') and name != 'neyvia.parallel.state':
            # These procedures have an owning state observer and action-specific
            # effect checks. Bind its run before dispatch; start discovers its ID.
            if self.scope is not None and 'neyvia.parallel.state' not in self.scope:
                raise ValueError('Parallel goal needs neyvia.parallel.state in scopeTools; no action ran')
            if name not in self.contracts:
                return None
            identity = args.get('run')
            expression = (f'parallel.state(run={identity!r}).run.id == {identity!r}'
                          if identity else 'parallel.state().runs != None')
            return identity or 'parallel', expression
        if name != 'workspace.write' or len(args.get('content', '')) > 20000:
            return None
        if self.scope is not None and 'workspace.read' not in self.scope:
            raise ValueError('Simple-write goal needs workspace.read in scopeTools; no action ran')
        authored = self.contracts.get(name, {}).get('chapter', {}).get('checks', {}).get('persisted-hash')
        if not authored:
            return None
        from .integration import _goal
        check = deepcopy(authored)
        check['args'] = {'path':args['path']}
        path = Path(args['path'])
        path = (path if path.is_absolute() else self.gateway.root / path).resolve()
        subject = path.relative_to(self.gateway.root).as_posix()
        from ..text_encoding import stored_like
        try:
            raw = stored_like(path.read_bytes() if path.is_file() else None, args['content'])
        except (OSError, ValueError):
            raw = args['content'].encode('utf8')  # the write itself says what is wrong
        check['expect']['value'] = hashlib.sha256(raw).hexdigest()
        return subject, _goal(check)


    def _mutating(self, name, args):
        if name == "neyvia.pane.show" and args.get("kind") == "preview":
            # Showing the existing Preview is navigation, not runtime control.
            # Keep dispatch scope, target validation and renderer proof intact.
            return False
        if name == "neyvia.agents.work_state":
            return False  # compact saved state; never dispatches or resumes
        if name == "neyvia.cua.capture":
            # A frame of an allowed background window, kept in Neyvia's own folder. Counted as a change, the agent's
            # look at its finished workbook cancelled its done() (12 Dec, L5a: "CL task remains unfinished").
            return False
        if name in {"history.zoom", "history.recall"}:
            return False  # reads this chat's saved history; a read needs no G
        if name == "neyvia.agents.work_board":
            return False  # a plan worker's own board post or file claim; validated, no provider call, nothing runs
        if name == "neyvia.agents.overview":
            return False  # cached observer; the read grants no agent control
        if name == "neyvia.plan.update":
            # The agent's own checklist for its own chat: validated, session-scoped, no
            # provider call. Gating it bounced every update and froze the visible ticks.
            return False
        if name == "neyvia.suggest":
            # Stores a proposed follow-up for the person to start, edit, dismiss or give to
            # Night Shift; validated, no provider call, nothing runs. Needs no goal or approval.
            return False
        if name == "neyvia.feelings.record":
            # The agent's own note on how the tools felt, kept as felt (never proof); no provider call, nothing runs.
            return False
        if name.startswith("neyvia.design.") and name != "neyvia.design.pictures.get":
            # Art direction observers: a library deal, a public picture search and a headless page check, each kept
            # only in Neyvia's own state. Downloading into the project (design.pictures.get) stays a mutation.
            return False
        from .frontier_effects import readonly
        observed_readonly = readonly(name, args)
        if observed_readonly is not None:
            return not observed_readonly
        # Classification reads registered metadata, never runtime availability
        # (PDF/editor probes belong to the actual dispatch, not each signature).
        row = self.gateway.native._specs[name]
        if name.startswith(("neyvia.mod.", "neyvia.redteam.")) or name == "neyvia.efficiency.laya_verify":
            # Installed mod manifests require an explicit mutability class.
            # These tools use extensible verbs; a declared read remains an observer.
            return row.mutability_class != "read"
        if row.mutability_class == "read":
            # The registry declares it a read and the gateway already runs it for a read-only chat. Judging it by its
            # verb called 94 such tools changes (ears.bedfit, judge.*, needs, references.*) and asked for a G.
            from .effects import supported
            return supported(name, args)
        contract = self.contracts.get(name)
        readonly_verbs = {"list", "read", "search", "state", "stat", "get", "index", "load", "observe", "project", "validate", "now", "check", "inspect", "windows", "log", "wait", "verify", "status", "describe", "capabilities", "limits", "receipt", "receipts", "history", "downloads", "environment"}
        if name == "neyvia.permissions.propose":
            return False  # A dormant owner-review proposal confers no execution authority.
        mutating = row.mutability_class != "none" or bool(contract and name.rsplit(".", 1)[-1] not in readonly_verbs)
        if row.mutability_class == "none" and not contract:
            # Legacy "none" does not attest that this operation has no effects.
            mutating = True
        if name == "neyvia.notes.folder" and not args.get("folder"):
            mutating = False
        if name == "neyvia.agents.limits" and not args.get("refresh"):
            mutating = False  # the saved snapshot is a plain read; only refresh=true starts the CLIs' limit probes
        return mutating

    @version_context
    def run(self, lines, *, action_id="", scope_tools=None):
        with self.lock, self._goal_bus().connection_scope():
            self.scope = set(scope_tools) if scope_tools is not None else None
            notes_token = None
            try:
                from .host import model_value
                from .repair import NOTES, rewrite
                from ..learned_rules import cl_lines_text, cl_manual_calls
                lines, ruled = cl_lines_text(lines)  # a standing learned rule fixes lines sent as a JSON list
                lines, called = cl_manual_calls(lines)
                fixed = re.match(r'(?:-- fixed [^\n]*\n)+', lines)  # neyvia_cl.prepared says what it corrected
                if fixed:
                    lines = lines[fixed.end():]
                # A literal shape batch is a whole candidate. Route through the same
                # permission, manual, receipt and goal machinery as the named tool.
                shape_lines = [s for s in lines.splitlines() if s.strip() and not s.startswith(("CL ","L ","--"))]
                if shape_lines and all(s.strip().startswith("shape.") for s in shape_lines):
                    lines = "forge.shape_eval(program=" + json.dumps(lines) + ")"
                # Python and shell habits (print, x = call, G without colon, describe, a missing last ")") become
                # plain CL before manuals load; the host reports each rewrite as an I line.
                lines, rewrites = rewrite(lines)
                lines, doors, question = self._open_doors(lines)
                if question:
                    said = 'R batch refused\nX ' + question + '\n'
                    return {'ok': False, 'status': 'refused', 'text': said, 'doneStatus': None,
                            'results': [{'ok': False, 'status': 'refused', 'ran': False, 'cl': said}]}
                rewrites = [*rewrites, *doors]
                notes_token = NOTES.set([row[len('-- fixed '):] for row in (fixed.group().splitlines() if fixed else [])] + list(rewrites))
                goals = self._goal_bus().get('cl:task-goals:' + (self.gateway.work_scope or 'unscoped'), []) if self.lazy_manuals else []
                self._ensure_manuals(lines + '\n' + '\n'.join(goals))
                self._sync_task_goals()
                value = self.host.execute(lines, action_id=action_id)
                if self.beside:  # a direct call has no refs to go on with, so its answer keeps the ids (neyvia_cl.run_recipe)
                    self.whole_rows = value.get('results') if isinstance(value, dict) else None
                value = model_value(value)
                if ruled and isinstance(value, dict) and isinstance(value.get("text"), str):
                    value["text"] = f"I lines came as a list; ran them as one text (learned rule {ruled})\n" + value["text"]
                if called and isinstance(value, dict) and isinstance(value.get("text"), str):
                    value["text"] = f"I ran manual A lines as the calls they name (learned rule {called})\n" + value["text"]
                return value
            finally:
                if notes_token is not None:
                    NOTES.reset(notes_token)
                if not self.beside:
                    self._save_completion()
                self.scope = None
