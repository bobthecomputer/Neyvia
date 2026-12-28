"""CL 1.1 host context over existing dispatch, permissions and observer contracts.

The model view is deliberately not the archival contract. Only this host owns
stamps, ref bindings, action identities, checks, impact and completion status.
"""
from __future__ import annotations

from copy import deepcopy
from contextvars import ContextVar
import ast
import hashlib
import json
from pathlib import Path
import re
import os
import threading
import time
import uuid

import difflib

from jsonschema import Draft202012Validator, ValidationError
from .expressions import evaluate_observer_goal
from neyvia_cl.goal_compiler import compile_goal
from .parser import Action, BareWord, Handle, logical_lines, parse_action
from .renderer import IDENTIFIERS, StaleHandleError
from .repair import INTROSPECTION, NOTES, note, shell_hint
from ..resource_admission import ADMISSION_WAIT
from ..storage_trouble import plain as plain_reason

# A spaced dash joining two thoughts in the agent's own done() summary (no-slop decorative-dash). The rule's fix is
# fixed wording, so the host applies it to the summary instead of refusing done() (5 live refusals, 3 Nov).
_SUMMARY_DASH = re.compile(r'(?<=\S)[ \t]+(?:—|–|--|-)[ \t]+(?=\S)|(?<=[A-Za-z])—(?=[A-Za-z])')


def plain_dashes(summary):
    if not summary:
        return summary
    parts = re.split(r'(`[^`]*`|"[^"]*"|“[^”]*”)', summary)  # quoted and code text keep their dashes
    changed = 0
    for index in range(0, len(parts), 2):
        def repl(match):
            nonlocal changed
            left = parts[index][:match.start()].rstrip()[-1:]
            right = parts[index][match.end():][:1]
            if left.isdigit() and right.isdigit():
                return match.group(0)  # a range between numbers stays
            changed += 1
            return ', '
        parts[index] = _SUMMARY_DASH.sub(repl, parts[index])
    if changed:
        note('done summary: ' + str(changed) + ' joining dash' + ('es' if changed > 1 else '') + ' became commas (no-slop)')
    return ''.join(parts)


def _schema_shape(name, schema):
    """name(field: type, optional?: type) from a JSON schema, for corrections the agent can copy."""
    required = set(schema.get('required', []))
    fields = []
    for key, field in list(schema.get('properties', {}).items())[:14]:
        kind = field.get('type') or ('|'.join(json.dumps(v) for v in field['enum'][:6]) if field.get('enum') else 'value')
        if field.get('enum') and field.get('type') == 'string':
            kind = '|'.join(json.dumps(v) for v in field['enum'][:6])
        fields.append(key + ('' if key in required else '?') + ': ' + (kind if isinstance(kind, str) else '|'.join(kind)))
    return name + '(' + ', '.join(fields) + ')'


def refused_line(reason, number=0):
    """One X line in plain words: it was a JSON string, so every quote in a corrected call came back escaped."""
    return 'X ' + ('line ' + str(number) if number else 'batch') + ' -> ' + ' / '.join(part.strip() for part in str(reason).splitlines() if part.strip()) + '\n'


def schema_error(name, schema, exc):
    path = '.'.join(str(part) for part in exc.absolute_path) or 'arguments'
    # jsonschema's message starts with the whole offending value, so a long text used to be cut at 240 characters
    # before the reason ("is too long") appeared (8 Dec: a 2,400-character agents.send-message showed only its own
    # opening words). Say the bound itself for size limits, and preview other long values.
    instance, validator = getattr(exc, 'instance', None), getattr(exc, 'validator', None)
    if validator in ('maxLength', 'minLength') and isinstance(instance, str):
        message = ('is ' + str(len(instance)) + ' characters; the ' + ('limit is ' if validator == 'maxLength' else 'minimum is ')
                   + str(exc.validator_value) + (' (split it or shorten it)' if validator == 'maxLength' else ''))
    elif validator in ('maxItems', 'minItems') and isinstance(instance, list):
        message = 'has ' + str(len(instance)) + ' items; the ' + ('limit' if validator == 'maxItems' else 'minimum') + ' is ' + str(exc.validator_value)
    elif validator == 'required' and isinstance(instance, dict):
        message = 'needs ' + ', '.join(key for key in exc.validator_value if key not in instance)
    elif validator in ('oneOf', 'anyOf') and isinstance(instance, dict) and all(set(row) == {'required'} for row in exc.validator_value):
        message = 'needs one of ' + ', '.join(' and '.join(row['required']) for row in exc.validator_value)
    else:
        message = ' '.join(str(exc.message).split())
        if isinstance(instance, str) and len(instance) > 60:
            message = message.replace(repr(instance), repr(instance[:40] + '…'))
        message = message[:240]
    return name + ' ' + path + ': ' + message + '. Call shape: ' + _schema_shape(name, schema)

REPO = Path(__file__).resolve().parents[3]
AUTO_FIELDS = {'expectedModified', 'revision', 'browserId', 'window_id', 'windowId',
               'pid', 'sessionId', 'element_token', 'snapshot_id', 'capture_id'}
# Of those, the ones that say which program, browser, session or window a call is about. One the caller names is the one
# it acts on: the last one looked at only fills in for a call that names none.
TARGET_FIELDS = frozenset({'sessionId', 'browserId', 'window_id', 'windowId', 'pid'})
ENDINGS = frozenset({'stop', 'close', 'end_session'})  # the last word of the tools that end what a target field names


def target_named(key, fields):
    """The target field a caller means by another spelling of it: session_id, SessionId or session for sessionId."""
    plain = lambda value: re.sub(r'[^a-z0-9]', '', value.lower())
    fields = sorted(fields)
    meant = [field for field in fields if plain(field) == plain(key)]
    return next(iter(meant or [field for field in fields if len(plain(key)) >= 3 and plain(field).startswith(plain(key))]), None)
REF = re.compile(r'[a-zA-Z]+[0-9]+$')
LEVELS = ('CL levels: 0 = the manual index (no layer); 1 = a layer\'s signatures; 2 = its signatures, checks and '
          'procedures (the fullest; higher numbers read as 2).')
MANUAL_A_LINE = (' A manual A line (A name(...)) declares an action and never runs: write the call itself, '
                 'e.g. files.mkdir(path="...").')


def model_value(value):
    """Hide transport fields; redact IDs only in observed accessibility trees.

    Ordinary note bodies, quoted control values, and business identifiers are
    data. Goal comparisons can repeat a tree outside its observation dictionary,
    so identify native tree strings before projecting the complete response.
    """
    native_text = {}
    def collect(item):
        if isinstance(item, dict):
            native = ('tree_markdown' in item or isinstance(item.get('elements'), list) and
                      any(isinstance(row, dict) and 'element_token' in row for row in item['elements']))
            if native:
                for key in ('text', 'tree_markdown'):
                    tree = item.get(key)
                    if isinstance(tree, str):
                        native_text[tree] = re.sub(r'("(?:[^"\\]|\\.)*")|((?<!\s)\s+id=\d+\b)',
                                                  lambda match: match.group(1) or '', tree)
            for child in item.values(): collect(child)
        elif isinstance(item, list):
            for child in item: collect(child)
    collect(value)
    def project(item):
        if isinstance(item, dict):
            return {key:project(child) for key,child in item.items()
                    if key not in IDENTIFIERS | AUTO_FIELDS | {'session'}}
        if isinstance(item, list): return [project(child) for child in item]
        if isinstance(item, str): return native_text.get(item, item)
        return item
    return project(value)


def unwrap(value):
    while isinstance(value, dict) and (isinstance(value.get('toolResult'), dict) or
                                      isinstance(value.get('result'), dict) and 'tool' in value):
        if value.get('ok') is False:
            if value.get('status') == 'approval_required':
                from ..runtime_diagnostics import waiting_words
                inner = value['toolResult'] if isinstance(value.get('toolResult'), dict) else value['result']
                return {'ok':False, 'status':'approval_required', 'error':waiting_words(value),
                        **{key:inner[key] for key in ('approvalId', 'projectApprovalId', 'projectApproval') if inner.get(key)}}
            failure = value.get('failure') if isinstance(value.get('failure'), dict) else {}
            reason = value.get('error') or failure.get('message') or 'Native tool failed'
            if ADMISSION_WAIT in str(reason):  # its lease gave up waiting, so the tool itself was never started
                return {'ok':False, 'status':'busy', 'executionStatus':'not_started', 'failure':deepcopy(failure),
                        'error':'it did not start: this PC had no free memory, processor or graphics card for it in the time it waits. Nothing ran; send the same line again'}
            return {'ok':False, 'status':value.get('status','fail'), 'error':reason, 'failure':deepcopy(value.get('failure'))}
        value = value['toolResult'] if isinstance(value.get('toolResult'), dict) else value['result']
    if isinstance(value,dict) and isinstance(value.get('structuredContent'),dict):
        if value.get('isError'): return {**value['structuredContent'],'ok':False,'status':'fail'}
        value = value['structuredContent']
    return value


class RanUnread(RuntimeError):
    """The change was made (or begun), and only keeping or reading its record failed. Never a refusal."""


# Per-call artifact folder from the host's resolved connected-chat record; never an action grant.
ARTIFACT_SCOPE: ContextVar = ContextVar('cl_artifact_scope', default=None)


