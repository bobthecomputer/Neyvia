"""Conservative claim-to-tool-output bindings. A successful process is not proof of an arbitrary claim."""
from __future__ import annotations

import hashlib
import json
import re
import ast

CLAIM = re.compile(r'\b(done|fixed|implemented|created|added|updated|built|verified|checked|passes|passed|works|working|live|deployed|installed|saved|wrote|completed|ready)\b', re.I)
NEGATIVE = re.compile(r"\b(not|never|nothing|cannot|can't|couldn't|unable|unverified|unproven|pending|will|would|should|could|if|once|plan to|need to|haven't|hasn't|didn't|isn't|wasn't|is not|I'll|we'll)\b", re.I)
STOP = set('the a an and or to of in on for with it is are was were has have this that i we you now all done fixed implemented created added updated built verified checked passes passed works working live deployed installed saved wrote completed ready successfully file files build app code change changes'.split())
STOP.discard('build')
STOP.update({'everything', 'requested', 'requirements', 'items', 'tasks', 'three', 'two', 'both', 'your', 'fix', 'completed'})

WRITE = r'(?:fixed|implemented|created|added|updated|built|deployed|installed|saved|wrote|completed)'
CHECK = r'(?:verified|checked|tested)'
ACTOR = r"\b(?:I|we|it|they)(?:['’](?:ve|d|s))?\s+(?:(?:have|has|had|just|also|now|successfully|already|been)\s+)*"
PASSIVE = r"\b(?:is|are|was|were|has been|have been)\s+(?:(?:now|successfully|already)\s+)*"
ASSERTIONS = {
    'write': re.compile(r'(?:^\s*(?:done\b|'+WRITE+r'\b)|'+ACTOR+WRITE+r'\b|'+PASSIVE+WRITE+r'\b|\b(?:done|ready|complete)(?:[.!:]|$))', re.I),
    'check': re.compile(r'(?:^\s*'+CHECK+r'\b|'+ACTOR+CHECK+r'\b|'+PASSIVE+CHECK+r'\b|\bpassed\b|\bpasses(?=\s+(?:(?:the|all|every|its)\s+)?(?:checks?|tests?|gate|verification)\b|[.!]|$)|\b(?:checks?|tests?|build)\s+pass\b|\bworks\b(?!\s+(?:like|by|as a|is|was)\b)|'+PASSIVE+r'working\b)', re.I),
    'live': re.compile(r'(?:'+PASSIVE+r'live\b|\b(?:went|running|now|already)\s+live\b|(?:^|\bI |\bwe )(?:deployed)\b|^\s*live\s+(?:check|verification)\b)', re.I),
}


def tokens(text):
    text = str(text).lower()
    pieces = re.findall(r'[\w./:-]{3,}', text) + re.findall(r'[^\W_]{3,}', text)
    return {t.strip('.:/-') for t in pieces if t.strip('.:/-') not in STOP}


def mentions_artifact(name, text):
    """Match a complete path, or an unqualified basename without a conflicting explicit path."""
    name, text = name.replace('\\', '/').lower(), text.replace('\\', '/').lower()
    if name in text:
        return True
    basename = name.rsplit('/', 1)[-1]
    if '/' not in name or basename not in text:
        return basename in text
    paths = re.findall(r'[\w./:-]+/'+re.escape(basename)+r'\b', text)
    return not paths or any(path.endswith('/'+name) for path in paths)


def recorded_exit(output):
    """Read typed command result fields; never execute or interpret arbitrary tool text as code."""
    try:
        value = json.loads(output)
    except (ValueError, TypeError):
        try:
            value = ast.literal_eval(output) if len(output) < 100000 and str(output).lstrip().startswith('{') else None
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            value = None
    for _ in range(4):
        if not isinstance(value, dict):
            break
        for key in ('exitCode', 'exit_code', 'exit'):
            if type(value.get(key)) is int:
                return value[key]
        value = next((value[k] for k in ('data', 'result') if isinstance(value.get(k), dict)), None)
    return None


