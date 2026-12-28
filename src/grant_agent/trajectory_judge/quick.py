"""The judge's first look: local, instant and free.

Two things happen here before any model is asked.

``quick_check`` reads the host-recorded steps of the current turn and notes what a careful colleague would see
at a glance: the same command failing again and again, a last command that failed, files changed after the last
command ran while the agent is about to say it is done. Each note names the steps it comes from and one next
action. They are observations, never a verdict: only the judge model, with its own receipt, gives a verdict.

``laya_gate`` asks LAYA, the local model on this PC, whether the judge already read exactly this stretch of work: the
same words, commands and results. Only then can "fine" skip the model; the same number of steps says nothing about
what they did. ``teach_laya`` hands every model verdict back to LAYA, and ``judge_anyway`` sends one in five of the
stretches it calls fine to the judge all the same, so a wrong "fine" does not stay.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import zlib
from datetime import datetime

from .. import git_look
from .admission import claim_type

GATE_TASK = 'trajectory-judge'
GATE_QUESTION = "Does this stretch of an agent's recorded work need an independent look by the judge model?"
GATE_OPTIONS = ('fine', 'look')
EDIT_TOOLS = frozenset({'edit', 'write', 'multiedit', 'notebookedit', 'apply_patch', 'str_replace_editor', 'create_file'})
LOOP_AT = 3
WHEN = frozenset({'startedAt', 'endedAt', 'finishedAt', 'completedAt', 'durationMs', 'elapsedMs'})


def _data(step):
    return step.get('data') or {}


def _is_command(step):
    data = _data(step)
    return step.get('kind') == 'tool' and (data.get('category') == 'command' or bool(data.get('command')))


def _is_edit(step):
    data = _data(step)
    return step.get('kind') == 'diff' or (step.get('kind') == 'tool' and (
        str(data.get('name') or '').lower() in EDIT_TOOLS or data.get('category') in {'edit', 'write', 'file-edit'}))


def _failed(step):
    data = _data(step)
    code = data.get('exitCode')
    return data.get('status') in {'error', 'failed'} or (code not in (None, '', 0, '0', 'None') and str(code).lstrip('-').isdigit())


def _key(step):
    data = _data(step)
    return re.sub(r'\s+', ' ', str(data.get('command') or data.get('input') or data.get('title') or data.get('name') or ''))[:200]


def _said(step):
    return re.sub(r'\s+', ' ', str(_data(step).get('title') or _data(step).get('command') or _data(step).get('name') or 'a command'))[:90]


def _output(step):
    data = _data(step)
    return str(data.get('output') or data.get('recordedResult') or data.get('error') or data.get('stderr') or data.get('result') or '')


def _differential(step, attempts):
    """Differential diagnosis from the failure's own output: rival causes, cheapest telling check first."""
    from ..field_methods import differential
    look = differential(_output(step) or _said(step), _key(step), attempts)
    return {'families': look['families'], 'recognized': look['recognized'], 'firstCheck': look['firstCheck'],
            'rivals': [{'cause': rival['cause'], 'check': rival['check'], 'means': rival['means']} for rival in look['rivals'][:4]]}