class HostContext:
    def __init__(self, tools, dispatch, *, contracts=None, procedures=None, goals=None,
                 root=None, task_root=None, index=None, manual_view=None, awareness=None, types=None, procedure_aliases=None, readonly=None,
                 observation_mode='full', task_text=None, lesson_provider=None, memory_context=None):
        if observation_mode not in {'full', 'diff'}:
            raise ValueError('observation_mode must be full or diff')
        self.observation_mode = observation_mode
        self.tools = {row['name']: deepcopy(row) for row in tools}
        self.dispatch, self.contracts = dispatch, contracts or (lambda name: {})
        self.readonly_classifier = readonly
        self.procedures = procedures or {}
        self.procedure_aliases = procedure_aliases or {}
        self.root = Path(root).resolve() if root else None
        self.task_root = Path(task_root).resolve() if task_root is not None else self.root
        self.manual_view, self.awareness, self.types = manual_view, awareness, types or {}
        self.index = index or ['L ' + layer + ' v2 -- ' + layer for layer in sorted({self.layer(n) for n in self.tools})]
        if not any(line.startswith('L taste ') for line in self.index):
            self.index = [*self.index, 'L taste v1 -- render, compare, repair; host gates done']
        self.loaded, self.refs, self.latest, self.reads = set(), {}, {}, {}
        self.step_refusal = None  # (step, args) -> why a manual's step may not run for this chat (Protocol.step_refusal)
        self.own_ids = False  # a direct tool call names its own ids and targets (Protocol(beside=...)); a CL line uses refs
        self.counts, self.generations, self.identities, self.paused = {}, {}, {}, {}
        self.completed_procedures = {}
        self.goals, self.done_status = [], None
        self.default_goals = {}
        self.task_goals = []
        self.task_active = False
        self.completion_generation = 0
        self.done_generation = None
        self.goal_states = {}
        self.effect_bindings = {}
        self.pending_actions = {}
        self.goal_observers = {}
        self.subject_generations = {}
        self.observation_subjects = {}
        self.observation_states = {}
        self.observation_snapshots = {}
        self.observation_baselines = {}
        self.metrics = {'actions': 0, 'procedures': 0, 'checks': 0, 'I': 0, 'K': 0, 'Q': 0, 'goalRefusals': 0}
        # Changed deliverables are checked by every configured finishing skill before done().
        # Existing inputs belong to the reader, even when created immediately
        # before this task. Do not backdate the output gate into their lifetime.
        self.started = time.time()
        self.language_refusals = {}
        self.done_scan = None  # (completion generation, monotonic time, files, complete): done_files() once per done()
        from ..taste_gate import TasteGate
        self.taste = TasteGate(self.root, self.started)
        self.task_text, self.lesson_provider = task_text, lesson_provider
        self.laya_route_verdict = None
        self.laya_route_learned = False
        self.route_uses = {}  # the first success of each tool layer in this turn, until the turn ends
        self.memory_context = memory_context
        self.memory_packet = None
        self.memory_tokens = 0
        self.skill_receipts = {}
        self.output_paths, self.lesson_fires = [], set()
        self.lock = threading.RLock()
        for goal in ([goals] if isinstance(goals, (str, dict)) else goals or []):
            self.goal(goal)

    @staticmethod
    def layer(name):
        return name.removeprefix('neyvia.').split('.')[0]

    def cold_start(self):
        from .tokens import count_tokens, exact
        primer = (REPO / 'docs/standard/1.1/primer.md').read_text(encoding='utf-8').strip()
        measured = exact()  # shipped text is held to its limits by an exact count only: an estimate must not stop a chat
        if measured and count_tokens(primer) > 300:
            raise ValueError('R16: core primer exceeds 300 o200k tokens')
        if any(measured and count_tokens(line) > 20 or not line.startswith('L ') for line in self.index):
            raise ValueError('R16: each L0 line must be at most 20 tokens')
        packet = self.refresh_memory()
        if packet.get('section'):  # the only place where this host shows its recall to the agent
            from ..neyvia_memory_tools import write_given
            write_given(self.memory_context, packet['given'])
        return primer + '\n' + '\n'.join(self.index) + '\n' + self._lesson_context() + self._routed_layer_text() + packet.get('section', '')

    def refresh_memory(self, layer='', args=None):
        """One current projection. Source facts never become executable CL lines."""
        if self.memory_context is None or not self.task_text:
            return {}
        from ..memory_recall import recall, prompt_situation
        from ..cue_memory import CueMemoryStore
        situation = {'layer': layer}
        paths = []
        for key in ('path', 'from', 'to'):
            if isinstance((args or {}).get(key), str):
                try:
                    path = Path(args[key])
                    paths.append((path if path.is_absolute() else self.memory_context.project_path / path).resolve()
                                 .relative_to(self.memory_context.project_path).as_posix())
                except ValueError:
                    pass
        if paths:
            situation['files'] = paths
        packet = recall(self.memory_context, prompt_situation(self.task_text, **situation), destination=self.memory_context.channel)
        if self.memory_packet and packet.get('revocation') != self.memory_packet.get('revocation'):
            # Retire all old handles, including nested memory projections. The
            # original provider transcript cannot be unlearned by a store edit.
            self.refs.clear()
            self.reads.clear()
            self.latest.clear()
            self.completed_procedures.clear()
            self.identities.clear()
            self.effect_bindings = {key: value for key, value in self.effect_bindings.items() if not key.startswith('memory:')}
        self.memory_packet = packet
        self.memory_tokens += packet['tokens']
        from ..result_stamp import memory_packet as stamped_memory_packet
        return stamped_memory_packet(self, packet)

    def route(self, task_text=None):
        """LAYA's routing verdict for the task: {"route": "laya", "layer": name} when it confirms one layer, else None.
        Silent (no receipt, no call) when LAYA is not running, the task has no text, or routing is switched off."""
        text = task_text or self.task_text
        if not text or self.root is None or os.environ.get('NEYVIA_CL_LAYA_ROUTE', '1') == '0':
            return None
        try:
            from ..laya_hooks import laya_ready, route_layer
            if not laya_ready():
                return None
            verdict = route_layer(self.root, str(text))
            self.laya_route_verdict = verdict
        except Exception:
            return None
        return verdict if verdict.get('route') == 'laya' and self._layers_of(verdict.get('layer')) else None

    @staticmethod
    def _manual_tools():
        """The tool layers each manual works through: it is named after its subject ("image-studio" uses "image")."""
        from ..laya_hooks import load_vocab
        try:
            return load_vocab('tools')
        except TypeError:  # a LAYA that knows each manual only by its own name
            return {}

    def _layers_of(self, manual):
        """The tool layers of this chat that the manual is about; none when it says nothing about them."""
        known = {self.layer(n) for n in self.tools} | {'cua'}
        return [manual] if manual in known else [layer for layer in self._manual_tools().get(manual, ()) if layer in known]

    def _routed_layer_text(self):
        """Pre-load the routed layer's help so the model skips the lookup turn; empty when LAYA does not confirm."""
        verdict = self.route()
        if not verdict:
            return ''
        layer = verdict['layer']
        try:
            help_text = ''.join(self.help(one) for one in self._layers_of(layer))
            self.routed_by_laya = layer
            return '-- routed to layer ' + layer + ' by LAYA (verified learned route)\n' + help_text
        except Exception:
            return ''

    def _lesson_context(self, layer=None, level=1):
        from ..cl_deliverables import lesson_service
        service = lesson_service(getattr(self, 'lesson_root', self.root))
        if service is None:
            return ''
        manuals = ['skill:no-slop', 'skill:deliverables'] if layer is None else ['skill:' + ('no-slop' if layer == 'language' else layer)]
        rows = [row for manual in manuals for row in service.active_lines(manual=manual, task_id=getattr(self, 'task_id', None))]
        lines, fired = [], []
        for row in rows:
            kind, line = row.get('kind'), row.get('line', '')
            if kind == 'guidance':
                lines.append('F lesson.' + row['id'] + ' ' + json.dumps(line, ensure_ascii=False))
                fired.append(row['id'])
            elif layer and level == 2 and kind in {'judge', 'pitfall'}:
                lines.append(line)
        self.lesson_fires.update(fired)
        return '\n'.join(lines) + ('\n' if lines else '')

    def readonly(self, name, args=None):
        tool = self.tools.get(name)
        if tool and self.readonly_classifier is not None:
            return self.readonly_classifier(name, args or {})
        contract = self._contract(name) if tool and args is not None else {}
        if contract.get('mutating_factory'):
            return not contract['mutating_factory'](args)
        return bool(tool and tool.get('effect') not in {'~', '!'} and
                    tool.get('annotations', {}).get('readOnlyHint') is True)

    def _schema(self, name):
        tool = self.tools[name]
        return tool.get('inputSchema', tool.get('input_schema'))

    def _contract(self, name):
        return self.contracts(name) if callable(self.contracts) else self.contracts.get(name, {})

    def _auto(self, name):
        contract = self._contract(name)
        return {**{key: None for key in self._schema(name).get('properties', {}) if key in AUTO_FIELDS},
                **contract.get('auto', {})}

    def use_offline_guide(self, surface, receipt, goal=None):
        """Explicitly attach one reviewed first encounter. Never changes the tool registry."""
        from .teaching import restore
        self.offline_guide = None
        guide = restore(surface, receipt)
        if guide is None:
            return ""
        text = guide.load(goal)
        if text:
            self.offline_guide = (guide, dict(goal) if goal is not None else None)
        return text

    def help(self, layer, level=1):
        if type(level) is not int or level < 1: raise ValueError(LEVELS)
        if level > 2:
            # Agents ask for "the most detail" with a higher number; 2 already holds every check and procedure.
            return 'Q level ' + str(level) + ' reads as 2, the fullest level. ' + LEVELS + '\n' + self.help(layer, 2)
        if layer in {'audio','ears'}:
            from ..ears import MANUAL
            self.loaded.add(layer)
            return '\n'.join(line for line in MANUAL.read_text(encoding='utf-8').splitlines() if line.startswith(('L ','S ','M ','X ')))+'\n'
        if layer == 'taste':
            self.loaded.add(layer)
            return ('A taste.compare(a, b, brief={}) -- proven pairwise preference, otherwise unsure\n'
                    'A taste.picks(kind) -- normal-use picks and the live held-back check\n'
                    'A creative.sameness(kind) -- stored delivered-result variety\n'
                    'A taste.record_concept(record) -- before the first page write\n'
                    'A taste.record_research(rows) -- primary-source candidates before draft\n'
                    'A taste.record_repair(path, edits) -- attest mapped edits after workspace.patch\n'
                    'A taste.admit_lesson(id, evidence) -- C9 source and frozen-suite gate; task-local manual overlay\n'
                    'A taste.review(path) -- rendered facts and proven pairwise comparison\n'
                    'C done: unsilenced broken findings are clear; unusual and unproven taste never block\n'
                    'X unproven taste -> return unsure; retain every option and the owner pick\n')
        if self.manual_view:
            text = self.manual_view(layer, level)
            # Awareness is never pre-authored in model context.
            text = '\n'.join(line for line in text.splitlines() if not line.startswith(('I ', 'K ', 'Q ', '-- @')))
        else:
            text = self._signatures(layer)
        self.loaded.add(layer)
        return text.rstrip() + '\n' + self._lesson_context(layer, level)

    @staticmethod
    def says_something(text):
        """False when a help text holds no line of its own: the manual it was asked for does not exist or is empty."""
        return any(line.strip() and not line.startswith('M help("') for line in text.splitlines())

    def no_manual(self, layer):
        """The answer for a manual nobody can open: it says so, and names the calls and manuals closest to the word."""
        from difflib import get_close_matches
        from ..tool_intent import rank
        found = [row['call'] for row in rank([{'name': tool.get('registered', name), 'call': name, 'description': str(tool.get('description') or ''),
                                               'aliases': tool.get('aliases') or ()} for name, tool in self.tools.items()], str(layer), 5)]
        layers = list(dict.fromkeys(map(self.layer, self.tools)))
        near = ', '.join('help("' + name + '")' for name in dict.fromkeys([*get_close_matches(str(layer), layers, 2, 0.7), *map(self.layer, found)])
                         if name != layer)
        return ('Q no manual is called ' + json.dumps(str(layer), ensure_ascii=False) + ', so there is nothing to read here.'
                + (' Closest: ' + near + '.' if near else '') + ' help() lists them all.\n'
                + ''.join('A ' + _schema_shape(name.removeprefix('neyvia.'), self._schema(name)) + '\n' for name in found))

    def _help_call(self, action):
        """help() in every form agents write: help(), help("layer"), help("layer", 2), help(name="tool"),
        help("layer", "topic"), help(query="words"), describe(level=2, name="neyvia.x.y"). Never refuses."""
        args, layer, name, query, level = dict(action.arguments), None, None, None, None
        layer = args.pop('layer', None) or args.pop('manual', None) or args.pop('chapter', None)
        name = (args.pop('name', None) or args.pop('tool', None) or args.pop('action', None)
                or args.pop('procedure', None) or args.pop('id', None))
        query = args.pop('query', None) or args.pop('q', None) or args.pop('search', None) or args.pop('topic', None)
        level = args.pop('level', None)
        for value in action.positional:
            if isinstance(value, bool):
                continue
            if isinstance(value, int) and level is None:
                level = value
            elif isinstance(value, str):
                text = str(value).removeprefix('neyvia.')
                if layer is None and name is None:
                    if '.' in text: name = text
                    else: layer = text
                elif query is None:
                    query = text
        if isinstance(level, str) and level.strip().isdigit():
            level = int(level)
        elif isinstance(level, str):
            query, level = query or level, None
        if not isinstance(level, int) or isinstance(level, bool) or level < 0:
            level = None
        if name and not layer:
            name = str(name).removeprefix('neyvia.')
            layer = self.layer(name)
        if layer:
            layer = str(layer).removeprefix('neyvia.')
        index = '\n'.join(self.index) + '\n'
        offline = getattr(self, "offline_guide", None)
        if offline:
            guide, goal = offline
            if layer == guide.layer:
                section = query or ("overview" if level and level >= 2 else None)
                text = guide.load(goal, section)
                return (text or "Q no matching offline guide section") + "\n"
            if not layer and not query:
                index += "L " + guide.layer + " v1 -- offline practice, help by chapter\n"
        if not layer:
            if query:
                from ..tool_intent import rank
                # Ranked under the name each tool is registered by, the one its other words and its door are kept under.
                found = [row['call'] for row in rank([{'name': tool.get('registered', name), 'call': name, 'description': str(tool.get('description') or ''),
                                                       'aliases': tool.get('aliases') or ()} for name, tool in self.tools.items()], str(query), 5)]
                if found:
                    return ''.join('A ' + _schema_shape(name.removeprefix('neyvia.'), self._schema(name)) + ' -- '
                                   + ' '.join(str(self.tools[name].get('description') or '').split('. ')[0].split())[:140] + '\n' for name in found) + \
                           'Q the rest of ' + ', '.join('help("' + layer + '")' for layer in dict.fromkeys(map(self.layer, found))) + '\n'
                return 'Q nothing matches ' + json.dumps(str(query)) + '; all layers:\n' + index
            return index + 'Q help("layer") lists a layer\'s calls; help("layer", 2) adds checks and procedures\n'
        try:
            text = self.help(layer, max(1, level or (2 if name else 1)))
        except (KeyError, ValueError, FileNotFoundError) as exc:
            return ('Q no manual layer ' + json.dumps(layer) + ' (' + type(exc).__name__ + '); layers:\n' + index)
        if not self.says_something(text):
            return self.no_manual(layer)
        filters = [str(name).split('.')[-1]] if name else []
        if query:
            filters += [w for w in re.findall(r'[\w-]+', str(query).lower()) if len(w) > 2]
        if filters:
            lines = [line for line in text.splitlines() if any(f.lower() in line.lower() for f in filters)]
            if lines:
                return '\n'.join(lines) + '\n'
            return text + 'Q no line names ' + json.dumps(' '.join(filters)) + '; the whole layer is shown\n'
        return text

    def resolve_call(self, name, run, arguments=()):
        """(name, run as procedure) for a call as written. Fixes `run` on an action, a procedure without `run`, a
        neyvia. prefix and _/-/. spelling when exactly one call matches; otherwise refuses with the closest calls."""
        def procedure(candidate):
            return self._procedure_key(candidate) in self.procedures
        if (procedure(name) if run else name in self.tools):
            return name, run
        if run and name in self.tools:
            note('run is for procedures; treating ' + name + '(...) as an action call')
            return name, False
        if not run and procedure(name):
            note(name + ' is a procedure: ran it as run ' + name + '(...)')
            return name, True
        key = lambda value: re.sub(r'[^a-z0-9]', '', value.lower().removeprefix('neyvia.'))
        wanted = key(name)
        matches = {tool for tool in self.tools if key(tool) == wanted} | {proc for proc in self.procedures if key(proc) == wanted}
        if not matches and '.' not in name and arguments:
            # plan(mainChatId=..., goal=...) for main-chat-work.plan: a bare last segment naming exactly one call whose
            # fields include every argument given.
            def fields(item):
                if item in self.tools:
                    return set(self._schema(item).get('properties', {}))
                return set(self.procedures[self._procedure_key(item)].get('inputs', {}).get('properties', {}))
            matches = {item for item in [*self.tools, *self.procedures]
                       if key(item.rsplit('.', 1)[-1]) == wanted and set(arguments) <= fields(item)}
        if len(matches) == 1:
            found = matches.pop()
            as_procedure = found not in self.tools
            note('read ' + name + ' as ' + ('run ' if as_procedure else '') + found)
            return found, as_procedure
        short = name.removeprefix('neyvia.')
        pool = list(self.tools) + list(self.procedures)
        close = difflib.get_close_matches(short, pool, n=4, cutoff=0.62)
        layer = self.layer(short)
        if '.' in short:
            close += [item for item in pool if self.layer(item) == layer and item not in close][:max(0, 6 - len(close))]
        else:
            words = [word for word in re.split(r'[^a-z0-9]+', short.lower()) if len(word) > 2]
            close += [item for item in pool if item not in close and any(word in item.lower() for word in words)][:max(0, 6 - len(close))]
        shown = ', '.join(('run ' if item not in self.tools else '') + item + '(...)' for item in close[:6])
        kind = 'procedure' if run else 'action'
        raise ValueError('Unknown ' + kind + ': ' + name + '.' + (' Closest: ' + shown + '.' if shown else '')
                         + (' help("' + layer + '") lists that layer;' if '.' in short else ' help(query="' + short + '") searches;')
                         + ' help() lists the layers.')

    def _signatures(self, layer):
        def field_type(field):
            names = {'integer':'int', 'number':'num', 'boolean':'bool', 'array':'list', 'object':'dict', 'null':'None', 'string':'str'}
            kind = field.get('type')
            items = field.get('items') if isinstance(field.get('items'), dict) else {}
            size = field.get('minItems')
            if kind == 'array' and items.get('type') in {'number', 'integer'} and isinstance(size, int) and 1 < size <= 4 \
                    and field.get('maxItems') == size:
                # A fixed point or box ([x, y] fractions): "list" sent agents trying names and boxes (8 Dec, art.judge
                # focus). Bounded items show their range.
                low, high = items.get('minimum'), items.get('maximum')
                one = (f'{low}..{high}' if low is not None and high is not None else names[items['type']])
                return '[' + ', '.join([one] * size) + ']'
            return '|'.join(names.get(item, 'str') for item in kind) if isinstance(kind, list) else names.get(kind, 'str')
        lines = []
        for name, proc in self.procedures.items():
            if layer not in proc.get('layers', {self.layer(name)}): continue
            schema = proc['inputs']
            args = []
            for key, field in schema.get('properties', {}).items():
                arg = key + ('' if key in schema.get('required', []) else '?')
                if field.get('enum'): arg += ': ' + '|'.join(json.dumps(x) for x in field['enum'])
                elif field.get('type') != 'string': arg += ': ' + field_type(field)
                args.append(arg)
            own = self._own_bindings(proc)
            if own:
                # Its G reads results its own steps save, so the host checks it after the run; a caller G cannot copy it.
                lines.append('P ' + name + '(' + ', '.join(args) + ') checks its own G after its steps ('
                             + ', '.join(key + ' = its ' + tool + ' result' for key, tool in own.items()) + '): ' + proc['goal']
                             + '; write no G for it: run ' + name + '(...) then done("summary")')
            else:
                lines.append('P ' + name + '(' + ', '.join(args) + ') G: ' + str(proc['goal'] or 'fresh action effect predicates'))
            for choice, row in proc.get('choices', {}).items():
                lines.append('J ' + choice + ' ' + '|'.join(json.dumps(o) for o in row['options']) + ': ' + json.dumps(row['question']))
        for name in self.tools:
            contract, schema = self._contract(name), self._schema(name)
            if self.layer(name) != layer and layer not in contract.get('manual_layers', []): continue
            alias = {real: model for model, real in contract.get('aliases', {}).items()}
            args = ['window?: ref'] if contract.get('window_selection') else []
            for key, field in schema.get('properties', {}).items():
                if key in self._auto(name): continue
                param = alias.get(key, 'source' if key == 'from' else key)
                param += '' if key in schema.get('required', []) else '?'
                if key in contract.get('refs', []) or key == 'target' and not contract.get('literal_targets'): param += ': ref'
                elif field.get('enum'): param += ': ' + '|'.join(json.dumps(x) for x in field['enum'])
                elif field.get('type') != 'string': param += ': ' + field_type(field)
                args.append(param)
            lines.append('A ' + name + '(' + ', '.join(args) + ')' + ('' if self.readonly(name) else ' !'))
        return '\n'.join(lines)

    def _put(self, value, kind='h', layer=None, raw=None, subject=None):
        self.counts[kind] = self.counts.get(kind, 0) + 1
        alias = kind + str(self.counts[kind])
        self.refs[alias] = {'value': deepcopy(value), 'raw': deepcopy(raw if raw is not None else value),
                            'layer': layer, 'generation': self.generations.get(layer, 0),
                            'subject': subject,
                            'subjectGeneration': self.subject_generations.get(subject, 0)}
        return alias

    def _ref_current(self, alias, row):
        if not alias.startswith('e'): return True
        if row.get('subject') is not None:
            return row.get('subjectGeneration') == self.subject_generations.get(row['subject'], 0)
        return row['generation'] == self.generations.get(row['layer'], 0)

    def resolve(self, alias):
        row = self.refs.get(str(alias))
        if row is None: raise ValueError('Unknown live ref; available: ' + ', '.join(self.live_refs()))
        if not self._ref_current(str(alias), row):
            same = self._same_element(row)
            if same is not None:
                return deepcopy(same['raw'])
            current = []
            for live in self.live_refs():
                binding = self.refs[live]
                if live.startswith('e') and binding['layer'] == row['layer'] and binding.get('subject') == row.get('subject'):
                    element = binding['value']
                    label = element.get('label', element.get('name', '')) if isinstance(element, dict) else ''
                    current.append(live + ' ' + json.dumps(str(label)[:60], ensure_ascii=False))
            recovery = ('; current ' + str(row['layer']) + ' refs: ' + ', '.join(current[:8]) +
                        ('; more refs in the latest observation' if len(current) > 8 else '') +
                        '; use a current ref') if current else '; observe again'
            raise StaleHandleError('Element ref is stale' + recovery)
        return deepcopy(row['raw'])

    def _same_element(self, row):
        """The one current ref that is the same control as a stale one: same layer and subject, and the same node in
        the same document (nodeKey), or, when the observer has no node keys, the same page id, role and name. A G line
        observes afresh before its do line, so the ref the agent wrote one line earlier was always stale (11 Dec: every
        G-checked browser.action on the Wren composer failed with "Element ref is stale", e18 -> e44 -> e70)."""
        old = row.get('value')  # the element; 'raw' is its token
        if not isinstance(old, dict):
            return None
        def key(element):
            if not isinstance(element, dict):
                return None
            if element.get('nodeKey'):
                return ('node', element['nodeKey'])
            if element.get('id') is None:
                return None
            return ('id', str(element.get('id')), element.get('role'), element.get('name', element.get('label')))
        wanted = key(old)
        if wanted is None:
            return None
        matches = [binding for alias, binding in self.refs.items() if alias.startswith('e') and self._ref_current(alias, binding)
                   and binding['layer'] == row['layer'] and binding.get('subject') == row.get('subject')
                   and key(binding.get('value')) == wanted]
        return matches[0] if len(matches) == 1 else None

    def live_refs(self):
        return [alias for alias, row in self.refs.items() if self._ref_current(alias, row)]

    def _subject(self, layer, observer=None, args=None):
        """Observer identity and resolved inputs distinguish windows, notes and tabs."""
        stable = {key: value for key, value in (args or {}).items()
                  if key not in {'snapshot_id', 'capture_id', 'revision', 'expectedModified'}}
        return json.dumps([layer, observer or layer, stable], sort_keys=True,
                          ensure_ascii=False, separators=(',', ':'), default=str)

    def acknowledge_observations(self, state_refs=None, *, replace=False):
        """Advance delta baselines after delivery, never merely after observing.

        Pass the stateRef handles actually delivered to a model. With no argument
        acknowledge the current snapshots, suitable after context_snapshot().
        An older acknowledged snapshot cannot replace a newer baseline.
        replace=True means this list is the complete current model view; drop
        baselines compacted out of that view rather than issuing hidden deltas.
        """
        with self.lock:
            aliases = state_refs if state_refs is not None else [row['stateRef'] for row in self.observation_states.values()]
            if isinstance(aliases, str): aliases = [aliases]
            aliases = list(aliases)
            if any(alias not in self.observation_snapshots for alias in aliases):
                raise ValueError('Unknown observation stateRef in acknowledgement')
            if replace: self.observation_baselines = {}
            acknowledged = []
            for alias in aliases:
                row = self.observation_snapshots.get(alias)
                if row is None: raise ValueError('Unknown observation stateRef: ' + str(alias))
                old = self.observation_baselines.get(row['subject'])
                if old is None or row['sequence'] >= old['sequence']:
                    self.observation_baselines[row['subject']] = deepcopy(row)
                    acknowledged.append(alias)
            return acknowledged

    def context_snapshot(self, *, compact=False):
        """Current state and actionable refs, without replaying archival receipts.

        Compact snapshots retain each full state's project handle. Native refs
        remain explicit; the context builder refuses a budget too small for them.
        """
        with self.lock:
            states = []
            for row in self.observation_states.values():
                item = {key: deepcopy(row[key]) for key in ('observer', 'inputs', 'stateRef', 'sequence', 'subjectRef')}
                item['layer'] = row['layer']
                item['refs'] = {ref: row['refPaths'][ref] for ref in row['liveRefs'] if ref in self.refs and self._ref_current(ref, self.refs[ref])}
                if not compact: item['state'] = deepcopy(row['visible'])
                else:
                    item['read'] = 'project(' + row['stateRef'] + ')'
                states.append(item)
            live = {alias: {'layer': row['layer'], 'subjectRef': self.observation_subjects.get(row.get('subject')),
                            'role': row['value'].get('role', 'element'),
                            'label': row['value'].get('label', row['value'].get('name', ''))}
                    for alias, row in self.refs.items() if alias.startswith('e') and self._ref_current(alias, row)}
            windows = {alias: model_value(row['value']) for alias, row in self.refs.items() if alias.startswith('w')}
            return {'states': states, 'liveRefs': {**windows, **live},
                    'goals': list(dict.fromkeys([*self.task_goals, *self.goals])),
                    'doneStatus': self.done_status}

    def _goal_state_text(self):
        return ''.join(self._state(self.layer(name), value, observer=name, args=args)
                       for subject, value in self.goal_states.items()
                       for name, args in [self.goal_observers[subject]])

    def _model_arguments(self, args):
        visible = model_value(args or {})
        for key in ('target', 'window'):
            if key not in visible: continue
            alias = next((ref for ref, row in reversed(list(self.refs.items()))
                          if ref.startswith(('e', 'w')) and row['raw'] == args[key]), None)
            visible[key] = alias or 'host-bound target'
        return visible

    def _remember(self, name, args, value):
        layer = self.layer(name)
        self.latest[layer] = deepcopy(value)
        if isinstance(value, dict) and type(value.get('window_id')) is int:
            # The observed window outlives this observation: an action or a
            # verify result replaces latest but the agent still means that window.
            self.latest[layer + ':window'] = {'window_id': value['window_id']}
        self.reads[(name, json.dumps(args, sort_keys=True))] = deepcopy(value)

    def _observer(self, name, positional, kwargs):
        if not self.readonly(name): raise ValueError('Not a read-only observer: ' + name)
        contract = self._contract(name)
        def ref_argument(value):
            if isinstance(value, (dict, str, int)):
                # Native element tokens can be reused by later observations.
                # Bind their current published ref, never an older stale alias.
                for alias in reversed(self.live_refs()):
                    row = self.refs[alias]
                    if value == row['raw']:
                        self.resolve(alias)  # Retain the original stale-ref check.
                        return BareWord(alias)
            return value
        kwargs = {key: ref_argument(value) if key in contract.get('refs', []) or key == 'target' and not contract.get('literal_targets') else value
                  for key, value in kwargs.items()}
        positional = list(positional)
        if contract.get('window_selection') and positional:
            positional[0] = ref_argument(positional[0])
        action = Action(name, kwargs, positional)
        args, _ = self._arguments(action)
        if not self.readonly(name, args):
            raise ValueError('Observer arguments would mutate: ' + name)
        output = self.dispatch(name, args, action_id='')
        if isinstance(output, dict) and output.get('ok') is False:
            raise ValueError(str(output.get('error') or output.get('failure') or output.get('status') or output))
        value = unwrap(output)
        if isinstance(value, dict) and value.get('ok') is False: raise ValueError(str(value.get('error', value)))
        self._remember(name, args, value)
        subject = self._subject(self.layer(name), name, args)
        self.goal_states[subject] = deepcopy(value)
        self.goal_observers[subject] = (name, deepcopy(args))
        return value

    def evaluate(self, expression, environment=None):
        if isinstance(expression, dict): expression = expression['expression']
        bindings = {alias: self.resolve(alias) for alias in self.live_refs()}
        return evaluate_observer_goal(expression, self._observer, self.readonly, {**bindings, **(environment or {})}, self.types)

    @staticmethod
    def _goal_names(expression):
        try:
            return compile_goal(expression).names
        except ValueError:
            # Name inspection has historically accepted over-budget programs.
            return {node.id for node in ast.walk(ast.parse(expression, mode='eval')) if isinstance(node, ast.Name)}

    def completion_bindings(self):
        names = set()
        for expression in [*self.task_goals, *self.goals]:
            names.update(self._goal_names(expression))
        return {'refs': {alias: deepcopy(row) for alias, row in self.refs.items() if alias in names and row.get('layer') != 'memory'},
                'generations': deepcopy(self.generations), 'latest': deepcopy(self.latest),
                'counts': deepcopy(self.counts), 'effects':deepcopy({key: value for key, value in self.effect_bindings.items() if not key.startswith('memory:')}),
                'pendingActions':deepcopy(self.pending_actions), 'subject_generations':deepcopy(self.subject_generations)}

    def restore_completion_bindings(self, bindings):
        for key in ('refs', 'generations', 'latest', 'counts', 'subject_generations'):
            setattr(self, key, deepcopy(bindings.get(key, {})))
        self.effect_bindings = deepcopy(bindings.get('effects', {}))
        self.pending_actions = deepcopy(bindings.get('pendingActions', {}))

    def evaluate_effects(self, scope=None):
        """Recheck final requested effects, replacing superseded subject writes.

        ``scope``: an action-identity prefix; only effects and pending actions of those actions are judged (a
        procedure's G judges its own steps, not what earlier calls left in a reused interpreter; done() judges all)."""
        mine = lambda identity: scope is None or str(identity or '').startswith(scope)
        # A renderer may acknowledge after the dispatch reply. Recheck only
        # the saved effect binding; never re-dispatch an action to resume it.
        for identity, pending in list(self.pending_actions.items()):
            binding = pending.get('deferredEffect')
            if binding is None:
                continue
            contract = self._contract(binding['name'])
            rows = contract['checks_factory'](binding['args'])
            rows = [row for row in rows if row.get('effect')]
            try:
                passed = bool(rows) and all((row.get('deferred') or binding.get('unread')) and
                    row['check'](binding['args'], binding['value'], binding['before']) is True for row in rows)
            except Exception:
                passed = False
            if passed:
                self.effect_bindings[binding['subjectKey']] = {key: value for key, value in binding.items() if key != 'unread'}
                self.pending_actions.pop(identity, None)
        checks = [{'name':row['name'], 'passed':False, 'observed':False,
                   'reason': ('Permission preflight refused this action before execution; no approval request exists. '
                              + row['permissionRefusal'] if row.get('permissionRefusal') else
                              'It ran, but its result could not be read back. Look at it yourself, do not just run it again'
                              if row.get('unread') else
                              'Requested action has not passed its effect checks'), 'actionIdentity':identity,
                   **({'unread':True} if row.get('unread') else {})}
                  for identity,row in self.pending_actions.items() if mine(identity)]
        for binding in self.effect_bindings.values():
            if not mine(binding.get('action')): continue
            contract = self._contract(binding['name'])
            rows = contract['checks_factory'](binding['args']) if contract.get('checks_factory') else []
            rows = [row for row in rows if row.get('effect')]
            passed, error = False, None
            try:
                passed = bool(rows) and all(row['check'](binding['args'], binding['value'], binding['before']) for row in rows)
            except Exception as exc:
                error = str(exc)
            checks.append({'name':binding['name'], 'subjectKey':binding['subjectKey'], 'passed':bool(passed),
                           'observed':bool(rows), **({'observerError':error} if error else {})})
        return checks

    def _goal_feedback(self, checks):
        checks = model_value(checks)
        failures = [comparison for check in checks for comparison in check.get('comparisons', [])
                    if not comparison.get('passed')]
        failures += [{'observerError': error} for check in checks for error in check.get('observerErrors', [])]
        # A requested change whose effect is unchecked blocks done() too; name it, or the caller sees only "Q G []".
        failures += [{'action': check['name'], 'call': check['actionIdentity'], 'reason': check['reason']}
                     for check in checks if check.get('actionIdentity') and not check.get('passed')]
        detail = self._put(checks)
        compact = []
        for failure in failures[:8]:
            compact.append({key: (value[:240] + '...' if isinstance(value, str) and len(value) > 240 else value)
                            for key, value in model_value(failure).items()})
        text = 'Q G ' + json.dumps(compact, ensure_ascii=False, separators=(',', ':')) + ' detail=' + detail + '\n'
        unread = [check['actionIdentity'] for check in checks if check.get('unread') and not check.get('passed')]
        stuck = [failure['call'] for failure in failures if isinstance(failure, dict) and failure.get('call') and failure['call'] not in unread]
        if unread:
            text += ('Q ' + ', '.join(unread[:4]) + ' ran, but could not be read back, now either. Look at what it changed yourself; then '
                     'clear it with G- ' + unread[0] + ' and say in the summary what you saw\n')
        if stuck:
            text += ('Q each "call" above is a change you asked for that has not passed its checks: run it again until it '
                     'passes, or if it changed nothing withdraw it with G- ' + stuck[0] + ' (one line per call) and say so in '
                     'the summary\n')
        if not checks:
            text += 'Q nothing to check yet: write G: <observer read> for what must be true, then done("summary")\n'
        # Internal goal observers can invalidate UI tokens. Rebind and publish
        # their newest elements, so recovery never acts on hidden stale refs.
        text += self._goal_state_text()
        self.metrics['Q'] += 1
        return text

    def _language_gate(self, summary):
        """Configured CL skills on the done() summary and the task's changed deliverables.

        Returns (verdict, CL lines): True clean, False refused, None not run. A block hit refuses done();
        the same unchanged hits refused twice pass the third time with a Q line, so a quoted source can't trap a run."""
        if os.environ.get('NEYVIA_LANGUAGE_GATE', '1') == '0':
            return None, ''
        self.skill_receipts, self.output_paths = {}, []
        try:
            from ..cl_deliverables import configured_gate
            scope = ARTIFACT_SCOPE.get()
            result = configured_gate(Path(scope).resolve() if scope else self.task_root, self.started, summary, self.task_text, lesson_provider=self.lesson_provider,
                                     task_id=getattr(self, 'task_id', None), lesson_root=getattr(self, 'lesson_root', self.root),
                                     artifacts=self.done_files())
        except Exception as exc:
            return False, 'X skills unavailable ' + json.dumps(str(exc)[:160]) + ' -> repair the configured gate\n'
        return self._language_verdict(result)

    def done_files(self, suffixes=None):
        """The files done()'s checks read: (paths newest first, sweep complete).

        Exact part: every file this task's CL changes wrote (the I line's wrote list) or named in their results,
        changed since the task started; a written folder is listed to a small bound. Sweep part: one time-boxed
        walk of the chat's own folder (the call's artifact scope, or a task root that is not the service root)
        for files written outside CL. The service root itself is never walked: it took 2-4 min under
        protocol.lock (7 Dec) and its files belong to other writers. One done() computes this once."""
        scope = ARTIFACT_SCOPE.get()
        folder = Path(scope).resolve() if scope else (self.task_root if self.task_root and self.task_root != self.root else None)
        key = (self.completion_generation, str(folder))  # a shared owner host serves several chats' folders
        scan = self.done_scan
        if scan is None or scan[0] != key or time.monotonic() - scan[1] > 30:
            from ..neyvia_language import _ALL_SUFFIXES, done_sweep, task_artifacts
            written = []
            for path in self._written_paths():
                if path.is_dir():
                    inside, _ = task_artifacts(path, self.started, budget=4000, suffixes=_ALL_SUFFIXES, seconds=1.0)
                    written.extend(inside)
                else:
                    written.append(path)
            swept, complete = done_sweep(folder, self.started) if folder else ([], True)
            files = list(dict.fromkeys([*written, *swept]))
            scan = self.done_scan = (key, time.monotonic(), files, complete)
        files, complete = scan[2], scan[3]
        if suffixes is not None:
            files = [path for path in files if path.suffix.lower() in suffixes]
        return list(files), complete

    def _written_paths(self):
        """Existing files and folders this task's CL changes wrote, changed since the task started.

        App state (hidden, dependency and build folders under the service or task root) stays out, as the
        folder walk always kept it out: a job's own receipts are not the task's deliverables."""
        from ..neyvia_language import SKIP_DIRS
        found, budget = [], [400]
        bases = [base for base in dict.fromkeys([self.task_root, self.root]) if base is not None]

        def hidden(path):
            for base in bases:
                try:
                    parts = path.relative_to(base).parts[:-1]
                except ValueError:
                    continue
                return any(part in SKIP_DIRS or part.startswith('.') for part in parts)
            return False

        def add(candidate):
            if not isinstance(candidate, str) or not candidate or len(candidate) > 400 or '\n' in candidate:
                return
            try:
                path = Path(candidate)
                if not path.is_absolute():
                    if self.root is None or not ('/' in candidate or '\\' in candidate or '.' in candidate):
                        return
                    path = self.root / path
                path = path.resolve()
                if not hidden(path) and path.stat().st_mtime >= self.started:
                    found.append(path)
            except (OSError, ValueError):
                return

        def strings(value, depth=0):
            if budget[0] <= 0 or depth > 6:
                return
            if isinstance(value, str):
                budget[0] -= 1
                if os.path.isabs(value):
                    add(value)
            elif isinstance(value, dict):
                for item in value.values():
                    strings(item, depth + 1)
            elif isinstance(value, (list, tuple)):
                for item in value[:200]:
                    strings(item, depth + 1)

        for row in list(self.identities.values()):
            value = row.get('value') if isinstance(row, dict) else None
            if not isinstance(value, dict) or not value.get('ok') or not value.get('name'):
                continue
            args = value.get('arguments') if isinstance(value.get('arguments'), dict) else {}
            resources = self._contract(value['name']).get('resources')
            try:
                paths = resources(args) if callable(resources) else resources or [str(args[k]) for k in ('path', 'from', 'to', 'out') if args.get(k)]
            except Exception:
                paths = []
            for path in paths or []:
                add(str(path))
            strings(unwrap(value.get('result')))
        return list(dict.fromkeys(found))

    def _language_verdict(self, result):
        self.metrics['languageBlocking'] = result['blocking']
        self.metrics['languageWarnings'] = result['warnings']
        self.skill_receipts = result['reports']
        self.output_paths = result['files']
        self.lesson_fires.update(result['lessonFires'])
        if not result['blocking']:
            return True, result['cl']
        key = json.dumps(result['signature'])
        count = self.language_refusals.get(key, 0) + 1
        self.language_refusals[key] = count
        # A repeated identical refusal is accepted only when every blocking hit is cited text (quote, code, blockquote):
        # a quoted source must not trap a run, but the agent's own words never pass on a retry counter (audit F9).
        hits = []
        for entry in result['signature']:
            try: hits.append(json.loads(entry)[2])
            except Exception: hits.append({})
        if count >= 3 and hits and all(isinstance(hit, dict) and hit.get('quoted') for hit in hits):
            return True, result['cl'] + 'Q language unresolved block:' + str(result['blocking']) + ' accepted: every hit is quoted source text\n'
        self.metrics['languageRefusals'] = self.metrics.get('languageRefusals', 0) + 1
        return False, result['cl'] + 'Q language rewrite the lines above in the files (or the summary), then done() again\n'

    def goal(self, expression):
        if isinstance(expression, dict): expression = expression['expression']
        expression = self._goal_windows(expression)
        self.invalidate_done()
        self.goal_states = {}
        try:
            try:
                checked = self.evaluate(expression)
            except ValueError as exc:
                prefix = 'Goals may call only grounded read-only observers: '
                if not str(exc).startswith(prefix):
                    raise
                written = str(exc)[len(prefix):]
                key = lambda value: re.sub(r'[^a-z0-9]', '', value.lower().removeprefix('neyvia.'))
                found = [tool for tool in self.tools if key(tool) == key(written) and self.readonly(tool)] if written else []
                if len(found) != 1:
                    observers = [tool for tool in self.tools if written and self.layer(tool) == self.layer(written.removeprefix('neyvia.'))
                                 and self.readonly(tool)][:6]
                    raise ValueError(str(exc) + '. A G may call observers (reads) only, plus len/count/matches'
                                     + ('; observers here: ' + ', '.join(observers) if observers else '')
                                     + '. To check what an action did, read its result back with an observer, e.g. '
                                     'G: workspace.read(path="out.txt")["content"] != "".') from None
                expression = re.sub(r'(?<![\w.])' + re.escape(written) + r'(?=\s*\()', found[0], expression)
                note('read ' + written + ' as ' + found[0] + ' in the G')
                checked = self.evaluate(expression)
        except ValueError as exc:
            missing = str(exc).removeprefix('Unknown goal binding: ')
            owners = [key for key, proc in self.procedures.items() if missing in self._own_bindings(proc)][:2]
            if missing != str(exc) and not owners:
                raise ValueError(str(exc) + '. A G sees observers, not names from earlier lines: write the observer call '
                                 'itself in the G, e.g. G: ' + ('agents.work_state(...)["status"] != "not_started"'
                                 if 'agents' in expression else 'workspace.read(path="out.txt")["content"] != ""')
                                 + '. Refs such as h1 are saved results, not live reads.') from None
            if missing == str(exc) or not owners: raise
            # Still refused: the name is a result a procedure saves during its run, so it cannot exist before it.
            raise ValueError(str(exc) + '. ' + missing + ' is saved by a step inside ' + ' / '.join(owners)
                             + ' and exists only when that procedure checks its own G after its steps. Write no G for it: run '
                             + owners[0] + '(...) then done("summary"); or state a G that reads an observer with values you already have.') from exc
        if not checked['observed']:
            raise ValueError('G must read a grounded observer: done() re-reads the world through the observer calls in '
                             'each G, so a G without one (1 == 1, a ref like h1) checks nothing. Write the read itself, '
                             'e.g. G: workspace.read(path="out.txt")["content"] != "". If nothing needs to be true, '
                             'skip G: done("summary") passes when no change was made.')
        self.goals.append(expression)
        return checked

    def withdraw_goals(self, selector):
        """Remove authored goals that match the exact expression or a bare observer tool such as timer.read.

        Goals are acceptance checks, so withdrawal is explicit and reported. Task goals are never removable,
        and done() with no remaining goal and no observed effect still refuses, so withdrawing cannot turn an
        unchecked task into a pass.
        """
        text = str(selector or '').strip()
        if not text: raise ValueError('G- needs the goal expression or observer tool to withdraw')
        tool = text[:-2] if text.endswith('()') else text
        bare = bool(tool) and tool[-1:].isalnum() and all(ch.isalnum() or ch in '._' for ch in tool)

        def matches(goal):
            if goal == text: return True
            return bare and goal.startswith(tool + '(')

        removed = [goal for goal in self.goals if matches(goal)]
        # A requested change that failed or ran nothing waits in done() forever unless redone; the agent may also
        # withdraw it by its call id (Q G shows "call"), which reports it as not done instead of verified.
        dropped = [identity for identity in self.pending_actions
                   if identity == text or identity.startswith(text.rstrip(':') + ':')]
        if dropped:
            ran = all(self.pending_actions[identity].get('unread') for identity in dropped)
            for identity in dropped:
                self.pending_actions.pop(identity, None)
            self.metrics['withdrawnActions'] = self.metrics.get('withdrawnActions', 0) + len(dropped)
            self.invalidate_done()
            note('withdrew ' + str(len(dropped)) + ' requested action' + ('s' if len(dropped) > 1 else '')
                 + ' (' + ', '.join(dropped[:4]) + '); say in the done summary '
                 + ('that it ran and what you saw of it' if ran else 'that it was not done'))
            if not removed:
                return dropped
        if not removed:
            raise ValueError('G- matched no authored goal: ' + text + '. Current goals: '
                             + ('; '.join(self.goals) or 'none') + '. Task goals are not removable')
        self.invalidate_done()
        self.goal_states = {}
        self.goals = [goal for goal in self.goals if goal not in removed]
        for subject, expression in list(self.default_goals.items()):
            if expression in removed: self.default_goals.pop(subject, None)
        return removed

    def _own_bindings(self, proc):
        """Saved step results a procedure's own G reads ({name: step tool}); they are bound only by its run."""
        saved = {step['save']: step.get('tool') or 'step' for step in proc.get('steps', []) if step.get('save')}
        if not saved or not proc.get('goal'): return {}
        try: names = self._goal_names(proc['goal'])
        except SyntaxError: return {}
        return {key: tool for key, tool in saved.items() if key in names}

    def _goal_windows(self, expression):
        """window=w3 in a G becomes window=<its window id>: done() re-checks the G after the ref has gone, and the check
        failed with "window requires a live window ref" though every cell had been read back (12 Dec, L5a)."""
        def swap(match):
            row = self.refs.get(match.group(2))
            value = row.get('raw') if isinstance(row, dict) else None
            ident = value.get('windowId', value.get('window_id')) if isinstance(value, dict) else None
            return match.group(1) + str(int(ident)) if isinstance(ident, (int, str)) and str(ident).isdigit() else match.group(0)
        return re.sub(r'(\bwindow\s*=\s*)@?(w\d+)\b', swap, expression) if isinstance(expression, str) else expression

    def invalidate_done(self):
        self.task_active = True
        self.completion_generation += 1
        self.done_status = None
        self.done_generation = None

    def _named_target(self, key, given, field):
        """The id a caller names itself: the id as given, or the one behind a ref such as w1."""
        if isinstance(given, (BareWord, Handle)):
            given = self.resolve(str(given).lstrip('@'))
        while isinstance(given, dict):
            given = self._target_in(given, key)
            if given is None: raise ValueError(key + ': that ref holds no ' + key)
        kind = field.get('type')
        if kind == 'integer' and isinstance(given, str) and given.strip().isdigit(): return int(given)
        return str(given) if kind == 'string' and type(given) is int else given

    @staticmethod
    def _target_in(row, key):
        """Which program, browser, session or window a reading is about; None when it does not say."""
        if not isinstance(row, dict): return None
        if key in {'window_id', 'windowId'}: return row.get('window_id', row.get('windowId'))
        if key != 'sessionId': return row.get(key)
        session = row.get('sessionId', row.get('session'))
        return session.get('sessionId', session.get('id')) if isinstance(session, dict) else session or row.get('id')

    def _arguments(self, action, *, internal=False, environment=None):
        name, schema = action.name, self._schema(action.name)
        own = internal or self.own_ids
        contract, autos = self._contract(name), self._auto(name)
        aliases = {'source': 'from'} if 'from' in schema.get('properties', {}) else {}
        aliases.update(contract.get('aliases', {}))
        exposed = [key for key in schema.get('properties', {}) if key not in autos]
        args = {aliases.get(k, k): v for k, v in action.arguments.items()}
        positional = list(action.positional)
        if contract.get('window_selection') and positional:
            if 'window' in args: raise ValueError('Duplicate argument: window')
            args['window'] = positional.pop(0)
        selected_window = None
        if contract.get('window_selection') and 'window' in args:
            value = args.pop('window')
            if isinstance(value,(BareWord,Handle)) or isinstance(value,str) and value in self.live_refs():
                selected_window = self.resolve(str(value).lstrip('@'))
            elif isinstance(value,int) and not isinstance(value,bool) or isinstance(value,str) and value.isdigit():
                # A window by its id: what a G keeps of a w ref (goal below), so done() can still check it later.
                selected_window = {'windowId': int(value)}
            if not isinstance(selected_window,dict): raise ValueError('window requires a live window ref')
        expected = len(action.arguments) + (1 if contract.get('window_selection') and action.positional else 0)
        if len(args) + (1 if selected_window else 0) != expected: raise ValueError('Duplicate alias and real argument')
        properties = schema.get('properties', {})
        if (len(positional) == 1 and isinstance(positional[0], dict) and not args and exposed
                and properties.get(exposed[0], {}).get('type') != 'object' and set(positional[0]) & set(properties)):
            # terminal.exec({"command": ...}): one JSON object of the arguments, as in a JSON tool call.
            args = {aliases.get(k, k): v for k, v in positional.pop(0).items()}
            note(name + '({...}) is written ' + name + '(field=value, ...); read the object as the arguments')
        # Positional values fill the fields not already named, in signature order (agents mix the two freely).
        free = [key for key in exposed if key not in args]
        if len(positional) > len(free):
            raise ValueError('Too many positional arguments for ' + name + ': ' + str(len(positional)) + ' given, '
                             + str(len(free)) + ' free. Call shape: ' + _schema_shape(name, schema))
        for key, value in zip(free, positional):
            args[key] = value
        supplied = {}
        if not own:
            for key in [key for key in args if key not in properties]:
                field = target_named(key, TARGET_FIELDS & set(autos) - set(args))
                if field:
                    args[field] = args.pop(key)
                    note(name + ': read ' + key + '= as ' + field + '=')
            for key in sorted(set(args) & (set(autos) | AUTO_FIELDS)):
                if key in autos or key not in properties:
                    # The host fills these itself; an agent's copy is kept only as a fallback for reads.
                    supplied[key] = args.pop(key)
            # A field written in another case or separator style (max_chars for maxChars) or cut short (tab for tabId)
            # is that field. Nothing looser: no_candidates must never become candidates.
            plain = lambda value: re.sub(r'[^a-z0-9]', '', value.lower())
            for key in [key for key in args if key not in properties]:
                options = [field for field in properties if field not in args and field not in autos]
                guess = [field for field in options if plain(field) == plain(key)]
                if not guess and len(plain(key)) >= 3:
                    guess = [field for field in options if plain(field).startswith(plain(key))]
                if len(guess) == 1:
                    args[guess[0]] = args.pop(key)
                    note(name + ': read ' + key + '= as ' + guess[0] + '=')

        if name == 'cua.action' and isinstance(args.get('args'), dict) and 'element' in args['args']:
            nested = dict(args['args'])
            if 'element_token' in nested: raise ValueError('Supply either element or element_token, not both')
            nested['element_token'] = nested.pop('element')
            args['args'] = nested
        flags = []
        def bind(value, field, key):
            if not own and name == 'cua.action' and key == 'element_token':
                alias = str(value).lstrip('@')
                row = self.refs.get(alias)
                if not isinstance(value, (BareWord, Handle)) or not alias.startswith('e') or not row or row['layer'] != 'cua':
                    raise ValueError('Native element requires a fresh cua e-ref from cua.inspect(window); use args={element:e1, value:"text"}')
                return self.resolve(alias)
            if not own and key in AUTO_FIELDS:
                raise ValueError(key + ': Neyvia fills this one in, so leave it out' + ('; name the window with window=w1, a ref from cua.windows()'
                                 if key in {'window_id', 'windowId', 'pid'} else ''))
            if (name in {'perception.act', 'perception.until'} and key in {'control', 'destination', 'enabled'}
                    and isinstance(value, BareWord) and re.fullmatch(r'u[0-9a-f]{16}', str(value))):
                return str(value)
            if isinstance(value, BareWord):
                if internal and environment is not None and str(value) in environment: return environment[str(value)]
                if REF.fullmatch(str(value)): return self.resolve(value)
                raise ValueError('Bare identifiers are refs, strings must be quoted: ' + str(value))
            if isinstance(value, Handle): return self.resolve(str(value).lstrip('@'))
            if key in contract.get('refs', []) or key == 'target' and not contract.get('literal_targets'):
                if isinstance(value, str) and value in self.refs:
                    flags.append('quoted-ref')
                    return self.resolve(value)
                if not own: raise ValueError(key + ' takes a ref from a read you just made (like e1), not '
                                             + {'dict': 'an object', 'str': 'text', 'list': 'a list'}.get(type(value).__name__, 'a value')
                                             + '; you have: ' + (', '.join(self.live_refs()) or 'none yet'))
            if isinstance(value, dict): return {k: bind(v, field.get('properties', {}).get(k, {}), k) for k, v in value.items()}
            if isinstance(value, list): return [bind(v, field.get('items', {}), key) for v in value]
            if isinstance(value, Action): raise ValueError('Nested calls are not arguments')
            return value
        # A field this tool does not have is named below, so its value is not read as a ref first.
        args = {key: value if key not in properties and isinstance(value, (dict, list)) else bind(value, properties.get(key, {}), key)
                for key, value in args.items()}
        # A relative path means the caller's folder, for the call and for the checks that read it back (caller_paths.py).
        from ..caller_paths import full_paths
        args, read_from = full_paths(name, schema, args, own=self.root)
        for line in read_from:
            note(name + ': read ' + line)
        for key, field in schema.get('properties', {}).items():
            if key not in args and 'default' in field: args[key] = deepcopy(field['default'])
        reading, named = None, {}
        for key in sorted(TARGET_FIELDS & set(autos)) if not self.own_ids else ():
            given = supplied.get(key, args.get(key) if internal else None)
            if given in (None, '') or autos[key] is not None and key not in contract.get('targets', ()):
                continue  # nothing named, or a field that always means this chat itself
            supplied.pop(key, None)
            args[key] = named[key] = self._named_target(key, given, properties[key])
            chosen = self._target_in(selected_window, key) if selected_window else None
            if key in {'window_id', 'windowId'} and chosen is not None and str(chosen) != str(named[key]):
                raise ValueError('window= and ' + key + '= name two different windows; give one of them')
        # A reading of another program, browser or window says nothing about the one named here.
        seen = {key: self._target_in(self.latest.get(self.layer(name)), key) for key in named}
        elsewhere = any(seen[key] is not None and str(seen[key]) != str(value) for key, value in named.items())
        for key, rule in autos.items():
            if key in named or self.own_ids and key in args:
                continue
            if key in supplied:
                reading = self.readonly(name, args) if reading is None else reading
                if reading:
                    # A read may name what it reads (another chat's sessionId for history.recall): use the agent's value.
                    args[key] = supplied.pop(key)
                    continue
            if callable(rule): args[key] = rule(args, self.latest.get(self.layer(name)))
            elif isinstance(rule, str):
                args[key] = self.evaluate(rule.removeprefix('auto(').removesuffix(')') if rule.startswith('auto(') else rule, args)['value']
            elif key == 'expectedModified':
                if args.get('path'):
                    observer = name.rsplit('.', 1)[0] + '.read'
                    prior = self.reads.get((observer, json.dumps({'path': args['path']}, sort_keys=True)))
                    if not isinstance(prior, dict) or 'modified' not in prior:
                        try: prior = self._observer(observer, [], {'path': args['path']})
                        except (OSError, ValueError):
                            # Creating a missing note has no previous CAS stamp.
                            prior = None
                    if prior is not None:
                        if 'modified' not in prior:
                            raise ValueError('Fresh Notes observer has no native CAS stamp')
                        args[key] = prior['modified']
            else:
                latest = {} if elsewhere else self.latest.get(self.layer(name), {})
                candidates = selected_window or latest
                if elsewhere and key in supplied: args[key] = supplied.pop(key)
                elif isinstance(candidates,dict) and key in candidates: args[key] = candidates[key]
                elif key == 'window_id' and isinstance(candidates,dict) and 'windowId' in candidates: args[key] = int(candidates['windowId'])
                elif key == 'sessionId' and isinstance(latest,dict) and isinstance(latest.get('session'),str): args[key] = latest['session']
                elif key == 'sessionId' and isinstance(latest,dict) and isinstance(latest.get('session'),dict) and latest['session'].get('id'):
                    args[key] = str(latest['session']['id'])  # cua.state reads its session as an object
                elif key == 'sessionId' and isinstance(supplied.get(key), str) and supplied[key]:
                    # 11 Dec: a Claude chat started its agent desktop through tools_call, then every CL cua.action lost
                    # the session ("the host fills sessionId itself") and Excel never launched. The service still
                    # checks that the session belongs to this chat, so the agent's own id is safe to use here.
                    args[key] = supplied.pop(key)
                elif isinstance(latest,dict) and isinstance(latest.get('windows'),list) and len(latest['windows'])==1 and key in latest['windows'][0]: args[key] = latest['windows'][0][key]
                elif key == 'window_id' and not elsewhere and isinstance(self.latest.get(self.layer(name) + ':window'), dict): args[key] = self.latest[self.layer(name) + ':window']['window_id']
                elif key in schema.get('required', []):
                    observers = [tool for tool in self.tools if self.layer(tool) == self.layer(name) and tool != name
                                 and tool.rsplit('.', 1)[-1] in {'state', 'inspect', 'list', 'windows', 'status', 'observe'}]
                    raise ValueError('Observe before host can fill ' + key + ': the host takes ' + key + ' from a fresh '
                                     + self.layer(name) + ' observation. Call ' + (observers[0] + '(...)' if observers else
                                     'the layer\'s state/inspect observer') + ' first, then ' + name + '(...) without ' + key + '.')
        if not own and name.rsplit('.', 1)[-1] in ENDINGS and not named and not selected_window:
            # Something was said about which one to end, in a field this tool does not have. The last one looked at may
            # be another, and ending it cannot be taken back.
            latest = self.latest.get(self.layer(name))
            empty = [key for key in sorted(TARGET_FIELDS & set(autos)) if supplied.get(key) == '']
            if empty: raise ValueError(name + ': ' + empty[0] + ' is empty, so it does not say which one you mean. Name it, or leave '
                                       + empty[0] + ' out for the one you looked at last.')
            lost = [key for key in args if key not in properties] + [key for key, value in supplied.items()
                    if key not in properties and value not in (None, '') and str(value) != str(self._target_in(latest, key))]
            if lost:
                raise ValueError(name + ' has no field ' + ', '.join(sorted(lost)) + ', so it is not clear which one you mean. Name it: '
                                 + ' or '.join(key + '="..."' for key in sorted(TARGET_FIELDS & set(autos))))
        if supplied:
            note(name + ': the host fills ' + ', '.join(sorted(supplied)) + ' itself; your value was not needed')
            if str(supplied.get('sessionId') or args.get('sessionId')) != str(args.get('sessionId')):
                note(name + ' works on this chat only; the other sessionId you gave was not used')
        for key, field in schema.get('properties', {}).items():
            value = args.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                # A number past its limit means "as much as allowed": use the limit and say so.
                if 'maximum' in field and value > field['maximum']:
                    args[key] = field['maximum']
                    note(name + ': ' + key + '=' + str(value) + ' is above the limit; used ' + str(field['maximum']))
                elif 'minimum' in field and value < field['minimum']:
                    args[key] = field['minimum']
                    note(name + ': ' + key + '=' + str(value) + ' is below the limit; used ' + str(field['minimum']))
        try:
            Draft202012Validator(schema).validate(args)
        except ValidationError as exc:
            # An input under a near name (text for body) is read as a direct call reads it, and only when that makes
            # the whole call valid; nothing is invented, and what a call may do is never read loosely (tool_doors.fit).
            from types import SimpleNamespace
            from ..tool_doors import read_arguments
            read, said = ({}, []) if own else read_arguments(
                SimpleNamespace(name=name, input_schema=schema, mutability_class='read' if self.readonly(name, args) else 'change'), args)
            if not said:
                raise ValueError(schema_error(name, schema, exc)) from None
            args = read
            note(name + ': read ' + ', '.join(said))
        strange = [] if own or not properties else [key for key in args if key not in properties]
        if strange:  # the tool takes the call and passes over them: the caller must not think they counted
            note(name + ' has no field ' + ', '.join(strange) + '; it takes ' + ', '.join(field for field in properties if field not in autos))
        return args, flags

    def _state(self, layer, value, *, observer=None, args=None):
        subject = self._subject(layer, observer, args)
        if subject not in self.observation_subjects:
            self.observation_subjects[subject] = 'o' + str(len(self.observation_subjects) + 1)
        # A native observation invalidates refs for its window/tab even when
        # produced by a mutation's observer rather than a direct observer call.
        selection = {key: (args or {}).get(key, value.get(key))
                     for key in ('window_id', 'windowId', 'browserId', 'sessionId', 'path')
                     if isinstance(value, dict) and (args or {}).get(key, value.get(key)) is not None}
        ref_subject = None
        if self.observation_mode == 'diff':
            target = (args or {}).get('target')
            target_scope = next((row.get('subject') for ref, row in reversed(self.refs.items())
                                 if ref.startswith('e') and row['raw'] == target and row.get('subject')), None) if target is not None else None
            ref_subject = target_scope or self._subject(layer, 'native', selection or args)
        self.generations[layer] = self.generations.get(layer, 0) + 1
        if isinstance(value, dict) and isinstance(value.get('elements'), list):
            self.subject_generations[ref_subject] = self.subject_generations.get(ref_subject, 0) + 1
        alias = self._put(value, layer=layer)
        lines = []
        current_refs = []
        ref_paths = {}
        # Project transport fields and native IDs once. The diff view needs the
        # exact snapshot and live UI refs, never a discarded full codec table.
        visible = model_value(value)
        if isinstance(visible, dict):
            # The M line carries the stamp, and an unknown screen state says nothing.
            visible = {key: item for key, item in visible.items() if key not in {'resultStamp', 'uiVisibility', 'whatPersonSees'}}
        full = self.observation_mode == 'full'
        watch_stream = observer in {'perception.watch', 'perception.watch_read'} and isinstance(value, dict) and 'batches' in value
        if watch_stream:
            lines.append('S perception ' + alias + ' ' + json.dumps({k: value.get(k) for k in (
                'watch', 'size', 'active', 'cursor', 'latest', 'lost', 'lateFrames', 'worstAttemptMs', 'rules', 'error', 'ready', 'capture', 'result') if k in value}, separators=(',', ':')))
            for batch in value['batches']:
                lines.extend(batch['lines'])
        elif isinstance(value,dict) and isinstance(value.get('windows'),list):
            if full: lines.append('S '+layer+' '+alias+' #'+str(len(value['windows']))+' [title process ref]')
            for index, row in enumerate(value['windows']):
                ref = next((key for key, binding in self.refs.items()
                            if key.startswith('w') and binding['layer'] == layer and binding['raw'] == row), None)
                ref = ref or self._put(row,'w',layer)
                current_refs.append(ref)
                ref_paths[ref] = '/windows/' + str(index)
                if full: lines.append('E '+json.dumps(row.get('title',''))+' '+json.dumps(row.get('process',row.get('processName','')))+' '+ref)
        elif isinstance(value, dict) and isinstance(value.get('elements'), list):
            if full: lines.append('S ' + layer + ' ' + alias + ' #' + str(self.generations[layer]) + ' [role label ref value]')
            for index, row in enumerate(value['elements']):
                token = row.get('element_token', row.get('target', row.get('id')))
                if token is None: continue
                ref = self._put(row, 'e', layer, token, subject=ref_subject)
                current_refs.append(ref)
                ref_paths[ref] = '/elements/' + str(index)
                if full:
                    lines.append('E ' + json.dumps(row.get('role', 'element')) + ' ' + json.dumps(row.get('label', row.get('name', ''))) + ' ' + ref + ' value=' + json.dumps(row.get('value', ''), ensure_ascii=False))
            if full:
                extra = {k:v for k,v in visible.items() if k != 'elements'}
                if extra: lines.append('E ' + json.dumps(extra, ensure_ascii=False, separators=(',', ':')))
        elif full:
            # One JSON row. The typed codec table wrote every field as its own row with the type, ref and parent
            # repeated: a plain files.stat was 13 rows, 420 tokens, for 90 tokens of facts.
            lines += ['S ' + layer + ' ' + alias, 'E ' + json.dumps(visible, ensure_ascii=False, separators=(',', ':'), default=str)]
        snapshot = {'subject': subject, 'subjectRef': self.observation_subjects[subject],
                    'layer': layer, 'observer': observer or layer, 'inputs': self._model_arguments(args or {}),
                    'stateRef': alias, 'sequence': self.observation_states.get(subject, {}).get('sequence', 0) + 1,
                    'visible': deepcopy(visible), 'liveRefs': current_refs, 'refPaths': ref_paths}
        self.observation_states[subject] = snapshot
        self.observation_snapshots[alias] = deepcopy(snapshot)
        text = self._diff_state(snapshot) if self.observation_mode == 'diff' and not watch_stream else '\n'.join(lines) + '\n'
        if self.observation_mode != 'diff' and len(text) > 4000:
            # Show the start, not only that there was something: half of these reads needed no second call.
            parts = sorted(((len(json.dumps(item, default=str)), key) for key, item in visible.items()
                            if isinstance(item, (dict, list, str))), reverse=True) if isinstance(visible, dict) else []
            text = text[:3000].rstrip() + '\nQ projection truncated ref=' + alias + ' use=project: shown 3000 of ' + str(len(text)) \
                + ' characters; project(' + alias + (', path=' + json.dumps(parts[0][1]) if parts else '') + ', start=0, count=40) pages the rest\n'
            self.metrics['Q'] += 1
        raw = json.dumps(value, ensure_ascii=False)
        if any('"' + marker + '"' in raw for marker in ('inferred', 'unknown', 'uncertain', 'transcribed')):
            text += 'Q observation certainty below observed ref=' + alias + '\n'
            self.metrics['Q'] += 1
        from ..result_stamp import rendered as stamp_rendered
        return stamp_rendered(self, observer or layer, args or {}, value, text)

    @staticmethod
    def _observation_changes(before, after, path=''):
        """Lossless JSON Patch, including explicit removals from shrinking lists."""
        from ..manual_state import changes
        if isinstance(before, list) and isinstance(after, list):
            rows = [{'op': 'remove', 'path': path + '/' + str(index)}
                    for index in range(len(before) - 1, len(after) - 1, -1)]
            for index, (old, new) in enumerate(zip(before, after)):
                rows.extend(HostContext._observation_changes(old, new, path + '/' + str(index)))
            rows.extend({'op': 'add', 'path': path + '/' + str(index), 'value': deepcopy(after[index])}
                        for index in range(len(before), len(after)))
            return rows
        if isinstance(before, dict) and isinstance(after, dict):
            def pointer(key): return key.replace('~', '~0').replace('/', '~1')
            rows = [{'op': 'remove', 'path': path + '/' + pointer(key)} for key in sorted(before.keys() - after.keys())]
            for key in sorted(after):
                child = path + '/' + pointer(key)
                rows.extend(HostContext._observation_changes(before[key], after[key], child)
                            if key in before else [{'op': 'add', 'path': child, 'value': deepcopy(after[key])}])
            return rows
        return changes(before, after, path)

    def _diff_state(self, snapshot):
        """Model projection only; raw snapshots and dispatch receipts are intact."""
        encode = lambda value: json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        baseline = self.observation_baselines.get(snapshot['subject'])
        prefix = 'S ' + snapshot['layer'] + ' ' + snapshot['stateRef'] + ' #' + str(snapshot['sequence']) + ' subject=' + snapshot['subjectRef']
        # A patch can cost more than a complete value, particularly when
        # switching from a single item to a collection. Send the shorter CL
        # representation without an extra model/tokenizer call.
        patch = None
        if baseline is not None:
            patch = self._observation_changes(baseline['visible'], snapshot['visible'])
            mode = 'delta' if patch else 'refresh' if any(ref.startswith('e') for ref in snapshot['liveRefs']) else 'unchanged'
            text = prefix + ' ' + mode + ' base=' + baseline['stateRef'] + '\n'
            if patch: text += 'D ' + snapshot['layer'] + ' ' + encode(patch) + '\n'
            metric = 'observation' + mode.title()
        if baseline is None or patch:
            full = prefix + ' full\nE ' + encode(snapshot['visible']) + '\n'
            if baseline is None or len(full) < len(text):
                text = full
                metric = 'observationFull'
        self.metrics[metric] = self.metrics.get(metric, 0) + 1
        if snapshot['liveRefs']:
            # New aliases are always published, even if all visible UI values
            # stayed equal. Old element refs must never silently survive refresh.
            # Explicit source indices preserve duplicate visually equal rows.
            text += 'E refs=' + encode(snapshot['refPaths']) + '\n'
        return text

    def _snapshot_identity(self, name, args):
        """Contracts may name the grounded snapshot observer and resolved inputs.

        This prevents write bodies becoming observation subjects/model context.
        Without that optional identity, separate action.snapshot streams still
        retain their selection arguments and lossless archived state.
        """
        authored = self._contract(name).get('observation_identity')
        if authored:
            observer, inputs = authored(args) if callable(authored) else authored
            return observer, inputs
        if name == 'notes.write': return 'notes.read', {'path': args['path']}
        inputs = {key: value for key, value in args.items()
                  if key in {'path', 'from', 'to', 'window_id', 'windowId', 'browserId', 'sessionId', 'target'}}
        return name + '.snapshot', inputs

    def _awareness(self, name, args, contract, after=False, result=None):
        resources = contract.get('resources')
        paths = resources(args) if callable(resources) else resources or [str(args[k]) for k in ('path', 'from', 'to') if args.get(k)]
        if self.awareness: return self.awareness(name, args, after=after, result=result, paths=paths)
        if not after:
            if self.root and paths:
                from ..chat_reading import shown
                from ..neyvia_awareness import board_list
                return [{'kind':'K', 'value':row} for row in shown(self.root, 'work.list', board_list(self.root, {'files':paths}).get('claims', []))]
            return []
        impact = contract.get('impact', {})
        undo = impact.get('undo', 'none')
        wrote = paths if result is not None and not (isinstance(result, dict) and result.get('ok') is False) else []
        row = {'wrote':wrote, 'touched':impact.get('writes', self.layer(name)), 'undo':undo}
        events = contract.get('events')
        if events: row['events'] = events() if callable(events) else events
        if self.root and paths:
            from ..neyvia_impact import impact as impact_map
            in_repo = []
            for path in paths:
                try:
                    candidate = Path(path)
                    candidate = candidate if candidate.is_absolute() else self.root / candidate
                    relative = candidate.resolve().relative_to(REPO)
                    # Task state is not implementation source. Building the
                    # repository wiring index for every scratch write adds no
                    # dependencies and can dominate a small-model turn.
                    if relative.parts and relative.parts[0] not in {'.agent_control','.neyvia'}:
                        in_repo.append(relative.as_posix())
                except ValueError: continue
            if in_repo: row['dependencies'] = impact_map(in_repo, gaps=False)['files']
        return [{'kind':'I', 'value':row}]

    def _lines(self, rows):
        text = ''
        for row in rows or []:
            if isinstance(row, str):
                kind, _, body = row.partition(' ')
            else:
                kind = row['kind']
                value = row['value']
                body = json.dumps(model_value(value), ensure_ascii=False, separators=(',', ':'))
                if len(body) > 800:
                    detail = self._put(value)
                    visible = {key: value[key] for key in ('wrote','touched','events','undo','approval','agent','intent') if key in value}
                    body = json.dumps(model_value(visible), ensure_ascii=False, separators=(',', ':')) + ' detail=' + detail
            if kind not in {'I', 'K', 'Q'}: raise ValueError('Invalid host awareness kind')
            self.metrics[kind] += 1
            text += kind + ' ' + body + '\n'
        return text

    def _action(self, action, identity, *, internal=False, environment=None, procedure=None, procedure_check=None):
        name = action.name
        if name not in self.tools: raise ValueError('Unknown action: ' + name)
        contract = self._contract(name)
        fingerprint = hashlib.sha256(json.dumps([name,action.arguments,action.positional,environment if internal else None], sort_keys=True, default=str).encode()).hexdigest()
        if identity in self.identities and self.identities[identity]['fingerprint'] != fingerprint:
            # The same action_id on a different call is a new intent, not a replay: give it its own identity.
            # Replaying the same call under the same id still returns the saved result (at most once).
            identity = identity + '~' + fingerprint[:10]
            if not internal:
                note('action_id was already used for a different call; this call got its own identity')
        if identity in self.identities:
            return deepcopy(self.identities[identity]['value'])
        args, flags = self._arguments(action, internal=internal, environment=environment)
        mutation = not self.readonly(name, args)
        if mutation:
            # Only a change opens a task that done() must verify; reads and help never do.
            self.invalidate_done()
        refusal = contract['grant_factory'](args) if mutation and contract.get('grant_factory') else None
        if refusal:
            # Whether the caller may do this at all is settled before any manual, snapshot or goal is read.
            self.pending_actions[identity] = {'name': name, 'permissionRefusal': refusal}
            output = {'ok': False, 'status': 'ask', 'approvalRequested': False, 'executionStatus': 'not_started', 'error': refusal}
            receipt = self._put({'name': name, 'arguments': args, 'result': output, 'checks': []}, 'r')
            return {'ok': False, 'status': 'ask', 'ran': False, 'name': name, 'arguments': args, 'result': output, 'receipt': receipt, 'checks': [],
                    'cl': 'R ' + name + ' ask ' + receipt + '\nF ' + refusal + '\n' + self._lines([{'kind': 'K', 'value': {'permission': name, 'approvalRequested': False}}])}
        generated = ''
        defaults_only = not self.goals or all(goal in self.default_goals.values() for goal in self.goals)
        if mutation and not self.task_goals and defaults_only and contract.get('default_goal'):
            default = contract['default_goal'](args)
            if default:
                subject, expression = default
                previous = self.default_goals.get(subject)
                if previous in self.goals: self.goals.remove(previous)
                self.goal(expression)
                self.default_goals[subject] = expression
                generated = 'Q host goal: G: ' + expression + '\n'
        manual = contract['manual_factory'](args, procedure, identity) if contract.get('manual_factory') else None
        if mutation and contract.get('manual_factory') and manual is None:
            # A change no manual procedure names is the caller's own single action: the grant above and the effect check
            # below decide. Instructions that changed under this chat still stop it, and so does a procedure's own step.
            stale = (contract['stale_factory'](args) if contract.get('stale_factory') and not (internal and procedure)
                     else 'no current manual procedure covers this step; nothing ran')
            if stale:
                return {'ok':False, 'status':'frontier', 'ran':False, 'cl':'R '+name+' frontier\nF ' + stale + '\n'}
        checks = contract['checks_factory'](args) if contract.get('checks_factory') else contract.get('checks', [])
        if procedure_check:
            checks = [*checks, procedure_check(args, environment)]
        automatic = [row for row in checks if not row.get('parameters')]
        if mutation and not any(row.get('observer') for row in automatic):
            return {'ok':False, 'status':'frontier', 'ran':False, 'cl':'R ' + name + ' frontier\nF ' + self._uncheckable(name) + '\n'}
        if manual:
            manual['effectChecks'] = [{key:row[key] for key in ('name','observerTool','subject','expectation') if key in row}
                                      for row in automatic if row.get('effect')]
            manual['checkIds'] = sorted(set(manual.get('checkIds', [])) | {row['name'] for row in automatic if row.get('effect')})
        prefix = generated + (self._lines(self._awareness(name,args,contract)) if mutation else '')
        observe = (lambda: contract['snapshot'](args)) if contract.get('snapshot') else contract.get('observe')
        before = observe() if mutation and observe else None
        for row in automatic:
            if row.get('pre') and not row['check'](args,None,before):
                return {'ok':False, 'status':'refused', 'ran':False, 'cl':prefix + 'R ' + name + ' refused -' + row['name'] + '\n'}
        if manual and contract.get('manual_record'):
            contract['manual_record'](manual)
        if mutation:
            # Track every dispatched write, including those with an authored G; deferred effects must survive without
            # a generated default goal. A refusal above ran nothing, so it is not a change done() waits on (2 Nov: a
            # bare mkdir refused for want of a G blocked every later done() of a run that made and checked the folder).
            self.pending_actions[identity] = {'name':name}
        call = {'name':name, 'args':args, 'manual':manual, 'prefix':prefix, 'automatic':automatic, 'before':before,
                'identity':identity, 'fingerprint':fingerprint}
        try: output = self.dispatch(name, args, action_id=identity)
        except RanUnread as exc:
            if not mutation: raise exc.__cause__ or exc
            return self._ran_unread(exc, None, **call)
        try:
            return self._settle(output, contract=contract, flags=flags, mutation=mutation, observe=observe,
                                generated=generated, internal=internal, **call)
        except Exception as exc:
            try: value = unwrap(output)
            except Exception: value = None  # noqa: BLE001 - it answered something that cannot be read
            if not mutation or isinstance(value, dict) and not self._did_run(value): raise
            return self._ran_unread(exc, output, **call)

    @staticmethod
    def _did_run(value):
        """Whether the tool that gave this answer had begun: one that only asked, or refused what it was given, had not."""
        if value.get('ok') is not False: return value.get('executionStatus') != 'not_started'
        marker = str(value.get('status') or '')
        failure = value.get('failure') if isinstance(value.get('failure'), dict) else {}
        return not (value.get('executionStatus') == 'not_started' or 'approval' in marker or marker in {'ask', 'refused_before_effect'}
                    or failure.get('stage') in {'availability', 'validation', 'contract_precondition'}
                    or failure.get('kind') == 'refused_before_effect')

    def _ran_unread(self, exc, output, *, name, args, manual, prefix, automatic, before, identity, fingerprint):
        """The answer for a change that was made although reading it back, or reporting it, failed. A refusal says nothing
        happened, and the agent then does it again or tells the person it was not done."""
        reason = ' '.join(str(exc).split())[:300] or type(exc).__name__
        if identity in self.pending_actions:
            status, said = 'unknown', name + ' ran; its result could not be read back: ' + reason + '. Look before you run it again'
            try: value = unwrap(output) if output is not None else {}
            except Exception: value = {}  # noqa: BLE001 - an answer that cannot be read is what this reports
            self._recheck_later(identity, name, args, value, before, automatic)
        else:  # its checks had already passed
            status, said = 'ok', name + ' ran and passed its check; the state it left is not shown: ' + reason
        receipt = self._put({'name':name,'arguments':args,'result':output,'checks':[],'before':before,'after':None,'manualUse':manual},'r')
        result = {'ok':status == 'ok','status':status,'ran':True,**({} if status == 'ok' else {'error':said}),'name':name,'arguments':args,
                  'result':output,'receipt':receipt,'checks':[],'manualUse':manual,
                  'cl':prefix + 'R ' + name + ' ' + status + ' ' + receipt + ('\nI ' if status == 'ok' else '\nF ') + said + '\n'}
        self.identities[identity] = {'fingerprint':fingerprint,'value':deepcopy(result)}
        return result

    def _recheck_later(self, identity, name, args, value, before, automatic):
        """done() reads this change back once more, instead of asking for it to be made again."""
        rows = [row for row in automatic if row.get('effect')]
        if identity in self.pending_actions and rows:
            self.pending_actions[identity].update(unread=True, deferredEffect={
                'name':name, 'args':deepcopy(args), 'value':deepcopy(value), 'before':deepcopy(before),
                'subjectKey':rows[0]['subjectKey'], 'action':identity, 'unread':True})

    def _settle(self, output, *, name, args, contract, flags, mutation, automatic, manual, prefix, generated, observe, before,
                identity, fingerprint, internal):
        """What an answered call did: its checks, the state it left, and the text about it."""
        value = unwrap(output)
        if mutation:
            subjects = []
            for row in automatic:
                if not row.get('effect'): continue
                try:
                    subject = row['bindSubject'](args,value,before) if row.get('bindSubject') else row['subjectKey']
                    if subject is not None: subjects.append(subject)
                except (KeyError, TypeError, ValueError):
                    pass  # Unbound failed requests cannot be superseded safely.
            self.pending_actions[identity]['subjectKeys'] = subjects
        if name == 'terminal.exec' and isinstance(value, dict):
            # Bind recovery to the exact host intent, including a completed
            # gateway action returned after a fresh interpreter is created.
            value['terminalActionId'] = identity
        if mutation and isinstance(value,dict) and value.get('ok') is not False:
            self.taste.observe_write(args.get('path'))
        status = 'ok'
        if isinstance(value,dict) and value.get('ok') is False:
            marker = str(value.get('status', 'fail'))
            status = 'ask' if 'approval' in marker or marker == 'ask' else 'stale' if marker in {'conflict','stale'} or 'stale' in marker else marker
        if (mutation and status == 'ask' and identity in self.pending_actions
                and value.get('approvalRequested') is False
                and value.get('executionStatus') == 'not_started'):
            # Trusted permission preflight ran no handler and created no UI
            # request. Retain the obligation, but do not ask for impossible done.
            reason = value.get('error') or value.get('message') or 'Existing mutation grant required'
            self.pending_actions[identity]['permissionRefusal'] = ' '.join(str(reason).split())[:400]
        if name == 'mobile.create' and status == 'ask' and value.get('status') == 'approval_required' and observe:
            # This refusal precedes starter creation. Clear only an approval
            # attempt whose exact target is freshly observed to be unchanged.
            approval_after = contract['after_snapshot'](args,before) if contract.get('after_snapshot') else observe()
            if before is not None and approval_after == before:
                self.pending_actions.pop(identity, None)
        if status == 'busy' and value.get('executionStatus') == 'not_started':
            self.pending_actions.pop(identity, None)  # never started, so there is no change for done() to wait on
        marks, after, unseen, unread = [], None, '', ''
        if status == 'ok' and mutation and observe:
            # The change is made. Its state is shown when it can be read; whether the change held is the checks' answer.
            try:
                after = contract['after_snapshot'](args,before) if contract.get('after_snapshot') else observe()
                self._remember(name, args, after)
                if name.endswith('notes.write') and args.get('path') and isinstance(after, dict):
                    self._remember(name.rsplit('.', 1)[0] + '.read', {'path':args['path']}, after)
            except Exception as exc:
                after, unseen = None, ' '.join(str(exc).split())[:300]
        if status == 'ok':
            for row in automatic:
                if row.get('pre'): continue
                try: passed = row['check'](args,value,before)
                except Exception as exc: passed, unread = None, unread or ' '.join(str(exc).split())[:300] or type(exc).__name__
                marks.append({'name':row['name'], 'passed':None if passed is None else bool(passed)})
            if any(row['passed'] is False for row in marks): status = 'fail'
            elif any(row['passed'] is None for row in marks): status = 'unknown'
        if not mutation and status == 'ok': self._remember(name,args,value)
        if mutation and status == 'ok':
            completed_subjects = set()
            for row in automatic:
                if row.get('effect'):
                    subject = row['bindSubject'](args,value,before) if row.get('bindSubject') else row['subjectKey']
                    self.effect_bindings[subject] = {'name':name,'args':deepcopy(args),'value':deepcopy(value),
                        'before':deepcopy(before),'subjectKey':subject,'action':identity}
                    completed_subjects.add(subject)
            # A fresh verified correction supersedes only failed effects on
            # these exact subjects. Unrelated requests still block completion.
            for pending_id, pending in list(self.pending_actions.items()):
                subjects = pending.get('subjectKeys', [])
                if subjects and set(subjects).issubset(completed_subjects):
                    self.pending_actions.pop(pending_id, None)
            self.pending_actions.pop(identity, None)
        elif mutation and status == 'unknown' and automatic and all(row.get('deferred') for row in automatic):
            # Deferred renderer checks remain incomplete until an authenticated
            # content report passes. The pending binding survives MCP recovery.
            row = automatic[0]
            self.pending_actions[identity]['deferredEffect'] = {
                'name':name, 'args':deepcopy(args), 'value':deepcopy(value),
                'before':deepcopy(before), 'subjectKey':row['subjectKey'], 'action':identity}
        elif mutation and unread and status == 'unknown':
            self._recheck_later(identity, name, args, value, before, automatic)
        receipt = self._put({'name':name,'arguments':args,'result':output,'checks':marks,'before':before,'after':after,'manualUse':manual},'r')
        text = prefix + 'R ' + name + ' ' + status + ' ' + receipt + ''.join(' ' + ('+' if m['passed'] is True else '-' if m['passed'] is False else '?') + m['name'] for m in marks)
        text += (' ' + ' '.join(flags) if flags else '') + '\n'
        checked = self._checked(automatic, before) if mutation and marks else ''
        if checked and status != 'ok':
            text += 'F check: ' + checked + '\n'
        elif checked and not internal and not generated and not self.goals and not self.task_goals:
            text += 'I host checked: ' + checked + '\n'
        if mutation and status == 'unknown' and unread:
            text += 'F ' + name + ' ran; its result could not be read back: ' + unread + '. Look before you run it again\n'
        elif status == 'ok' and unseen:
            text += 'I ' + name + ' ran and passed its check; the state it left is not shown: ' + unseen + '\n'
        if status != 'ok' and isinstance(value,dict):
            # The caller reads the reason here, not from the receipt: 'R parallel.done failed r1' alone sent a
            # worker (15 Oct) into two blind retries. Gateway receipts carry the reason as failure.message.
            failure = value.get('failure') if isinstance(value.get('failure'), dict) else {}
            reason = value.get('error') or failure.get('message') or value.get('message')
            if isinstance(reason, str) and reason.strip():
                text += 'F ' + ' '.join(reason.split())[:400] + '\n'
        scene_output = name.removeprefix('neyvia.') in {
            'roblox.scene_eval','unity.scene_eval','roblox.scene_build','unity.scene_build'
        } and isinstance(value, dict) and value.get('cl')
        if scene_output:
            text += value['cl'] + '\n'
            if value.get('scene'):
                text += 'E file ' + json.dumps(value['scene']) + '\n'
        if mutation:
            text += self._lines(self._awareness(name,args,contract,True,value))
            if status == 'ask':
                # Permission preflight returned before any approval request was
                # created. Do not tell the model to await a nonexistent card.
                context = ({'permission':name, 'approvalRequested':False}
                           if value.get('approvalRequested') is False else {'approval':name})
                text += self._lines([{'kind':'K','value':context}])
            if name == 'perception.act' and isinstance(value,dict) and 'lines' in value:
                text += ''.join(line + '\n' for line in value['lines'])
            elif name.removeprefix('neyvia.') in {'forge.shape_eval','forge.shape_build'} and isinstance(value,dict) and value.get('cl'):
                text += value['cl'] + '\n'
            elif status == 'ok' and name in {'motion.edit', 'motion.preview', 'motion.export'}:
                text += self._state('motion', value, observer=name, args=args)
            elif after is not None:
                observer, inputs = self._snapshot_identity(name, args)
                state = self._state(self.layer(name), after, observer=observer, args=inputs)
                if self.observation_mode == 'full':
                    from ..manual_state import changes
                    delta = model_value(changes(model_value(before), model_value(after)))
                    if 'Q projection truncated' not in state:  # the E row below already shows every new value
                        delta = [op for op in delta if op.get('op') == 'remove'] if isinstance(delta, list) else delta
                    if delta:
                        row = json.dumps(delta,ensure_ascii=False,separators=(',', ':'))
                        text += 'D ' + self.layer(name) + ' ' + (row if len(row) < 2000 else self._put(delta)) + '\n'
                text += state
            elif status == 'ok' and value is not None and any(row.get('host') for row in automatic):
                text += self._state(self.layer(name), value, observer=name, args=args)
            elif status == 'stale' and name.endswith('notes.write') and args.get('path'):
                fresh = self._observer(name.rsplit('.',1)[0]+'.read',[],{'path':args['path']})
                text += 'D notes other-writer\n' + self._state('notes',fresh, observer=name.rsplit('.',1)[0]+'.read', args={'path':args['path']})
        elif status == 'ok' and name in {'perception.surface', 'perception.until'} and 'lines' in value:
            text += ''.join(line + '\n' for line in value['lines'])
        elif status == 'ok' and name.removeprefix('neyvia.') == 'forge.shape_eval' and isinstance(value,dict) and value.get('cl'):
            text += value['cl'] + '\n'
        elif status == 'ok' and not scene_output: text += self._state(self.layer(name),value, observer=name, args=args)
        # A read whose postcondition failed still shows what it observed (e.g. the hits behind -clean).
        elif status == 'fail' and value is not None: text += self._state(self.layer(name),value, observer=name, args=args)
        if any(m['passed'] is None for m in marks): text += self._lines([{'kind':'Q','value':{'check':'unknown','action':name}}])
        if status != 'ok':
            # A pitfall is shown only when it names this exact action or describes this failure. Naming just the
            # layer is not enough: every agents.* refusal once carried "agents.state has no running backend broker"
            # (19 Nov) and sent a chat chasing a broker that was running. Every app mod shares the 'mod' layer: its
            # pitfall must name this app (mod.<app>.) and describe this failure. One that names the action must share a
            # word with this call too: print(1) waiting for memory was told "vite build times out" (15 Dec).
            app = name.rsplit('.', 1)[0] + '.' if self.layer(name) == 'mod' else None
            seen = json.dumps([args, output], ensure_ascii=False, default=str)
            own = set(re.findall(r'[a-z]{4,}', name.lower())) | {'with', 'from', 'that', 'this', 'through', 'when', 'directly', 'fails', 'failed', 'times'}
            words = set(re.findall(r'[a-z]{4,}', seen.lower())) - own
            for line in (self.help(self.layer(name), 2).splitlines() if self.manual_view else []):
                if not line.startswith('X '):
                    continue
                failure = line[2:].split(' -> ')[0]
                described = failure in seen
                named = re.search(r'(?<![\w.])' + re.escape(name) + r'(?![\w.])', failure) is not None
                named = named and (set(re.findall(r'[a-z]{4,}', failure.lower())) - own) & words
                if (app in line and described) if app else (named or described):
                    text += line + '\n'; break
        self.metrics['actions'] += 1
        self.metrics['checks'] += len(marks)
        ran = status != 'ask' and (not isinstance(value, dict) or self._did_run(value))
        result = {'ok':status=='ok','status':status,'ran':ran,**({'checked':checked} if checked and status == 'ok' else {}),'name':name,'arguments':args,'result':output,'receipt':receipt,'checks':marks,'manualUse':manual,'cl':text}
        if status == 'ok' and self.task_text and not self.laya_route_learned:
            self.route_uses.setdefault(self.layer(name), (name, {key: result[key] for key in ('status', 'arguments', 'result', 'receipt')}))
        # Unknown dispatches are never blindly replayed under the same identity.
        if mutation and status not in {'ask','stale','paused_by_user','busy'}:
            self.identities[identity] = {'fingerprint':fingerprint,'value':deepcopy(result)}
        return result

    @staticmethod
    def _checked(rows, before):
        """What the host looked at to decide whether a change held, in words."""
        from .host_effects import told
        said = [told(before) if row.get('host') else str(row.get('expectation') or row['name'].replace('-', ' '))
                for row in rows if row.get('observer') and not row.get('pre')]
        return '; '.join(dict.fromkeys(said))[:400]

    def learn_route(self, *, finished=False):
        """At the end of a turn, from all its tools: the first one alone says little, since a request about pictures often
        starts by reading a file. `finished`: the work passed its checks, which a correction needs."""
        uses, self.route_uses = self.route_uses, {}
        for name, result in uses.values():
            self._learn_route_result(name, result)
        elsewhere = (self.laya_route_verdict or {}).get('elsewhere')
        if finished and elsewhere and not self.laya_route_learned:
            self._teach_route(elsewhere)

    def _learn_route_result(self, name, result):
        if self.root is None or not self.task_text or result.get('status') != 'ok' or self.laya_route_learned:
            return
        # A model's successful selected tool layer is the observation. A route
        # preselected by LAYA cannot independently confirm its own prediction,
        # but a task finished through another manual it names shows that it was wrong.
        from ..laya_hooks import candidate_layer, load_vocab, tokens
        try:
            layer, routed = self.layer(name), getattr(self, 'routed_by_laya', None)
            manual = routed or (self.laya_route_verdict or {}).get('layer') or candidate_layer(self.task_text)
            if not manual:
                return  # the request names no manual, so there is no route to learn
            evidence = {'task': str(self.task_text), 'tool': name, 'actualLayer': layer,
                        'status': result['status'], 'hostReceipt': str(result['receipt']),
                        'resultSha256': hashlib.sha256(json.dumps(result.get('result'), sort_keys=True, default=str).encode()).hexdigest()}
            words, works_through = load_vocab(), self._manual_tools()
            if layer in {manual, *works_through.get(manual, ())}:
                if not routed:
                    return self._teach_route(evidence)
                self.laya_route_learned = True  # it was followed: nothing to correct in this task
                return
            if self.readonly(name, result.get('arguments')):
                return  # looking around first says nothing about the route
            # Neither does a plan, a file or a message: any work has those. The request itself must name the other
            # manual. The routed one may still come (a request can have two parts), so only finished work teaches it.
            asked = tokens(self.task_text)
            if any(asked & set(terms) for manual, terms in words.items() if layer in {manual, *works_through.get(manual, ())}):
                self.laya_route_verdict = {**(self.laya_route_verdict or {}), 'elsewhere': evidence}
        except Exception:
            pass  # Learning never changes the action receipt or its checks.

    def _laya_learns(self):
        """A lesson, and the file with the request beside it, are only of use to a LAYA that is on and has its model."""
        from .. import laya_host
        from ..components import laya_model
        elsewhere = bool(os.environ.get('NEYVIA_LAYA_URL'))
        if hasattr(laya_host, 'off'):
            if laya_host.off(self.root):
                return False
        elif not elsewhere and not laya_host.load_config(self.root).get('enabled', True):
            return False
        return elsewhere or (self.laya_route_verdict or {}).get('route') == 'laya' or laya_model(self.root) is not None

    def _teach_route(self, evidence):
        from ..durability import atomic_write_json
        from ..laya_hooks import learn_route
        try:
            if not self._laya_learns():
                return
            receipt_path = self.root / '.neyvia/laya/route-outcomes' / (hashlib.sha256(
                json.dumps(evidence, sort_keys=True).encode()).hexdigest() + '.json')
            atomic_write_json(receipt_path, evidence)
            learn_route(self.root, evidence['task'], evidence['actualLayer'], str(receipt_path), verdict=self.laya_route_verdict)
            self.laya_route_learned = True  # once for each request, also when LAYA had no use for it
        except Exception:
            pass

    def _procedure_key(self, name):
        if name in self.procedures: return name
        layer, _, procedure = name.rpartition('.')
        return self.procedure_aliases.get(layer, layer) + '.' + procedure

    def _procedure_inputs(self, action):
        """(every input the call gives, the same without its choices): positionals in signature order, refs resolved."""
        name, proc = action.name, self.procedures[self._procedure_key(action.name)]
        inputs = dict(action.arguments)
        free = [key for key in proc['inputs'].get('properties',{}) if key not in inputs]
        if len(action.positional) > len(free):
            raise ValueError('Too many positional arguments for run ' + name + '. Call shape: ' + _schema_shape(name, proc['inputs']))
        for key,value in zip(free,action.positional):
            inputs[key] = value
        for key,value in list(inputs.items()):
            if isinstance(value,(BareWord,Handle)):
                alias = str(value).lstrip('@')
                if not REF.fullmatch(alias): raise ValueError('Procedure strings must be quoted')
                inputs[key] = self.resolve(alias)
        return inputs, {key:value for key,value in inputs.items() if key not in proc.get('choices',{})}

    @staticmethod
    def _checked_inputs(name, proc, inputs):
        for field, schema in proc['inputs'].get('properties', {}).items():
            if field not in inputs and 'default' in schema: inputs[field] = deepcopy(schema['default'])
            value = inputs.get(field)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                limit = schema.get('maximum') if 'maximum' in schema and value > schema['maximum'] else \
                        schema.get('minimum') if 'minimum' in schema and value < schema['minimum'] else None
                if limit is not None:
                    inputs[field] = limit
                    note('run ' + name + ': ' + field + '=' + str(value) + ' is past its limit; used ' + str(limit))
        try:
            Draft202012Validator(proc['inputs']).validate({k:v for k,v in inputs.items() if k in proc['inputs'].get('properties',{})})
        except ValidationError as exc:
            raise ValueError(schema_error('run ' + name, proc['inputs'], exc)) from None
        return inputs

    def _procedure(self, action, identity):
        name, proc = action.name, self.procedures[self._procedure_key(action.name)]
        fingerprint = hashlib.sha256(json.dumps([name,action.arguments,action.positional],sort_keys=True,default=str).encode()).hexdigest()
        if identity in self.completed_procedures and self.completed_procedures[identity]['fingerprint'] != fingerprint:
            identity = identity + '~' + fingerprint[:10]
            note('action_id was already used for a different call; this run got its own identity')
        if identity in self.completed_procedures:
            return deepcopy(self.completed_procedures[identity]['value'])
        choices = proc.get('choices',{})
        inputs, base = self._procedure_inputs(action)
        key = json.dumps([name,base],sort_keys=True)
        state = self.paused.setdefault(key, {'step':0,'identity':identity,'inputs':{},'results':[]})
        inputs = self._checked_inputs(name, proc, {**state['inputs'],**self._named_inputs(name, proc, inputs)})
        state['inputs'] = inputs
        self.metrics['procedures'] += 1
        try:
            return self._procedure_steps(name, proc, choices, inputs, state, key, fingerprint, identity)
        except Exception as exc:
            made = self._changes_made(state)
            if not made: raise
            return {'ok':False,'status':'refused','ran':True,'error':str(exc),
                    'cl':''.join(r['cl'] for r in state['results'])+'R '+name+' refused\nF '+made+'\n'+refused_line(exc)}

    @staticmethod
    def _named_inputs(name, proc, inputs):
        """The inputs with a target field in another spelling read as that field. A run that ends something is refused
        when it gives an input nothing here takes: it may have said which one, and the last one looked at is not it."""
        steps = proc.get('steps', [])
        targets = {given for step in steps for given in step.get('named', {}).values()}
        known = {*proc['inputs'].get('properties', {}), *proc.get('choices', {}), *targets}
        read, lost = {}, []
        for key, value in inputs.items():
            field = key if key in known else target_named(key, targets - set(inputs) - set(read))
            if field is None: lost.append(key)
            elif field != key: note('run ' + name + ': read ' + key + '= as ' + field + '=')
            read[field or key] = value
        unnamed = [target for target in targets if read.get(target) in (None, '')]
        if lost and unnamed and any(str(step.get('tool', '')).rsplit('.', 1)[-1] in ENDINGS for step in steps):
            raise ValueError('run ' + name + ' has no input ' + ', '.join(sorted(lost)) + ', so it is not clear which one you mean. '
                             'Name it: ' + ' or '.join(target + '="..."' for target in sorted(unnamed)))
        return read

    def _changes_made(self, state):
        """Which steps of this run had already changed something when it stopped, in words; '' when none had."""
        names = [row['name'] for row in state['results'] if row.get('ran') and row.get('name') and not self.readonly(row['name'], row.get('arguments') or {})]
        return 'these steps of it did run: ' + ', '.join(names) if names else ''

    def _procedure_steps(self, name, proc, choices, inputs, state, key, fingerprint, identity):
        while state['step'] < len(proc['steps']):
            step = proc['steps'][state['step']]
            if 'judge' in step:
                choice = step['judge']; row = choices.get(choice,step)
                if choice not in inputs:
                    return {'ok':False,'status':'ask','cl':''.join(r['cl'] for r in state['results'])+'R '+name+' ask J '+choice+' '+'|'.join(json.dumps(x) for x in row['options'])+': '+json.dumps(row['question'])+'\n'}
                if inputs[choice] not in row['options']: raise ValueError('Invalid judgement choice')
            elif step.get('when') and inputs.get(step['when']['judge']) != step['when']['option']:
                pass
            elif 'call' in step or 'tool' in step:
                if 'tool' in step:
                    from ..neyvia_manuals import resolve
                    raw_args = step['args']
                    if isinstance(raw_args, dict):
                        # A procedure may forward optional inputs to a tool.
                        # Omit absent top-level bindings rather than resolving
                        # them as required inputs and raising KeyError.
                        raw_args = {key: value for key, value in raw_args.items()
                                    if not (isinstance(value, dict) and set(value) == {'$input'}
                                            and value['$input'] not in inputs)}
                    args = resolve(raw_args,inputs,inputs,proc.get('root',self.root))
                    args.update({field:inputs[given] for field,given in step.get('named',{}).items() if inputs.get(given) not in (None,'')})
                    refused = self.step_refusal(step, args) if self.step_refusal and step.get('procedure') else ''
                    if refused:
                        return {'ok':False,'status':'ask','ran':any(r.get('ran') for r in state['results']),
                                'cl':''.join(r['cl'] for r in state['results'])+'R '+name+' ask\nF '+refused+'\n'}
                    call = Action(step['tool'],args)
                else:
                    call = parse_action(step['call'])
                result = self._action(call,state['identity']+':step:'+str(state['step']),internal=True,environment=inputs,procedure=step.get('procedure'),procedure_check=step.get('check_factory'))
                state['results'].append(result)
                if not result['ok']:
                    made = self._changes_made(state)
                    return {**result,'ran':bool(result.get('ran') or made),
                            'cl':''.join(r['cl'] for r in state['results'])+'R '+name+' '+result['status']+'\n'}
                if step.get('save'): inputs[step['save']] = unwrap(result['result'])
            else: raise ValueError('Unrecognized host procedure step')
            state['step'] += 1
        self.goal_states = {}
        # The effects of this run's steps only (22 Oct: a reused session's earlier jobs refused the next procedure).
        own = state['identity']+':step:'
        if proc.get('goal'):
            checked = self.evaluate(proc['goal'],inputs)
            if proc.get('effect_goal'):
                checked['effects'] = self.evaluate_effects(own)
                checked['passed'] = checked['passed'] and all(row['passed'] for row in checked['effects'])
        elif proc.get('reads_only'):
            # Every step only looked, and each one answered: there is no change left to check.
            checked = {'passed':True, 'observed':[row['name'] for row in state['results'] if row.get('name')] or [name]}
        else:
            effects = self.evaluate_effects(own)
            checked = {'passed':bool(effects) and all(row['passed'] for row in effects),
                       'observed':[row['name'] for row in effects if row['observed']], 'effects':effects}
        passed = checked['passed'] and bool(checked['observed'])
        text = ''.join(row['cl'] for row in state['results']) + 'R '+name+(' ok +G\n' if passed else ' refused -G\n')
        if not passed: text += self._goal_feedback([checked])
        else:
            text += self._goal_state_text()
        step_checks = [check for row in state['results'] for check in row.get('checks', [])]
        # What each step answered. The reply keeps only the checks, so a direct call that ran through a procedure
        # (neyvia_cl.run_recipe) reads its own tool's answer from here.
        self.procedure_steps = [row for row in state['results'] if row.get('name')]
        result = {'ok':passed,'status':'ok' if passed else 'refused','ran':any(row.get('ran') for row in state['results']),'checks':step_checks+[{'name':'G','passed':passed}], 'goal':checked,'cl':text}
        if passed:
            self.paused.pop(key,None)
            self.completed_procedures[identity] = {'fingerprint':fingerprint,'value':deepcopy(result)}
        return result

    def _execute_one(self, source, identity):
        self.refresh_memory()
        if source.startswith('G-'):
            selector = source[2:].lstrip()
            if selector.startswith(':'): selector = selector[1:].lstrip()
            removed = self.withdraw_goals(selector)
            return {'ok':True,'status':'ok','removed':removed,
                    'cl':'R G- ok\n' + 'D goals withdrawn: ' + str(len(removed)) + '\n' + self._goal_state_text()}
        if source.startswith('G'):
            expression = source.split(':',1)[1].strip()
            self.goal(expression)
            return {'ok':True,'status':'ok','cl':'R G ok\n'+self._goal_state_text()}
        action = parse_action(source)
        if (action.name == 'help' or action.name in INTROSPECTION and action.name not in self.tools
                or action.name == 'manual.index' and (action.positional or action.arguments)):
            if action.name != 'help':
                note(action.name + '(...) is help(...) in CL; showed it')
            return {'ok':True,'status':'ok','cl':self._help_call(action)}
        run = source.startswith('run ')
        if action.name not in {'done', 'project'} and not action.name.startswith('taste.'):
            action.name, run = self.resolve_call(action.name, run, action.arguments)
        self.refresh_memory(layer=self.layer(action.name), args=action.arguments)
        if action.name == 'done':
            self.task_active = True
            self.goal_states = {}
            summary = action.positional[0] if action.positional else action.arguments.get('summary', action.arguments.get('text', ''))
            summary = plain_dashes(str(summary or ''))
            self.done_scan = None  # one scoped file set per done(), shared by language, taste and eyes
            language, language_text = self._language_gate(summary)
            taste, taste_text = self.taste.gate(candidates=self.done_files({'.html', '.htm'})[0])
            checks = [self.evaluate(goal) for goal in [*self.task_goals, *self.goals]] + self.evaluate_effects()
            checks, taste_text = __import__("grant_agent.eyes", fromlist=["done_review"]).done_review(self, checks, taste_text)
            # Retain the explicit done attempt's actual checks for the progress guard.
            self.last_done_evidence = {'checks': deepcopy(checks), 'language': language, 'taste': taste}
            # Nothing changed and nothing was asked to be true: there is nothing to verify, so done() passes on the
            # summary alone (9 Nov: read-only work answered "R done unverified -G / Q G []" and agents looped on it).
            nothing_to_verify = not checks and not self.goals and not self.task_goals
            goals_passed = nothing_to_verify or bool(checks) and all(row['passed'] and row['observed'] for row in checks)
            passed = goals_passed and language is not False and taste is not False
            self.done_status = 'ok' if passed else 'refused' if checks or language is False or taste is False else 'unverified'
            self.done_generation = self.completion_generation if passed else None
            if passed:
                from ..cl_deliverables import lesson_service
                service = lesson_service(getattr(self, 'lesson_root', self.root))
                if service:
                    service.record_fires(sorted(self.lesson_fires), getattr(self, 'task_id', None))
                self.learn_route(finished=True)
            if not passed: self.metrics['goalRefusals'] += 1
            marks = (' +G' if goals_passed else ' -G') + ('' if language is None else ' +language' if language else ' -language') + ('' if taste is None else ' +taste' if taste else ' -taste')
            feedback = self._goal_feedback(checks) if not goals_passed else self._goal_state_text()
            if nothing_to_verify:
                withdrawn = self.metrics.get('withdrawnActions', 0)
                feedback = ('I ' + str(withdrawn) + ' requested change' + ('s were' if withdrawn > 1 else ' was')
                            + ' withdrawn as not done; nothing else to verify\n' if withdrawn else
                            '' if getattr(self, 'unseen_delivery', False) else  # a page nobody could look at is not nothing
                            'I nothing changed through CL in this task, so there was nothing to verify\n') + feedback
            return {'ok':passed,'status':self.done_status,'goalChecks':checks,'language':language,'taste':taste,'skillReceipts':deepcopy(self.skill_receipts),'outputPaths':list(self.output_paths),
                    'cl':'R done '+self.done_status+marks+'\n'+language_text+taste_text+feedback}
        if action.name in {'taste.record_concept', 'taste.record_research', 'taste.record_repair', 'taste.admit_lesson'}:
            self.invalidate_done()
            if action.name == 'taste.admit_lesson':
                identity = action.positional[0] if action.positional else action.arguments['id']
                evidence = action.positional[1] if len(action.positional) > 1 else action.arguments['evidence']
                value = self.taste.admit_lesson(identity,evidence)
            elif action.name == 'taste.record_repair':
                name = action.positional[0] if action.positional else action.arguments['path']
                edits = action.positional[1] if len(action.positional) > 1 else action.arguments['edits']
                value = self.taste.record_repair(name, edits)
            else:
                key = 'record' if action.name == 'taste.record_concept' else 'rows'
                value = getattr(self.taste, action.name.split('.')[1])(action.positional[0] if action.positional else action.arguments[key])
            return {'ok':True, 'status':'ok', 'result':value, 'cl':'R '+action.name+' ok\nS taste '+json.dumps(value,ensure_ascii=False)+'\n'}
        if action.name.startswith('taste.') and not action.positional and not action.arguments:
            offered = [line[2:].split(' -- ')[0] for line in self.help('taste').splitlines() if line.startswith('A ' + action.name + '(')]
            if offered: raise ValueError(action.name + ' needs its arguments: ' + ', '.join(offered))
        if action.name == 'taste.review':
            name = action.positional[0] if action.positional else action.arguments['path']
            self.invalidate_done()
            row = self.taste.review(name)
            if row.get('criticSkipped'):
                return {'ok': False, 'status': 'repair_required', 'result': row,
                        'cl': 'R taste.review repair_required\nS taste ' + json.dumps(row, ensure_ascii=False) + '\n'}
            compact = {key:row[key] for key in ('round','sha256','folder','critique','fidelity','pairwise','change','qualityGain','usage')}
            compact['interactionPassed'] = row['interaction']['passed']
            return {'ok':True,'status':'ok','result':compact,
                    'cl':'R taste.review ok\nS taste '+json.dumps(compact,ensure_ascii=False)+'\n'}
        if action.name == 'project':
            values = dict(action.arguments)
            for key,val in zip(('ref','path','start','count'),action.positional): values.setdefault(key,val)
            alias = values.get('ref',values.get('handle'))
            self.resolve(str(alias).lstrip('@'))  # Apply the same live-ref guard as actions.
            value = model_value(self.refs[str(alias).lstrip('@')]['value'])
            path = str(values.get('path',''))
            parts = [p.replace('~1','/').replace('~0','~') for p in path[1:].split('/')] if path.startswith('/') else [p for p in path.split('.') if p]
            for part in parts:
                value = value[int(part)] if isinstance(value,list) else value[part]
            start, count = values.get('start',values.get('offset',0)), values.get('count',values.get('limit',100))
            if type(start) is not int or start < 0 or type(count) is not int or not 1 <= count <= 4000:
                raise ValueError('project requires start >= 0 and count from 1 to 4000')
            total = len(value) if isinstance(value,(dict,list,str)) else 1
            if isinstance(value,dict): value = dict(list(value.items())[start:start+count])
            elif isinstance(value,(list,str)): value = value[start:start+count]
            page = {'start':start,'total':total,'nextStart':start+count if start+count < total else None}
            rendered = value
            if isinstance(value,dict):
                rendered = {}
                pointer = '/'+'/'.join(part.replace('~','~0').replace('/','~1') for part in parts) if parts else ''
                for key,child in value.items():
                    if len(json.dumps(child,ensure_ascii=False)) > 1000:
                        child_path = pointer+'/'+str(key).replace('~','~0').replace('/','~1')
                        rendered[key] = {'Q':'large field; value available by page',
                                         'read':'project('+str(alias)+',path='+json.dumps(child_path)+',start=0,count=400)'}
                    else: rendered[key] = child
            # A projection is a readable page, not another growing live subject.
            return {'ok':True,'status':'ok','cl':'R project ok '+json.dumps(page,separators=(',',':'))+'\nE '+json.dumps(rendered,ensure_ascii=False,separators=(',',':'))+'\n','result':deepcopy(value),'page':page}
        layer = self.layer(action.name)
        # A call that names its tool needs no manual first: the layer's help (up to 3,000 tokens) used to precede the
        # answer of every first call. help() has it, and a refused call shows its own shape.
        prefix = self._lesson_context(layer) if layer not in self.loaded else ''
        self.loaded.add(layer)
        if run:
            result = self._procedure(action,identity)
        else: result = self._action(action,identity)
        result['cl'] = prefix + result['cl']
        return result

    def _uncheckable(self, name):
        """Why a change whose own check found nothing to hold on to did not run, with the reads that show what is there."""
        looks = [tool for tool in self.tools if self.layer(tool) == self.layer(name) and self.readonly(tool, {}) and not self._schema(tool).get('required')
                 and tool.rsplit('.', 1)[-1] in {'list', 'state', 'status', 'windows', 'observe'}][:2]
        return (name + ' did not run: what it names was not found or is not open, so its result could not be checked'
                + ('. Look first: ' + ' or '.join(tool + '()' for tool in looks) if looks else ''))

    def foresee(self, source):
        """(ok, what one line would do): its name and arguments checked, the permission, what would be changed and how
        the host would check it. Only G reads run; nothing is dispatched, counted or remembered."""
        if source.startswith('G-'):
            return True, 'withdraws a goal or a requested change'
        if source.startswith('G'):
            expression = source.split(':', 1)[1].strip()
            checked = self.evaluate(self._goal_windows(expression))
            if not checked['observed']:
                return False, 'a G must read something, e.g. G: workspace.read(path="out.txt")["content"] != ""'
            return True, 'goal, ' + ('true already' if checked['passed'] else 'not true yet')
        action = parse_action(source)
        if action.name == 'help' or action.name in INTROSPECTION and action.name not in self.tools:
            return True, 'shows help'
        if action.name == 'done':
            goals = len(self.goals) + len(self.task_goals)
            return True, 'checks ' + (str(goals) + ' saved goals, ' if goals else '') + 'the goals and changes above, then the summary'
        if action.name in {'project', 'plan'} or action.name.startswith('taste.'):
            return True, 'reads' if action.name == 'project' else 'runs as written'
        name, run = self.resolve_call(action.name, source.startswith('run '), action.arguments)
        action.name = name
        later = [str(value).lstrip('@') for value in [*action.positional, *action.arguments.values()]
                 if isinstance(value, (BareWord, Handle)) and REF.fullmatch(str(value).lstrip('@')) and str(value).lstrip('@') not in self.refs]
        waits = 'uses ' + ', '.join(later) + ' from an earlier line, so its arguments are checked when it runs' if later else ''
        if run:
            proc = self.procedures[self._procedure_key(name)]
            calls = [step['tool'] for step in proc['steps'] if 'tool' in step]
            if not waits:
                self._checked_inputs(name, proc, self._procedure_inputs(action)[0])
            changes = [tool for tool in calls if not self.readonly(tool, {})]
            refusal = next(filter(None, (self._contract(tool).get('grant_factory', lambda args: None)({}) for tool in changes)), None)
            asks = [choice for choice in proc.get('choices', {}) if choice not in action.arguments]
            return not refusal, refusal or ('runs ' + ', '.join(calls) + ('; changes: ' + ', '.join(dict.fromkeys(changes)) if changes else '; only reads')
                                            + ('; stops to ask ' + ', '.join(asks) if asks else '') + ('; ' + waits if waits else ''))
        contract = self._contract(name)
        args = None if waits else self._arguments(action)[0]
        if self.readonly(name, args if args is not None else {}):
            return True, 'reads' + ('; ' + waits if waits else '')
        refusal = contract['grant_factory'](args or {}) if contract.get('grant_factory') else None
        stale = contract['stale_factory'](args or {}) if contract.get('stale_factory') and not refusal else None
        if refusal or stale:
            return False, refusal or stale
        tool = self.tools[name]
        does = str(tool.get('description') or '').split('. ')[0].strip().rstrip('.')[:140]
        if waits:
            return True, 'changes: ' + does + '; ' + waits
        rows = [row for row in (contract['checks_factory'](args) if contract.get('checks_factory') else contract.get('checks', []))
                if row.get('observer') and not row.get('parameters')]
        if not rows:
            return False, self._uncheckable(name)
        from .host_effects import named_files
        there = named_files(self.root, args) if self.root else ''
        how = '; '.join(dict.fromkeys('its own records, and the files it names' if row.get('host') else
                                      str(row.get('expectation') or row['name'].replace('-', ' ')) for row in rows))[:240]
        return True, 'changes: ' + does + ('; ' + there if there else '') + '; host checks: ' + how

    def _foreseen(self, sources, first=1):
        """(every line fine, E and X rows) for a run of statements, without stopping at the first mistake."""
        fine, text = True, ''
        for number, raw in enumerate(sources, first):
            source = raw.strip()
            if not source or source.startswith('--'):
                continue
            try:
                if not re.match(r'(?:do |run )?[A-Za-z_][\w.-]*\(|G-|G(?:\s+[\w.-]+)?:', source):
                    raise ValueError('not a CL statement: write one call per line, e.g. files.list(path="docs")')
                ok, said = self.foresee(source)
            except Exception as exc:  # noqa: BLE001 - the reason a line would be refused is the answer
                ok, said = False, ' '.join(str(exc).split())
            fine = fine and ok
            text += ('E ' if ok else 'X ') + str(number) + ' ' + ' '.join(source.split())[:70] + ' -> ' + said[:600] + '\n'
        return fine, text

    def execute(self, text, *, action_id='', batch_id=''):
        notes = NOTES.get()
        token = NOTES.set([]) if notes is None else None
        try:
            value = self._execute(text, action_id=action_id, batch_id=batch_id)
            notes = NOTES.get() or []
            if notes:
                # Every repair the host made is said, so the agent learns the plain form while the batch still runs.
                value['text'] = ''.join('I ' + row + '\n' for row in notes) + value['text']
                value['repairs'] = list(notes)
            return value
        finally:
            if token is not None:
                NOTES.reset(token)

    def _execute(self, text, *, action_id='', batch_id=''):
        with self.lock:
            identity = action_id or batch_id or 'cl-'+uuid.uuid4().hex
            results = []
            ignored = []
            goals_before = list(self.goals)
            try:
                sources = list(logical_lines(text))
                if any(re.fullmatch(r'plan\s*(?:\(\s*\))?', raw.strip()) for raw in sources[:3]):
                    fine, rows = self._foreseen([raw for raw in sources if not re.fullmatch(r'plan\s*(?:\(\s*\))?', raw.strip())])
                    said = 'R plan ' + ('ok' if fine else 'refused') + ': nothing ran\n' + rows
                    if fine:
                        said += 'Q send the same lines without plan() to run them\n'
                    return {'ok':fine,'status':'ok' if fine else 'refused','text':said,'results':[{'ok':fine,'status':'ok' if fine else 'refused','ran':False,'cl':said}],'doneStatus':self.done_status}
                for ordinal,raw in enumerate(sources):
                    source = raw.strip()
                    # G- withdraws a goal or a stuck requested action; it was never recognised as a statement before.
                    if (not re.match(r'(?:do |run )?[A-Za-z_][\w.-]*\(',source) and not re.match(r'G(?:\s+[\w.-]+)?:',source)
                            and not source.startswith('G-')):
                        if source and not source.startswith('--'): ignored.append(source)
                        continue
                    try: result = self._execute_one(source,identity+':'+str(ordinal))
                    except Exception as exc:
                        status = 'stale' if isinstance(exc,StaleHandleError) else 'refused'
                        said = plain_reason(exc, self.root)
                        result = {'ok':False,'status':status,'error':said,'cl':'R batch '+status+'\n'+refused_line(said, ordinal+1 if len(sources)>1 else 0)}
                        goal = re.match(r"^\s*G(?:\s+[\w.-]+)?:\s*", raw)
                        if goal:
                            # Logical action lines may contain raw multiline strings. Report
                            # the physical position in the batch, preserving the original reason.
                            line = 1 + sum(item.count("\n") + 1 for item in sources[:ordinal])
                            column = goal.end() + max(1, getattr(exc, "offset", None) or 1)
                            cause = exc
                            for _ in range(8):
                                if cause is None:
                                    break
                                position = next((match for item in getattr(cause, "__notes__", ())
                                                 if isinstance(item, str) and
                                                 (match := re.fullmatch(r"CL goal line 1, column (\d{1,5})", item))), None)
                                if position:
                                    # AST offsets count UTF-8 bytes. The single-line G display counts characters.
                                    byte_offset = max(0, int(position[1]) - 1)
                                    prefix = raw[goal.end():].encode("utf-8")[:byte_offset]
                                    column = goal.end() + 1 + len(prefix.decode("utf-8", errors="ignore"))
                                    break
                                cause = cause.__context__
                            result["sourceLocation"] = {"line": line, "column": column}
                            result["cl"] += f"X goal at line {line}, column {column}\n"
                    results.append(result)
                    if not result['ok']:
                        # A call refused before it ran (wrong argument, unknown kind) can never meet the G lines this
                        # batch wrote for it; keeping them made the corrected retry's done() refuse (11 Dec: pane.show
                        # kind='image' was refused, then kind='perception' opened the pane but done() said -G). A refused
                        # done() is the goal at work: dropping it there let the next done() pass without it (15 Dec).
                        if result.get('status') == 'refused' and not re.match(r'(?:do |run )?done\(', source) and re.match(r'(?:do |run )?[A-Za-z_][\w.-]*\(', source):
                            authored = [goal for goal in self.goals if goal not in goals_before]
                            if authored:
                                self.goals = [goal for goal in self.goals if goal not in authored]
                                self.goal_states = {}
                                self.invalidate_done()
                                result['cl'] += 'I dropped ' + str(len(authored)) + ' goal' + ('s' if len(authored) > 1 else '') + ' this batch wrote for the refused call\n'
                        # The lines below did not run either; name their mistakes now, so one retry fixes them all.
                        fine, rows = self._foreseen(sources[ordinal + 1:], ordinal + 2)
                        waiting = [line for line in rows.splitlines() if line.startswith('X ')]
                        if rows:
                            below = len(rows.splitlines())
                            result['cl'] += ('Q the ' + ('line' if below == 1 else str(below) + ' lines') + ' below it did not run'
                                             + (', and these would be refused too:\n' + '\n'.join(waiting) if waiting else '') + '\n')
                        break
            except ValueError as exc:
                results.append({'ok':False,'status':'refused','error':str(exc),'cl':'R batch refused\n'+refused_line(exc)})
            if not results:
                # Nothing was a statement (22 Oct: lanes sent manual `C name: expr` check lines and got an empty
                # refusal). Say what runs instead of answering with no text.
                skipped = [line.strip() for line in sources if line.strip() and not line.strip().startswith('--')]
                reason = ('No CL statement ran: neyvia.cl runs calls, do/run lines and G: goals.'
                          + (' A manual check line (C name: expr) is a contract, not a statement: write G: <expr> then done().'
                             if any(re.match(r'C\s', line) for line in skipped) else '')
                          + (MANUAL_A_LINE if any(re.match(r'A\s', line) for line in skipped) else '')
                          + shell_hint(skipped)
                          + (' A bare name is not a statement and names do not carry over between batches: call the '
                             'observer again, or page a saved result with project(h1).'
                             if any(re.fullmatch(r'(?:run\s+)?[A-Za-z_]\w*', line) for line in skipped) else '')
                          + (' Skipped: ' + ' | '.join(line[:80] for line in skipped[:3]) if skipped else ' The program was empty.')
                          + ' Write one call per line, e.g. workspace.read(path="README.md"); help() lists what exists.')
                results.append({'ok':False,'status':'refused','error':reason,'cl':'R batch refused\n'+refused_line(reason)})
            elif ignored:
                # Plan 41: statements ran but other lines did not; say so (a skipped `A files.mkdir(...)` line used to
                # answer only "R G ok", and the chat believed its change had run).
                reason = ('Not run (not statements): ' + ' | '.join(line[:80] for line in ignored[:3])
                          + (MANUAL_A_LINE if any(re.match(r'A\s', line) for line in ignored) else ''))
                results[-1] = {**results[-1], 'skipped': ignored, 'cl': results[-1]['cl'] + 'X skipped -> ' + reason + '\n'}
            return {'ok':bool(results) and all(r['ok'] for r in results),'status':results[-1]['status'] if results else 'refused',
                    'text':''.join(row['cl'] for row in results),'results':results,'doneStatus':self.done_status}
