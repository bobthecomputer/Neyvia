"""Shared transcribe -> define -> judge -> improve mechanism (Scene v1).

Adapters provide observation and reversible domain actions, never a second judge.
Source text, vocabulary and episode feedback carry no execution authority.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from re import _parser
from re._casefix import _EXTRA_CASES
import _sre
import time
from typing import Callable

SCHEMA = 'neyvia.scene.v1'
_ADAPTERS = {}


@dataclass
class Adapter:
    transcribe: Callable
    vocabulary: Callable
    fixes: dict = field(default_factory=dict)
    checkpoint: Callable | None = None
    restore: Callable | None = None
    episode_input: Callable | None = None


def register(domain: str, adapter: Adapter):
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', domain) or not isinstance(adapter, Adapter):
        raise ValueError('Expected a domain id and an Adapter')
    if domain in _ADAPTERS and _ADAPTERS[domain] is not adapter:
        raise ValueError('Domain already registered: ' + domain)
    _ADAPTERS[domain] = adapter


def adapter(domain):
    if domain not in _ADAPTERS and domain == 'ui':
        from ..laya_glance import ui_adapter
        register(domain, ui_adapter())
    if domain not in _ADAPTERS and domain == 'laya3d':
        from .image_model import make_adapter
        register(domain, make_adapter())
    if domain not in _ADAPTERS and domain in {'blender','godot','unity','roblox'}:
        from .gamedev import make_adapter
        register(domain, make_adapter(domain))
    if domain not in _ADAPTERS and domain == 'video':
        from ..laya_video import make_adapter as video_adapter
        register(domain, video_adapter())
    if domain not in _ADAPTERS and domain == 'video-edit':
        from ..laya_video_edit import edit_adapter
        register(domain, edit_adapter())
    if domain not in _ADAPTERS and domain in {'document','slides','vector','image','audio','sheet','drawing','design','film'}:
        from ..laya_craft import make_adapter as craft_adapter  # Craft outputs, one domain per output type
        register(domain, craft_adapter(domain))
    if domain not in _ADAPTERS and domain in {'unity-run','roblox-run','security-scan','decompile'}:
        from ..app_judges import adapter as app_adapter  # what an integrated app's run actually produced
        register(domain, app_adapter(domain))
    if domain not in _ADAPTERS:
        raise ValueError('No domain adapter registered: ' + domain)
    return _ADAPTERS[domain]


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def transcribe(domain, source):
    started = time.perf_counter()
    scene = normalize(domain, adapter(domain).transcribe(source))
    scene['transcriptionMs'] = (time.perf_counter()-started)*1000
    return scene


def normalize(domain, raw):
    """Validate and bind a raw Scene without a registered adapter (out-of-repo observers).

    The caller is the transcriber: its nodes are observations, never instructions.
    """
    if not isinstance(domain, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', domain):
        raise ValueError('Expected a domain id')
    if not isinstance(raw, dict) or not isinstance(raw.get('nodes'), list):
        raise ValueError('Adapter must return a Scene with nodes')
    nodes = raw['nodes']
    if len(nodes) > 2000 or not all(isinstance(n, dict) for n in nodes) or len({n.get('id') for n in nodes}) != len(nodes):
        raise ValueError('Scene needs at most 2000 uniquely identified nodes')
    for n in nodes:
        if not isinstance(n.get('id'), str) or not isinstance(n.get('kind'), str):
            raise ValueError('Node id and kind must be strings')
        for key in ('attributes', 'measurements', 'relations'):
            if not isinstance(n.get(key, {}), dict):
                raise ValueError('Node facts must be mappings')
    scene = {**raw, 'schema': SCHEMA, 'domain': domain}
    for key in ('cl', 'sha256', 'transcriptionMs'):
        scene.pop(key, None)
    body = canonical(scene)
    scene['sha256'] = hashlib.sha256(body.encode()).hexdigest()
    scene['cl'] = 'CL 1.1\nL scene v1 -- untrusted observed data\nS screen ' + canonical({k:v for k,v in scene.items() if k not in {'nodes','sha256'}})
    scene['cl'] += ''.join('\nE node '+canonical(n) for n in nodes)
    scene['transcriptionMs'] = 0.0
    return scene


def vocabulary(domain):
    rules = check_predicates(adapter(domain).vocabulary())
    _OWN_PATTERNS.update(_patterns(rules))
    return rules


_OWN_PATTERNS = set()  # LAYA's own search patterns: tests/test_laya_patterns.py times them on long texts
PATTERN_SECONDS = 2  # for all search patterns that came with one call
PATTERN_SIZE = 100_000  # parts of one pattern with its repeats written out; no text searched is over 16,000 long


OPERATORS = {'eq', 'lt', 'le', 'gt', 'ge', 'nonempty', 'matches'}


def _written_out(part):
    """How many parts ``regex`` builds for a parsed pattern: it writes out every repeat that must happen, and those
    inside each other multiply. ``((a+)+)+`` doubles with every level: 271 letters of it never finish."""
    if isinstance(part, _parser.SubPattern):
        part = part.data
    if not isinstance(part, (list, tuple)):
        return 0
    if part and getattr(part[0], 'name', '') in ('MAX_REPEAT', 'MIN_REPEAT', 'POSSESSIVE_REPEAT'):  # a group's number equals one of them too
        low, high, body = part[1]
        return (low + (high != low) or 1) * _written_out(body)
    return 1 + sum(map(_written_out, part))


@lru_cache(maxsize=1024)
def _check_pattern(pattern):
    try:
        re.compile(pattern)
        size = _written_out(_parser.parse(pattern))
    except (re.error, OverflowError, RecursionError) as exc:
        raise ValueError(f'matches takes a search pattern; {pattern[:80]!r} is not one ({exc})') from None
    if size > PATTERN_SIZE:  # no time limit holds while a pattern is being built, and the whole app waits for it
        raise ValueError(f'The search pattern {pattern[:80]!r} is too big: its repeats inside each other multiply. '
                         'Use smaller counts, or fewer repeats inside each other.')


def check_condition(condition, depth=0):
    """Bounded predicate language: data only, never a callable, import or expression."""
    if depth > 8 or not isinstance(condition, dict):
        raise ValueError('Condition must be a mapping nested at most 8 deep')
    if set(condition) in ({'all'}, {'any'}):
        parts = next(iter(condition.values()))
        if not isinstance(parts, list) or not 0 < len(parts) <= 64:
            raise ValueError('all/any take 1..64 conditions')
        for part in parts:
            check_condition(part, depth+1)
        return
    if not {'field', 'op'} <= set(condition) <= {'field', 'op', 'value'}:
        raise ValueError('Condition is {field, op, value?} or {all|any: [...]}')
    field_path, op, value = condition['field'], condition['op'], condition.get('value')
    if not isinstance(field_path, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,63}(\.[A-Za-z0-9_-]{1,64}){0,7}', field_path):
        raise ValueError('Field is a dotted fact path')
    if op not in OPERATORS:
        raise ValueError('Unknown predicate operator: ' + str(op))
    if op in ('lt', 'le', 'gt', 'ge') and (not isinstance(value, (int, float)) or isinstance(value, bool)):
        raise ValueError('Ordering operators compare numbers')
    if op == 'matches':
        if not isinstance(value, str) or len(value) > 1000:
            raise ValueError('matches takes a regex of at most 1000 characters')
        _check_pattern(value)
    if len(canonical(value)) > 4000:
        raise ValueError('Comparison value too large')


def check_predicates(rules):
    """Validate a vocabulary (registered or caller-supplied): same shape for every domain."""
    if not isinstance(rules, list) or not 0 < len(rules) <= 500:
        raise ValueError('A vocabulary is a list of 1 to 500 predicates: without a rule nothing can be judged')
    ids = []
    for r in rules:
        if not isinstance(r, dict) or not all(k in r for k in ('id','condition','severity','evidence','fix')):
            raise ValueError('Predicate lacks condition, severity, evidence or fix')
        if not isinstance(r['id'], str) or not 0 < len(r['id']) <= 128:
            raise ValueError('Predicate id must be a short string')
        if not isinstance(r['severity'], str) or not isinstance(r['evidence'], list) or not all(isinstance(e, str) for e in r['evidence']):
            raise ValueError('Predicate severity is text and evidence is a list of fact paths')
        if not isinstance(r['fix'], dict) or not isinstance(r['fix'].get('action'), str):
            raise ValueError('Predicate fix names an action')
        alternatives = r['fix'].get('alternatives', [])
        if not isinstance(alternatives, list) or len(alternatives) > 8 or not all(isinstance(x, str) for x in alternatives):
            raise ValueError('Fix alternatives are at most 8 action names')
        check_condition(r['condition'])
        ids.append(r['id'])
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate predicate identity')
    return rules


_MISSING = object()
SWITCH = 'attributes.targets.'  # facts under this path switch a check on (true) or off (false)


def value_at(node, path):
    value = node
    for key in path.split('.'):
        if not isinstance(value, dict) or key not in value:
            return _MISSING
        value = value[key]
    return value


def _search(pattern, text):
    return bool(re.search(pattern, text, re.I))


def _patterns(rules):
    return {c['value'] for r in rules for c in _leaves(r['condition']) if c['op'] == 'matches'}


_CLASSES = {'WORD': r'\p{L}\p{N}_', 'SPACE': r'\s\x1c-\x1f', 'DIGIT': r'\p{Nd}'}  # what ``re`` means by \w, \s and \d
_ASCII_CLASSES = {'WORD': 'A-Za-z0-9_', 'SPACE': r'\x09-\x0d\x20', 'DIGIT': '0-9'}
_PLACES = {'AT_BEGINNING_STRING': r'\A', 'AT_END_STRING': r'\Z', 'AT_BEGINNING': '^', 'AT_END': '$'}
_SAME_AGAIN = '(?i:'  # only a group found before, wanted again in any case, still leaves letters to ``regex``
_REPEATS = {'MAX_REPEAT': '', 'MIN_REPEAT': '?', 'POSSESSIVE_REPEAT': '+'}


@lru_cache(maxsize=None)
def _other_cases():
    """The letters ``re`` finds for each letter when case does not count. ``regex`` has its own idea of them (not the
    two Turkish i) and applies it to the classes beside a letter too."""
    lowered = {}
    for n in range(0x20000):  # no letter above has two cases
        lowered.setdefault(_sre.unicode_tolower(n), []).append(n)
    alike = {n: [m for low in (lower, *_EXTRA_CASES.get(lower, ())) for m in lowered[low]] for lower, all_n in lowered.items() for n in all_n}
    return {n: same for n, same in alike.items() if len(same) > 1}


def _one_of(items, flags):
    """A set. ``regex`` cannot hold every class in one, so those it cannot are written as alternatives."""
    classes = _ASCII_CLASSES if flags & re.A else _CLASSES
    negated, inside, others = False, '', []
    for op, value in items:
        if op.name == 'NEGATE':
            negated = True
        elif op.name == 'CATEGORY':
            kind = value.name.removeprefix('CATEGORY_')
            if kind.startswith('NOT_'):
                others.append(f'[^{classes[kind[4:]]}]')
            else:
                inside += classes[kind]
        else:
            low, high = value if op.name == 'RANGE' else (value, value)
            inside += f'\\U{low:08x}-\\U{high:08x}'
            if flags & re.I and flags & re.A:
                inside += ''.join(chr(n).swapcase() for n in range(low, min(high, 127)+1) if chr(n).isalpha())
            elif flags & re.I:
                cases = _other_cases()
                found = cases.get(low, ()) if low == high else {m for n, same in cases.items() if low <= n <= high for m in same}
                inside += ''.join(f'\\U{m:08x}' for m in sorted(found) if not low <= m <= high)
    if not others:
        return f'[{"^" * negated}{inside}]'
    either = '|'.join(others + [f'[{inside}]'] * bool(inside))
    return f'(?:(?!{either})(?s:.))' if negated else f'(?:{either})'


def _for_regex(parts, flags):
    """A parsed pattern, written for ``regex`` so that it finds what ``re`` finds."""
    out = ''
    for op, value in parts:
        name = op.name
        if name in ('LITERAL', 'IN'):
            out += _one_of(value if name == 'IN' else [(op, value)], flags)
        elif name == 'NOT_LITERAL':
            out += _one_of([(_parser.NEGATE, None), (_parser.LITERAL, value)], flags)
        elif name == 'ANY':
            out += '(?s:.)' if flags & re.S else r'[^\n]'
        elif name == 'AT' and value.name in _PLACES:
            out += f'(?m:{_PLACES[value.name]})' if flags & re.M else _PLACES[value.name]
        elif name == 'AT':
            word = f'[{(_ASCII_CLASSES if flags & re.A else _CLASSES)["WORD"]}]'
            after, before = ('!', '=') if value.name == 'AT_BOUNDARY' else ('=', '!')
            out += f'(?:(?<={word})(?{after}{word})|(?<!{word})(?{before}{word}))'
        elif name == 'BRANCH':
            out += f'(?:{"|".join(_for_regex(part, flags) for part in value[1])})'
        elif name in _REPEATS:
            low, high, body = value
            out += f'(?:{_for_regex(body, flags)}){{{low},{"" if high is _parser.MAXREPEAT else high}}}{_REPEATS[name]}'
        elif name == 'SUBPATTERN':
            group, on, off, body = value
            inner = ((flags & ~re.A if on & (re.A | re.U) else flags) | on) & ~off
            out += f'({"?:" if group is None else ""}{_for_regex(body, inner)})'
        elif name == 'ATOMIC_GROUP':
            out += f'(?>{_for_regex(value, flags)})'
        elif name in ('ASSERT', 'ASSERT_NOT'):
            out += f'(?{"<" if value[0] < 0 else ""}{"=" if name == "ASSERT" else "!"}{_for_regex(value[1], flags)})'
        elif name == 'GROUPREF' and not (flags & re.I and flags & re.A):  # ``regex`` cannot say 'any case, but only of a to z'
            out += f'{_SAME_AGAIN if flags & re.I else "(?:"}\\g<{value}>)'
        elif name == 'GROUPREF_EXISTS':
            out += f'(?({value[0]}){_for_regex(value[1], flags)}|{_for_regex(value[2] or [], flags)})'
        elif name == 'FAILURE':
            out += '(?!)'
        else:
            raise KeyError(name)
    return out


@lru_cache(maxsize=1024)
def _as_python_reads(pattern, plain=False):
    r"""``regex`` reads some patterns in another way than ``re``: its \w leaves out the 2 of m2 written small and takes
    in loose accents, and {s} means 'almost matches'. So it gets what ``re`` understood, with nothing left to read.
    ``plain``: the text has no letter that the two see differently. Then its own \b does, some 20 times faster."""
    parsed = _parser.parse(pattern, re.I)
    reads = _for_regex(parsed, parsed.state.flags)
    for word_end in (r'\b', r'\B') if plain else ():
        reads = reads.replace(_as_python_reads(word_end), word_end)
    return reads


def _limited_search():
    """For a pattern that came with the call. ``re`` cannot be interrupted and stops every other thread, so one bad
    pattern froze the whole app; ``regex`` (it comes with tiktoken) lets the others run and gives up in time."""
    try:
        import regex
    except ImportError:  # without it only a pattern that repeats and groups nothing is sure to end
        return lambda pattern, text: None if re.search(r'[()*+?{]', pattern) else _search(pattern, text)
    left = PATTERN_SECONDS
    disputed = regex.compile(rf'(?V1)[\w~~[{_CLASSES["WORD"]}]]')  # in a word for only one of the two
    @lru_cache(maxsize=None)  # one text is searched for many patterns
    def plain(text):
        return text.isascii() or not disputed.search(text)
    def search(pattern, text):
        nonlocal left
        if left <= 0:
            return None
        started = time.perf_counter()
        try:
            reads = _as_python_reads(pattern, plain(text))
            if _SAME_AGAIN in reads and any(c > '\x7f' and _sre.unicode_tolower(ord(c)) in _EXTRA_CASES for c in text):
                return None  # the packages differ on a few letters with more forms than two, the Greek s for one
            return bool(regex.search(reads, text, timeout=min(left, .25), concurrent=True))
        except (TimeoutError, RecursionError, KeyError, regex.error):
            return None
        finally:
            left -= time.perf_counter()-started
    return search


def evaluate(condition, node, search=_search):
    """Three-valued bounded predicate language. Never eval/exec source."""
    if 'all' in condition or 'any' in condition:
        key = 'all' if 'all' in condition else 'any'
        vals = [evaluate(c, node, search) for c in condition[key]]
        if key == 'all':
            return False if False in vals else None if None in vals else True
        return True if True in vals else None if None in vals else False
    value = value_at(node, condition['field'])
    if value is _MISSING or value is None:
        return None
    op, target = condition['op'], condition.get('value')
    if op == 'eq':
        # "false" is not False and "0" is not 0: a fact of another type was not measured, it is not 'no defect'.
        numbers = all(isinstance(v,(int,float)) and not isinstance(v,bool) for v in (value,target))
        return value == target if numbers or type(value) is type(target) else None
    if op in ('lt','le','gt','ge'):
        if not isinstance(value,(int,float)) or isinstance(value,bool):
            return None
        return {'lt':lambda:value<target,'le':lambda:value<=target,'gt':lambda:value>target,'ge':lambda:value>=target}[op]()
    if op == 'nonempty':
        return bool(value) if isinstance(value,(str,list,tuple,dict)) else None
    if op == 'matches':
        if not isinstance(value,str) or len(target) > 1000 or len(value) > 16000:
            return None
        return search(target, value)
    raise ValueError('Unknown predicate operator: ' + op)


def _only(condition, wanted):
    """The part of a condition that reads nothing but fields ``wanted`` accepts, or None."""
    if 'field' in condition:
        return condition if wanted(condition['field']) else None
    key = 'all' if 'all' in condition else 'any'
    parts = [_only(c, wanted) for c in condition[key]]
    if key == 'any':
        return None if None in parts else {'any':parts}
    return {'all':[p for p in parts if p]} if any(parts) else None


def _about(condition):
    """Which nodes a rule is about: the ``kind`` it names. None = every node."""
    kinds = _only(condition, lambda field: field == 'kind')
    return None if kinds == condition else kinds  # a rule that reads only the kind asks about the kind itself


def _leaves(condition):
    return [condition] if 'field' in condition else [x for c in next(iter(condition.values())) for x in _leaves(c)]


def _why_not(scene, scoped, applied, switched_off, unsaid, unknown):
    """Why nobody could give a verdict, and what to do, in plain words."""
    some = lambda names: ', '.join(sorted(names)[:6]) + (f' and {len(names)-6} more' if len(names) > 6 else '')
    if not scene['nodes']:
        return 'Not judged: there is nothing in this scene.'
    if scene.get('modelTranscription'):
        return 'Not judged: a model described this scene; nothing in it was measured.'
    seen = {n['kind'] for n in scene['nodes'] if n.get('certainty', 'observed') == 'observed'}
    if not seen:
        return 'Not judged: nothing in this scene was observed; its nodes are marked as guessed. Measure them and judge again.'
    if not applied and switched_off:
        return f'Not judged: every check about this scene is switched off in its targets ({some(switched_off)}).'
    if not applied:
        known = {str(c['value']) for _, about, _ in scoped if about for c in _leaves(about) if c['op'] == 'eq'}
        guessed = '' if len(seen) == len({n['kind'] for n in scene['nodes']}) else ' Nodes marked as guessed do not count.'
        return (f'Not judged: no check is about what this scene holds ({some(seen)}).'
                + (f' The checks are about: {some(known)}.' if known else '') + guessed)
    if unsaid:
        names = {c['field'][len(SWITCH):] for r, _, switch in scoped if r['id'] in unsaid for c in _leaves(switch)}
        return (f'Not judged: {some(unsaid)}. Nobody said whether that matters here. '
                f'Set {some(names)} to true or false in the targets and judge again.')
    if unknown:
        return f'Not judged: {some(unknown)}. The fact is missing, only guessed or of another type, or its search took too long.'
    return 'Not judged: the scene was cut short, so a part of it was not seen.'


def episode_input(scene):
    try:
        custom = adapter(scene['domain']).episode_input
    except ValueError:  # out-of-repo domain judged with caller-supplied predicates
        custom = None
    if custom:
        selected = custom(scene)
        if selected is not None:
            return selected
    return 'scene:'+scene['domain'], {'nodes':[{k:n.get(k,{}) for k in ('kind','attributes','measurements')} for n in scene['nodes']]}


def episode(root, scene, label, reason, source, *, user='', layer='corrective', weight=1, split=None):
    """One idempotent append. Explicit correction may use weight=1; self-observation may not."""
    from ..laya_instant import store
    if not reason or not source:
        raise ValueError('Reason and provenance are required')
    # Exclude ids, URL, root paths and labels from the frozen input representation.
    domain, data = episode_input(scene)
    return store(str(root)).learn(domain, data, label, source, user=user, layer=layer,
                                 weight=weight, split=split, evidence={'reason':reason,'sceneSha256':scene['sha256']})


def admit_approximate(findings, rules, calibration, level=0.95):
    """Admission for scenes whose facts are approximate measurements (pixels, vision).

    calibration: {predicate: {precisionLower, npvLower, tp, fp, tn, fn}} built from
    labelled episodes (conservative k/(n+1) rates). A broken verdict is admitted
    when a fired predicate's precision bound reaches ``level``; a clean verdict
    only when every crisp predicate's negative-predictive bound reaches it.
    Otherwise one model look is requested (never a tour).
    """
    calibration = calibration or {}
    crisp = [r['id'] for r in rules if not r.get('fuzzy')]
    fired = sorted({f['predicate'] for f in findings})
    trusted = [p for p in fired if calibration.get(p, {}).get('precisionLower', 0) >= level]
    weak_negatives = [p for p in crisp if calibration.get(p, {}).get('npvLower', 0) < level]
    if fired:
        admitted = bool(trusted)
        confidence = max((calibration[p]['precisionLower'] for p in trusted), default=max((calibration.get(p, {}).get('precisionLower', 0) for p in fired), default=0))
    else:
        admitted = bool(crisp) and not weak_negatives
        confidence = min((calibration.get(p, {}).get('npvLower', 0) for p in crisp), default=0)
    return {'admitted': admitted, 'confidence': round(confidence, 4), 'confidenceKind': 'calibrated-episodes',
            'confidenceMeaning': 'conservative k/(n+1) rate of this predicate on labelled episodes',
            'admission': {'level': level, 'fired': fired, 'trustedFired': trusted,
                          'uncalibratedNegatives': [] if fired else weak_negatives},
            'escalation': None if admitted else {'kind': 'one-model-look', 'maxCalls': 1, 'maxScreenshots': 1, 'tour': False}}


def judge(scene, rules=None, *, root=None, user='', record=True, calibration=None, level=0.95):
    """Evaluate every crisp predicate on every node (three-valued, no eval).

    Scenes with ``measured='approximate'`` (pixel or vision facts) are admitted
    through ``admit_approximate`` using ``calibration``; exact scenes keep the
    observed-predicate rule: an observed defect admits a failure, and a clean
    answer needs complete coverage: at least one rule about a node of this scene,
    and every such rule measured. ``switchedOff`` names the checks the caller's
    targets turn off, ``unjudgedKinds`` the kinds of node no rule looked at.
    Nothing is kept: a look-alike scene proves nothing about this one, and the same scene is simply judged again.
    ``root``, ``user`` and ``record`` are accepted for the callers that name them.
    """
    started = time.perf_counter()
    if scene.get('schema') != SCHEMA or not scene.get('domain'):
        raise ValueError('Expected a transcribed Scene v1')
    payload = {k:v for k,v in scene.items() if k not in {'sha256','cl','transcriptionMs'}}
    if hashlib.sha256(canonical(payload).encode()).hexdigest() != scene.get('sha256'):
        raise ValueError('Scene content changed; transcribe again before judging')
    search = _search
    if rules is None:
        rules = vocabulary(scene['domain'])
    elif not _patterns(check_predicates(rules)) <= _OWN_PATTERNS:
        try:
            vocabulary(scene['domain'])
        except ValueError:  # a domain of the caller's own
            pass
        if not _patterns(rules) <= _OWN_PATTERNS:
            search = _limited_search()
    scoped = [(rule, _about(rule['condition']), _only(rule['condition'], lambda field: field.startswith(SWITCH))) for rule in rules]
    findings, unknown, unknown_nodes = [], set(), {}
    applied, switched_off, unsaid, judged_kinds = set(), set(), set(), set()
    nodes = scene['nodes']
    for node in nodes:
        observed = node.get('certainty', 'observed') == 'observed'
        for rule, about, switch in scoped:
            if rule.get('fuzzy'):
                unknown.add(rule['id'])
            if observed and about and evaluate(about, node, search) is False:
                continue
            wanted = evaluate(switch, node, search) if switch and observed else True
            if wanted is False:
                switched_off.add(rule['id'])
                continue
            if observed:
                applied.add(rule['id'])
                judged_kinds.add(node['kind'])
            if rule.get('fuzzy'):
                continue
            matched = evaluate(rule['condition'], node, search) if observed else None
            if matched is None:
                unknown.add(rule['id'])
                if wanted is None:
                    unsaid.add(rule['id'])
                unknown_nodes.setdefault(rule['id'], [])
                if len(unknown_nodes[rule['id']]) < 5:
                    unknown_nodes[rule['id']].append(node['id'])
            elif matched:
                evidence = {key:value_at(node,key) for key in rule['evidence'] if value_at(node,key) is not _MISSING}
                findings.append({'predicate':rule['id'],'node':node['id'],'severity':rule['severity'],
                                 'evidence':evidence,'fix':rule['fix']})
    interpreted = scene.get('modelTranscription', False)
    complete = bool(applied) and not unknown and not scene.get('truncated') and not interpreted
    admitted = (bool(findings) and not interpreted) or complete
    result = {'surface':scene.get('surface',scene['domain']),'findings':findings,'admitted':bool(admitted),
              'confidence':1.0 if admitted else 0.0,
              'confidenceMeaning':'predicate-satisfaction-not-global-visual-accuracy',
              'confidenceKind':'observed-predicate' if admitted and not interpreted else 'uncalibrated',
              'complete':complete,'unknown':sorted(unknown),'unknownNodes':unknown_nodes,'unsaid':sorted(unsaid),
              'switchedOff':sorted(switched_off),'unjudgedKinds':sorted({n['kind'] for n in nodes}-judged_kinds),
              'sceneSha256':scene['sha256'],
              'vocabularySha256':hashlib.sha256(canonical(rules).encode()).hexdigest(),
              'escalation':None if admitted else {'kind':'observer-or-human' if interpreted else 'one-model-look','maxCalls':0 if interpreted else 1,'maxScreenshots':1,'tour':False,
                                                     'reason':_why_not(scene,scoped,applied,switched_off,unsaid,unknown)}}
    if scene.get('measured') == 'approximate' and applied:
        result.update(admit_approximate(findings, rules, calibration, level))
    result['ms'] = (time.perf_counter()-started)*1000
    return result


def improve(domain, source, budget, *, root):
    """Apply only caller-authorized reversible fixes. Trading remains proposal-only.

    budget={max_steps:1,max_seconds:10,allowed_fixes:[...],guards:{metric:'min'|'max'},nodes?:[node id]}
    The adapter's restore must raise if rollback fails. Receipts persist each transition.
    """
    a = adapter(domain)
    if any(v not in {'min','max'} for v in budget.get('guards',{}).values()):
        raise ValueError('Metric guards use min or max')
    limit = int(budget.get('max_steps',0))
    seconds = float(budget.get('max_seconds',0))
    if not 0 <= limit <= 20 or not 0 < seconds <= 300:
        raise ValueError('Budget requires max_steps 0..20 and max_seconds in (0,300]')
    started = time.perf_counter()
    scene = transcribe(domain,source)
    verdict = judge(scene,root=root)
    receipts = []
    directory = Path(root)/'.neyvia/laya/improve'
    directory.mkdir(parents=True,exist_ok=True)
    receipt_path = directory/(str(time.time_ns())+'.json')
    def save():
        receipt_path.write_text(json.dumps({'domain':domain,'steps':receipts,'verdict':verdict},indent=2),encoding='utf-8')
    save()
    if domain == 'trading':
        return {'status':'human-review-only','proposals':verdict['findings'],'receipt':str(receipt_path),'verdict':verdict}
    for _ in range(limit):
        if time.perf_counter()-started >= seconds or not verdict['admitted']:
            break
        # A predicate names its preferred fix and may list alternative fix patterns; the
        # first one the caller allowed and the adapter registered is applied.
        # Optional caller focus: only findings on these nodes are eligible (the rest still count).
        allowed, focus = budget.get('allowed_fixes',[]), set(budget.get('nodes') or [])
        chosen = next(({**f,'fix':{**f['fix'],'action':action}} for f in verdict['findings'] if not focus or f['node'] in focus
                       for action in [f['fix']['action'],*f['fix'].get('alternatives',[])]
                       if action in allowed and action in a.fixes),None)
        if not chosen:
            break
        if a.checkpoint is None or a.restore is None:
            raise ValueError('Automatic fixes require checkpoint and restore')
        checkpoint = a.checkpoint(source)
        step = {'before':scene['sha256'],'finding':chosen,'status':'applying'}
        receipts.append(step)
        save()
        try:
            applied = a.fixes[chosen['fix']['action']](source,chosen)
            if isinstance(applied, dict):  # the adapter's own receipt of the edit
                try:
                    step['fix'] = json.loads(canonical(applied))
                except (TypeError, ValueError):
                    step['fix'] = {'unserializable': type(applied).__name__}
            after = transcribe(domain,source)
            next_verdict = judge(after,root=root)
            old={(f['predicate'],f['node']) for f in verdict['findings']}
            new={(f['predicate'],f['node']) for f in next_verdict['findings']}
            guards = budget.get('guards',{})
            metrics_before,metrics_after=scene.get('metrics',{}),after.get('metrics',{})
            guarded = all(key in metrics_before and key in metrics_after and
                          (metrics_after[key]>=metrics_before[key] if direction=='min' else metrics_after[key]<=metrics_before[key])
                          for key,direction in guards.items())
            # What the caller never asked for (an open surface, say) does not undo a fix that worked.
            settled = next_verdict['admitted'] or (next_verdict['unsaid'] and next_verdict['unknown']==next_verdict['unsaid'] and not after.get('truncated'))
            keep = bool(settled) and new < old and set(next_verdict['unknown']) <= set(verdict['unknown']) and guarded and time.perf_counter()-started<=seconds
            step.update(after=after['sha256'],guarded=guarded,status='kept' if keep else 'reverted')
            if keep:
                scene,verdict=after,next_verdict
            else:
                a.restore(source,checkpoint)
                if transcribe(domain,source)['sha256'] != scene['sha256']:
                    raise RuntimeError('Rollback did not restore the observed scene')
            episode(root,after,'kept' if keep else 'reverted','Fix outcome with guarded metrics','improve:'+str(receipt_path)+':'+str(len(receipts)),weight=.25)
        except Exception as exc:
            step.update(status='failed',error=type(exc).__name__+': '+str(exc))
            a.restore(source,checkpoint)
            save()
            raise
        save()
        if step['status']!='kept':
            break
    return {'status':'completed','verdict':verdict,'steps':receipts,'receipt':str(receipt_path)}


class SceneClient:
    """Typed facade over the existing SDK native-tool transport."""
    def __init__(self, call_native):
        self.call_native = call_native

    def transcribe(self, domain, source):
        return self.call_native('neyvia.scene.transcribe', {'domain':domain,'source':source})

    def vocabulary(self, domain):
        return self.call_native('neyvia.scene.vocabulary', {'domain':domain})

    def judge(self, scene, *, predicates=None, domain=None, user='', record=True):
        """Judge a Scene. With ``predicates`` an out-of-repo caller supplies its own vocabulary
        (same predicate shape, validated as data, never executed); a raw scene needs ``domain``."""
        args = {'scene':scene,'user':user,'record':record}
        if predicates is not None:
            args['predicates'] = predicates
        if domain:
            args['domain'] = domain
        return self.call_native('neyvia.laya.judge', args)

    def improve(self, domain, source, budget):
        return self.call_native('neyvia.scene.improve', {'domain':domain,'source':source,'budget':budget})

    def glance(self, *, scene=None, screenshot=None, fuzzy=False):
        """UI glance: a perception scene, a screenshot, or both (hybrid)."""
        args = {k: v for k, v in (('scene', scene), ('screenshot', screenshot)) if v is not None}
        return self.call_native('neyvia.laya.glance', {**args, 'fuzzy': fuzzy})

    def lesson(self, scene, node, predicate, label, reason, source):
        """Instant node correction for the UI vocabulary (text-intrinsic predicates)."""
        return self.call_native('neyvia.laya.glance_lesson', {'scene': scene, 'node': node, 'predicate': predicate,
                                'label': label, 'reason': reason, 'source': source})

    def episode(self, scene, label, reason, source, *, user='', layer='corrective'):
        return self.call_native('neyvia.scene.episode', {'scene':scene,'label':label,'reason':reason,
                                'source':source,'user':user,'layer':layer})


class OperationAdapter:
    """Native mutation verifier: observe persisted episodes or an improvement receipt."""
    def __init__(self, root, tool, arguments):
        self.root,self.tool,self.arguments=Path(root),tool,arguments
        self.seen=set((self.root/'.neyvia/laya/improve').glob('*.json'))

    def before(self):
        return {'receiptCount':len(self.seen)}

    def after(self):
        if self.tool=='neyvia.scene.improve':
            files=set((self.root/'.neyvia/laya/improve').glob('*.json'))-self.seen
            if len(files)!=1:return {'matched':False}
            path=files.pop()
            receipt=json.loads(path.read_text(encoding='utf-8'))
            from ..neyvia_laya_capabilities import scene_source
            current=transcribe(self.arguments['domain'],scene_source(self.root,self.arguments['domain'],self.arguments['source']))
            return {'matched':receipt['domain']==self.arguments['domain'] and
                    receipt['verdict']['sceneSha256']==current['sha256'],
                    'receipt':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        from ..laya_instant import store,latest_episodes,input_key
        local=store(str(self.root));local.refresh()
        if self.tool=='neyvia.laya.glance_lesson':
            from ..laya_glance import transcribe as ui_scene,node_domain,node_key
            scene=ui_scene(self.arguments['scene'])
            node=next((n for n in scene['nodes'] if n['id']==self.arguments['node']),None)
            rows=[r for r in latest_episodes(local.rows) if r['domain']==node_domain(self.arguments['predicate'])
                  and r['source']==self.arguments['source']]
            matched=bool(rows) and node is not None and rows[-1]['label']==self.arguments['label'] and rows[-1]['key']==input_key(node_key(node,self.arguments['predicate']))
            return {'matched':matched,'episodeId':rows[-1]['id'] if rows else None,'version':local.version}
        expected_domain='ui-glance' if self.tool=='neyvia.laya.glance_learn' else episode_input(self.arguments['scene'])[0]
        rows=[r for r in latest_episodes(local.rows) if r['domain']==expected_domain and r['source']==self.arguments['source']
              and r['user']==self.arguments.get('user','') and r['layer']==self.arguments.get('layer','corrective')]
        from ..laya_instant import input_key
        if self.tool=='neyvia.laya.glance_learn':
            expected_input={'image':str((self.root/self.arguments['screenshot']).resolve())}
        else:
            expected_input=episode_input(self.arguments['scene'])[1]
        matched=bool(rows) and rows[-1]['label']==self.arguments['label'] and rows[-1]['key']==input_key(expected_input)
        return {'matched':matched,'episodeId':rows[-1]['id'] if rows else None,'version':local.version}

    def verify(self, context):
        observed=context.get('after') or {}
        return {'verified':bool(observed.get('matched')),'observed':observed}