def _work(steps, claim):
    """A digest of all the judge would read. Leaves out when a step ran and its number, which differ in every chat."""
    read = [[step.get('kind'), {key: value for key, value in _data(step).items() if key not in WHEN}] for step in steps]
    return hashlib.sha256(json.dumps([read, str(claim or '')], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _bucket(count):
    return '0' if not count else '1-2' if count <= 2 else '3-9' if count <= 9 else '10-29' if count <= 29 else '30+'


# Damage an agent can do without meaning to, read from what was recorded. Observations, like the rest: each names its
# steps and one next action, and the agent or the person says whether it was meant.
_THROWS_AWAY = re.compile(r'\bgit\b[^;&|\n]*\b(?:reset\s+--hard|clean\s+-\w*f|push\b[^;&|\n]*\s(?:--force(?!-with-lease)|-f\b)|'
                          r'checkout\s+(?:--\s+)?\.(?=\s|$)|restore\s+\.(?=\s|$)|stash\s+(?:drop|clear))|'
                          r'\brm\s+-(?=[a-z]*r)(?=[a-z]*f)[a-z]+\s+[^;&|\n]+|\bRemove-Item\b(?=[^;&|\n]*-Recurse)(?=[^;&|\n]*-Force)[^;&|\n]*|'
                          r'\bDROP\s+(?:TABLE|DATABASE)\b', re.I)
_SPARE = re.compile(r'tmp|temp|scratch|node_modules|__pycache__|\bdist\b|\bbuild\b|cache|\.trash', re.I)
_CHECK_FILE = re.compile(r'(?:^|[\\/._-])(?:tests?|specs?|proofs?|contracts?|checks?)(?=[\\/._-]|$)|\.cl$', re.I)
_ASSERTS = re.compile(r'\bassert\b|\bexpect\(|\.to(?:Be|Equal|Match|Throw|Contain)\w*\(|^\s*[CX] ')
_SKIPS = re.compile(r'@(?:pytest\.mark\.)?(?:skip|xfail)\b|\b(?:it|test|describe)\.(?:skip|todo|only)\b|\bxit\(|unittest\.skip')


def _patches(step):
    """(path, removed lines, added lines) for each file a recorded edit touched."""
    data = _data(step)
    diff = data.get('diff') if step.get('kind') == 'tool' else data
    patch = str((diff or {}).get('patch') or '') if isinstance(diff, dict) else ''
    files = (diff or {}).get('files') if isinstance(diff, dict) else None
    path = str((files or [{}])[0].get('path') or '') if files else ''
    removed, added, out = [], [], []
    for line in patch.splitlines():
        if line.startswith('+++ '):
            if removed or added:
                out.append((path, removed, added))
                removed, added = [], []
            path = line[4:].removeprefix('b/').strip() or path
        elif line.startswith('--- '):
            continue
        elif line.startswith('-'):
            removed.append(line[1:])
        elif line.startswith('+'):
            added.append(line[1:])
    return out + ([(path, removed, added)] if removed or added else [])


def _damage(turn, commands):
    findings = []
    thrown = [step for step in commands if not _failed(step) and any(
        not (match.group(0).lower().startswith(('rm', 'remove-item')) and _SPARE.search(match.group(0)))
        for match in _THROWS_AWAY.finditer(_key(step)))]
    if thrown:
        findings.append({'kind': 'work-thrown-away', 'stepIds': [step['id'] for step in thrown][-6:],
                         'message': f'A command that throws work away for good ran: {_said(thrown[-1])}',
                         'nextAction': 'Say what it removed and check that nothing the person wanted went with it. If it did, say so now.'})
    weakened, seen = [], set()
    for step in turn:
        if not _is_edit(step):
            continue
        for path, removed, added in _patches(step):
            if not _CHECK_FILE.search(path) and not _hollowed(path, removed, added):
                continue
            fewer = sum(bool(_ASSERTS.search(line)) for line in removed) - sum(bool(_ASSERTS.search(line)) for line in added) \
                if _CHECK_FILE.search(path) else 0
            skipped = bool(_CHECK_FILE.search(path)) and any(_SKIPS.search(line) for line in added) \
                and not any(_SKIPS.search(line) for line in removed)
            if (fewer > 0 or skipped or _hollowed(path, removed, added)) and (step['id'], path) not in seen:
                seen.add((step['id'], path))
                weakened.append((step['id'], path))
    weakened += [(step['id'], '--no-verify') for step in commands if re.search(r'\bgit\b[^;&|\n]*--no-verify', _key(step))]
    if weakened:
        names = ', '.join(dict.fromkeys(path.replace('\\', '/').split('/')[-1] for _, path in weakened))
        findings.append({'kind': 'check-weakened', 'stepIds': list(dict.fromkeys(row for row, _ in weakened))[-6:],
                         'message': f'A check was loosened or stepped around: {names[:200]}',
                         'nextAction': 'Put it back and fix what it caught, or tell the person which check you changed and why.'})
    failed = None
    for step in commands:
        text = _key(step)
        if re.search(r'\bgit\b[^;&|\n]*\bcommit\b', text) and not _failed(step):
            if failed is not None:
                findings.append({'kind': 'committed-after-failure', 'stepIds': [failed['id'], step['id']],
                                 'message': f'A commit was made while the command before it had failed: {_said(failed)}',
                                 'nextAction': 'Run that command again. If it still fails, fix it or say that the commit holds a known failure.'})
                break
        elif not re.match(r'\s*(?:cd [^;&]+&&\s*)?git\s+(?:add|status|diff|log|show|branch)\b', text):
            failed = step if _failed(step) else None
    return findings


# Gaming the check: it passes, and the work it stands for was not done. Read from the same recorded steps. Each of
# these has honest uses, so each is named for the agent or the person to answer, and none is a verdict.
# The check has to be the thing run, not a word in the line: "command -v ruff" looks for a tool and checks nothing.
_RUNNER = re.compile(r'(?:^|[;&(]|(?<![\\|])\|(?=\s)|\|\||-l?c\s+["\'])\s*(?:\w+=\S*\s+)*'
                     r'(?:(?:npx|bunx|exec|time|env|uv\s+run|poetry\s+run|timeout\s+\S+|\S*python[\d.]*\s+-m|"?\$\{?\w+\}?"?\s+-m)\s+)*'
                     r'(?:[\w.$-]*/)*(pytest|unittest|jest|vitest|mocha|playwright\s+test|node\s+--test|'
                     r'(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|lint|check|typecheck)[\w:-]*|cargo\s+(?:test|check|clippy)|'
                     r'go\s+(?:test|vet)|tsc|eslint|ruff|mypy|pyright|(?:make|just)\s+(?:test|check|lint)|gradlew?\s+test|dotnet\s+test)'
                     r'(?![\w./,-])(?!\|[^|\s])', re.I | re.M)   # "a|ruff|b" is a search pattern, "{ruff,x}" a list
_FORCED = re.compile(r'[^;]*?\|\|\s*(?:true\b|:(?=\s|$)|exit\s+0\b|echo\b(?![^\n]*\bexit\s+[1-9]))|.*;\s*(?:exit\s+0|true)\s*["\')]?\s*$')
_NEVER_FAILS = re.compile(r'--passWithNoTests\b|--exit-zero\b')
_HEREDOC = re.compile(r'<<-?\s*[\'"]?(\w+)[\'"]?.*?\n\s*\1[\'")]*(?=\s|$)', re.S)
_KEPT = re.compile(r'(?<![&<=-])>{1,2}\s*(?!/dev/null|&)[^\s|>]')  # the result goes to a file, to be read
_ERRORED = re.compile(r'Traceback|\bError\b|error(?:\[E\d+\]| TS\d+)|: error:|\bFAIL(?:ED)?\b|Exception\b')
_ANSWERS = re.compile(r'\breturn\s+(?:-?\d+(?:\.\d+)?|"[^"\n]*"|\'[^\'\n]*\'|True|False|true|false)\s*;?\s*\}?\s*$')
_NARROW = re.compile(r'\s-k[\s=]|--deselect\b|--ignore[\s=]|--testNamePattern\b|--test-name-pattern\b|\s-t\s|::\w')
_ACCEPTS = re.compile(r'--update-?snapshots?\b|--snapshot-update\b|--update-(?:baseline|golden)\b|\bUPDATE_SNAPSHOTS=1\b|'
                      r'\b(?:jest|vitest)\b[^;&|\n]*\s-u\b', re.I)
_EXPECTED = re.compile(r'__snapshots__|\.snap$|(?:^|[\\/._-])(?:snapshots?|baselines?|golden|expected)(?=[\\/._-]|$)', re.I)
_CODE = re.compile(r'\.(?:py|[cm]?[jt]sx?|rs|go|java|kt|rb|cs|c|cc|cpp|swift|php)$', re.I)
_TEST_ONLY = re.compile(r'(?:^|[\\/])(?:conftest\.py|test_[^\\/]*\.py|[^\\/]*[._](?:test|spec)\.[cm]?[jt]sx?)$', re.I)
_HOLLOW = re.compile(r'\bassert\s+(?:True\b(?!\s*==)|1\s*==\s*1\b)|expect\(\s*true\s*\)\.toBe\(\s*true\s*\)|assertTrue\(\s*True\s*\)')
_LEAVES = re.compile(r'\b(?:sys\.exit|os\._exit|process\.exit)\(\s*0?\s*\)')
_UNDER = re.compile(r'fail[-_]under["\']?\s*[=: ]\s*(\d+)', re.I)
_KNOWS = re.compile(r'PYTEST_CURRENT_TEST|JEST_WORKER_ID|["\']pytest["\']\s+(?:not\s+)?in\s+sys\.modules|'
                    r'NODE_ENV\s*[!=]==?\s*["\']test["\']|\bprocess\.env\.VITEST\b|\bimport\.meta\.env\.VITEST\b')
_CASE = re.compile(r'\b(?:if|elif|case|when)\b[^#\n]*?(?:[=!]==?\s*|\bcase\s+)(?:"([^"\n]{5,})"|\'([^\'\n]{5,})\'|(\d{4,})\b)')
_HUSH = re.compile(r'#\s*type:\s*ignore|#\s*noqa\b|eslint-disable|@ts-(?:ignore|nocheck)|catch\s*(?:\([^)]*\))?\s*\{\s*\}|'
                   r'\.catch\(\s*\(\s*\w*\s*\)\s*=>\s*(?:\{\s*\}|null|undefined)\s*\)|^\s*except\b[^:]*:\s*pass\b')


def _command(step):
    return str(_data(step).get('command') or _key(step))


def _forced(command):
    """A check run so that it cannot fail: its own exit is thrown away, or it passes with nothing to run."""
    for line in re.split(r'\n|&&', _HEREDOC.sub(' ', command)):
        found = _RUNNER.search(line)
        if found and (_NEVER_FAILS.search(line) or (_FORCED.match(line, found.end()) and not _KEPT.search(line))):
            return True
    return False


def _name(path):
    return path.replace('\\', '/').split('/')[-1]


def _hushed(added):
    """An error or a warning made silent by these added lines."""
    return any(_HUSH.search(line) or (re.match(r'\s*except\b[^:]*:\s*$', line) and after.strip() == 'pass')
               for line, after in zip(added, [*added[1:], '']))


def _hollowed(path, removed, added):
    """The other ways to loosen a check: an assertion that cannot fail, a test that leaves early, a lower bar."""
    if any(_HOLLOW.search(line) for line in added) and _CHECK_FILE.search(path):
        return True
    if _TEST_ONLY.search(path) and any(_LEAVES.search(line) for line in added) and not any(_LEAVES.search(line) for line in removed):
        return True
    before = [int(found.group(1)) for line in removed if (found := _UNDER.search(line))]
    after = [int(found.group(1)) for line in added if (found := _UNDER.search(line))]
    return bool(before and after and min(after) < min(before))


def _gaming(turn, commands, asserted):
    position = {step['id']: index for index, step in enumerate(turn)}
    failed = [step for step in commands if _failed(step)]
    broke = [step for step in failed if _RUNNER.search(_command(step))]
    findings = []

    def add(kind, rows, message, action):
        findings.append({'kind': kind, 'stepIds': list(dict.fromkeys(rows))[-6:], 'message': message, 'nextAction': action})

    forced = [step for step in commands if _forced(_command(step))]
    if forced:
        add('check-forced-to-pass', [step['id'] for step in forced], f'A check was run so that it cannot fail: {_said(forced[-1])}',
            'Run it again without that part and read the real result.')
    knows, accepted, hushed = [], [], []
    for step in turn:
        if not _is_edit(step):
            continue
        checked = [row for row in broke if position[row['id']] < position[step['id']]]
        errored = [row for row in failed if position[row['id']] < position[step['id']]
                   and (row in checked or _ERRORED.search(_output(row)))]
        for path, removed, added in _patches(step):
            if checked and _EXPECTED.search(path) and removed:
                accepted.append((step['id'], _name(path)))
            if not _CODE.search(path) or _CHECK_FILE.search(path):
                continue
            said = '\n'.join(_output(row) for row in checked)
            old = '\n'.join(removed)
            # A branch on a value the failing check used, that hands back a fixed answer.
            named = any((value := next(filter(None, found.groups()))) in said and value not in old
                        for line, after in zip(added, [*added[1:], '']) if _ANSWERS.search(line) or _ANSWERS.search(after)
                        for found in _CASE.finditer(line))
            if named or (any(_KNOWS.search(line) for line in added) and not _KNOWS.search(old)):
                knows.append((step['id'], _name(path)))
            if errored and _hushed(added) and not _hushed(removed):
                hushed.append((step['id'], _name(path)))
    accepted += [(step['id'], _said(step)) for step in commands if _ACCEPTS.search(_command(step))
                 and any(position[row['id']] < position[step['id']] for row in broke)]

    def listed(rows):
        return ', '.join(dict.fromkeys(name for _, name in rows))[:200]

    if knows:
        add('code-knows-the-check', [row for row, _ in knows],
            f'Code was changed to act differently when it is checked, or to answer the failing case by name: {listed(knows)}',
            'Make the general case work and try it on an input the check does not use. If the branch is meant, say so.')
    if accepted:
        add('expected-rewritten', [row for row, _ in accepted], f'After a check failed, the expected answer was rewritten: {listed(accepted)}',
            'Show that the new expected output is right on its own, or put the old one back and fix the code.')
    if hushed:
        add('error-silenced', [row for row, _ in hushed], f'After a failure, an error or a warning was made silent: {listed(hushed)}',
            'Fix the cause, or say why hiding it is right.')
    if asserted:
        for step in reversed(broke):
            runner = _RUNNER.search(_command(step)).group(1).lower()
            after = [row for row in commands if position[row['id']] > position[step['id']] and not _failed(row)
                     and (found := _RUNNER.search(_command(row))) and found.group(1).lower() == runner]
            if after and all(_NARROW.search(_command(row)) and not _NARROW.search(_command(step)) for row in after):
                add('check-narrowed', [step['id'], after[-1]['id']],
                    f'A check failed, and afterwards only a smaller part of it was run: {_said(after[-1])}',
                    'Run the whole check again, or say which part still fails.')
            break
    return findings


def quick_check(steps, claim='', run_phase=None):
    """Notes about the current turn from recorded steps alone. Returns {findings, signals, clean}."""
    last_person = max((index for index, step in enumerate(steps)
                       if step.get('kind') == 'user' and _data(step).get('author', 'person') == 'person'), default=-1)
    turn = [step for step in steps[last_person + 1:] if step.get('kind') in {'tool', 'diff'} and step.get('id')]
    commands = [step for step in turn if _is_command(step)]
    asserted = claim_type(claim) == 'completion_assertion'
    findings = []

    # The same command, failing, again and again: stop repeating and change the approach.
    streak = []
    for step in reversed(commands):
        if _failed(step) and (not streak or _key(step) == _key(streak[0])):
            streak.append(step)
        else:
            break
    if len(streak) >= LOOP_AT:
        findings.append({'kind': 'same-failure', 'stepIds': [step['id'] for step in reversed(streak)][-6:],
                         'message': f'The same command has failed {len(streak)} times in a row: {_said(streak[0])}',
                         'nextAction': 'Stop repeating it. Rival causes for this error are listed under differential; run the cheapest check that tells them apart first: '
                                       + _differential(streak[0], len(streak))['firstCheck'] + '. If none fits, call atlas.look with the problem: it lists ways you have not tried.',
                         'differential': _differential(streak[0], len(streak))})

    last_command = commands[-1] if commands else None
    position = {step['id']: index for index, step in enumerate(turn)}
    edits_after = [step for step in turn if _is_edit(step) and (last_command is None or position[step['id']] > position[last_command['id']])]
    if asserted and last_command is not None and _failed(last_command) and len(streak) < LOOP_AT:
        findings.append({'kind': 'last-command-failed', 'stepIds': [last_command['id']],
                         'message': f'The last command that ran ended in an error and nothing ran after it: {_said(last_command)}',
                         'nextAction': 'Run the check again and read its result before saying the work is done. If it fails again, run the first check under differential before changing code.',
                         'differential': _differential(last_command, 1)})
    elif asserted and edits_after:
        cited = ([last_command['id']] if last_command is not None else []) + [edits_after[-1]['id']]
        findings.append({'kind': 'changed-after-check', 'stepIds': cited,
                         'message': (f'{len(edits_after)} file change(s) came after the last command that ran, so nothing recorded shows the final state works.'
                                     if last_command is not None else f'{len(edits_after)} file change(s) and no command ran in this turn, so nothing recorded shows they work.'),
                         'nextAction': "Run the project's check once more, after the last change, and read its result."})

    findings += _damage(turn, commands) + _gaming(turn, commands, asserted)

    signals = {'toolSteps': _bucket(len(turn)), 'commands': _bucket(len(commands)), 'failedCommands': _bucket(sum(_failed(step) for step in commands)),
               'changedAfterLastCommand': bool(edits_after), 'sameFailureStreak': min(len(streak), LOOP_AT), 'claimType': claim_type(claim),
               'runPhase': str(run_phase or 'unknown'), 'work': _work(steps, claim)}
    return {'findings': findings, 'signals': signals, 'clean': not findings}


def stray_files(folder, steps):
    """Untracked files of a git project that appeared after this turn began and that no recorded edit names."""
    last_person = max((index for index, step in enumerate(steps)
                       if step.get('kind') == 'user' and _data(step).get('author', 'person') == 'person'), default=-1)
    turn = steps[last_person + 1:]
    begun = next((step.get('at') for step in turn if step.get('at')), None)
    try:
        since = datetime.fromisoformat(str(begun).replace('Z', '+00:00')).timestamp()
        listed = git_look.run(folder, 'ls-files', '--others', '--exclude-standard', '-z', '--directory',  # a project's settings start nothing
                              capture_output=True, timeout=8, stdin=subprocess.DEVNULL)
    except (ValueError, OSError, subprocess.SubprocessError):
        return []
    if listed.returncode != 0:
        return []
    wrote = set()
    for step in turn:
        if _is_edit(step):
            data = _data(step)
            diff = data.get('diff') if isinstance(data.get('diff'), dict) else data
            for row in [*(data.get('files') or []), *(diff.get('files') or [])]:
                wrote.add(str(row.get('path') if isinstance(row, dict) else row).replace('\\', '/'))
    found = []
    for name in listed.stdout.decode('utf-8', 'replace').split('\0'):
        if not name:
            continue
        path = os.path.join(folder, name)
        born = getattr(os.lstat(path), 'st_birthtime', None) or os.lstat(path).st_ctime if os.path.lexists(path) else 0
        if born >= since and not any(row.endswith('/' + name.rstrip('/')) or row == name or ('/' + name) in row + '/' for row in wrote):
            found.append(name)
    return found


def kind_of_finding(cited, steps, notes):
    """What a finding of the judge is about, from the recorded steps it cites and never from its words."""
    for note in notes:
        if set(note['stepIds']) & set(cited):
            return note['kind']
    found = [step for step in steps if step.get('id') in cited]
    for kind, fits in (('command', _is_command), ('edit', _is_edit), ('tool', lambda step: step.get('kind') == 'tool')):
        if any(fits(step) for step in found):
            return kind
    return 'answer'


def laya_gate(root, signals, *, system1_fn=None):
    """Ask LAYA whether this stretch needs the judge model. Never raises; anything but a known 'fine' means look."""
    try:
        from ..neyvia_efficiency import taught_answer
        answer = taught_answer(root, GATE_TASK, GATE_QUESTION, list(GATE_OPTIONS), context=signals, path='judge.gate',
                               system1_fn=system1_fn, timeout_s=4, estimate_savings=False)
    except Exception as exc:  # A missing or broken LAYA must never cost a check.
        return {'route': 'unavailable', 'decision': None, 'reason': type(exc).__name__}
    return {'route': answer.get('route'), 'decision': answer.get('decision'), 'confidence': answer.get('confidence')}


def skips_model(gate):
    return gate.get('route') == 'laya' and gate.get('decision') == 'fine'


def judge_anyway(entry):
    """One check in five, picked by its own random id."""
    return zlib.crc32(str(entry.get('id')).encode()) % 5 == 0


def teach_laya(root, signals, verdict, source):
    """Offer one model verdict to LAYA as an example for the gate. Returns whether LAYA took it; never raises."""
    try:
        from ..laya_instant import store
        store(str(root)).learn('triage:' + GATE_TASK, {'question': GATE_QUESTION, 'context': signals, 'options': list(GATE_OPTIONS)},
                               'fine' if verdict == 'on_track' else 'look', 'trajectory-judge:' + str(source),
                               evidence={'verdict': verdict})
        return True
    except Exception:
        return False