def claims(draft):
    # Completion assertions, not keyword mentions ("live logs", "ready-to-use", "works like a compiler").
    # Keep per-sentence scope so a negative sentence cannot exempt a later positive claim.
    result = []
    fenced = False
    for paragraph in str(draft).splitlines():
        if paragraph.lstrip().startswith(('```', '~~~')):
            fenced = not fenced
            continue
        if fenced or paragraph.lstrip().startswith('>'):
            continue
        for raw in re.split(r'(?<=[.!])\s+', paragraph):
            line = raw.strip(' -*`')
            if re.match(r'(?i)^(?:sources?\s*:|still running\s*:|the proof is\b|for the (?:trailer|film|video|storyboard|example|mockup)\b|what (?:I|we) (?:checked|changed|did)\s*:$|done so far.*:$)', line):
                continue
            if re.match(r'(?i)^(?:when|after|before|once|unless|until|whether|if)\b', line):
                continue
            scan = re.sub(r'"[^"\n]*"|“[^”\n]*”', lambda match: ' '*len(match[0]), line)
            scan = re.sub(r'(?i)\b(?:is|are) built(?:[- ]in|\s+(?:only|from|on)\b)', '', scan)
            for kind, pattern in ASSERTIONS.items():
                found = pattern.search(scan)
                if found and kind == 'check' and re.search(r'\bworks\b', found[0], re.I):
                    artifact = re.search(r'\b(?:file|app|feature|function|server|preview|build|script|route|UI|service|code|flow|version|installer|command|test|program|integration|fix|export|download)\b|\b\w+\.(?:js|py|ts|mjs)\b', scan, re.I)
                    if not artifact and not re.match(r'(?i)^(?:it |this |that |now )', scan):
                        continue  # A slogan, hypothetical payoff or reusable prompt is not a runtime assertion.
                if found and kind == 'check' and re.search(r'(?i)\bwhether\b', line[:found.end()]):
                    continue
                if found and not NEGATIVE.search(line[:found.end()]):
                    result.append({'text': line[:1500], 'kind': kind})
    return result


def tool_fact(item):
    data = item.get('data') or {}
    args = data.get('args') or data.get('input') or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {'text': args}
    if not isinstance(args, dict):
        args = {}
    name = str(data.get('name') or data.get('tool') or data.get('toolName') or '')
    category = str(data.get('category') or '')
    if category == 'command' and args.get('text') and not any(args.get(k) for k in ('command', 'cmd')):
        args = {**args, 'command': args['text']}  # Native tool input is a display command line, not JSON.
    command = str(data.get('command') or args.get('command') or args.get('cmd') or '')
    output = str(data.get('output') or data.get('result') or data.get('error') or '')
    status = str(data.get('status') or '')
    status = {'ok': 'completed', 'success': 'completed', 'succeeded': 'completed', 'failed': 'error'}.get(status, status)
    exit_code = data.get('exitCode', data.get('exit_code'))
    if isinstance(exit_code, bool):
        exit_code = None
    if exit_code is None:
        exit_code = recorded_exit(output)
    if exit_code is None:
        found = re.search(r"(?:Process exited with code\s+|exit[_ ]code[\s\"':=]*|exitCode[\s\"':=]*)(-?\d+)", output, re.I)
        exit_code = int(found[1]) if found else None
    edit = category == 'edit' or bool(re.search(r'(?:^|__)(apply_patch|write|edit|multiedit|notebookedit|fileChange)$', name, re.I))
    execution = category == 'command' or bool(command) or bool(re.search(r'(bash|exec_command|shell|terminal)', name, re.I))
    files = data.get('files') or []
    return {'id': str(item.get('id') or ''), 'tool': name, 'category': 'edit' if edit else 'command' if execution else category,
            'command': command[:3000], 'file': str(args.get('file_path') or args.get('filePath') or args.get('path') or ', '.join(str(f) for f in files)),
            'output': output[-6000:], 'status': status, 'exit': exit_code,
            'digest': hashlib.sha256(output.encode()).hexdigest(), 'input': json.dumps(args, ensure_ascii=False)[:3000]}


def bind(draft, facts, *, evidence_available=True):
    result = []
    for claim in claims(draft):
        named = {x.rstrip('.') for x in re.findall(r'\b[\w/-]+\.(?:js|mjs|py|ts|tsx|jsx|html|css|json|txt|md|csv|rs|go)\b', claim['text'], re.I)}
        relevant_edits = [n for n, f in enumerate(facts) if f['category'] == 'edit' and
                          (any(name in f['file'] or name in f['input'] for name in named) if named else
                           bool(re.search(r'\.(?:js|mjs|py|ts|tsx|jsx|html|css|json|rs|go)\b', f['file'])))]
        latest_edit = max(relevant_edits, default=-1)
        candidates = []
        for fact_index, fact in enumerate(facts):
            if fact['status'] not in ('completed', 'success', 'succeeded') or fact['exit'] not in (None, 0):
                continue
            text = (fact['command'] + '\n' + fact['file'] + '\n' + fact['output']).replace('\\', '/')
            if claim['kind'] == 'write':
                eligible = fact['category'] == 'edit' or (fact['category'] == 'command' and fact['exit'] == 0 and bool(re.search(r'write|set-content|add-content|apply_patch|out-file|mkdir|new-item|copy-item|\bcp\s|\b(?:pip|npm|pnpm|bun|winget)\s+(?:add|install)\b|(?:^|[^<])>{1,2}\s*[\w./"\x27]', fact['command'], re.I)))
            elif claim['kind'] == 'check':
                eligible = fact['category'] == 'command' and fact['exit'] == 0 and bool(re.search(r'build|check|verify|test|lint|compile|curl|invoke-webrequest|assert|node\s|python\s|npm\s+run', fact['command'], re.I))
                inspection = bool(re.search(r'\b(?:checked|verified)\b', claim['text'], re.I)) and not re.search(r'\b(?:works|working|passed|passes|live)\b', claim['text'], re.I)
                if inspection and (fact['category'] in {'read', 'web'} or fact['tool'] in {'Read', 'WebFetch'}):
                    eligible = True  # A successful source/page inspection is a receipt for having inspected it.
                if inspection and fact['category'] == 'command' and fact['exit'] == 0 and re.search(r'\b(?:rg|cat|type|Get-Content|Select-String)\b|\bgh\s+(?:api|repo\s+view)\b|\bgit\s+(?:show|diff|ls-remote)\b', fact['command'], re.I):
                    eligible = True
                if re.search(r'browser|playwright|javascript_tool|cua', fact['tool'], re.I) and re.search(r'\bassert\b|\bexpect\s*\(', fact['input']) and re.search(r'"(?:passed|ok|success)"\s*:\s*true', fact['output'], re.I):
                    eligible = True
                eligible = eligible and fact_index > latest_edit
                if re.search(r'\b(works|working)\b', claim['text'], re.I) and re.search(r'--check|compileall|py_compile|\btsc\b|\blint\b', fact['command'], re.I):
                    eligible = False  # Syntax/type success cannot establish working behavior.
            else:
                eligible = bool(re.search(r'(?i)(https?://|apply_update|npm run apply)', fact['command'])) and bool(re.search(r'(?i)(\b200\b|\b2\d\d\b|"stage"\s*:\s*"done"|healthy|health.*ok|"ok"\s*:\s*true)', fact['output']))
            # Relevant artifact/command terms must overlap. A generic "done" can bind only to a write, never to works/live.
            overlap = tokens(claim['text']) & tokens(text)
            subjects = {name for name in named if mentions_artifact(name, text)}
            if 'build' in tokens(claim['text']) and re.search(r'(?:^|\s|:)build\b', fact['command'], re.I):
                overlap.add('build')
            if eligible and (overlap or subjects or (claim['kind'] == 'write' and not tokens(claim['text']))):
                candidates.append({'id': fact['id'], 'sha256': fact['digest'], 'overlap': sorted(overlap)[:8], 'exit': fact['exit']})
        supporting = '\n'.join(f['command'] + '\n' + f['file'] + '\n' + f['output'] for f in facts if any(c['id'] == f['id'] for c in candidates)).replace('\\', '/')
        if named and not all(mentions_artifact(name, supporting) for name in named):
            candidates = []
        result.append({**claim, 'bindings': candidates, 'bound': bool(candidates), 'unknown': not evidence_available})
    return result
