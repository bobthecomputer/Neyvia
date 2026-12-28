"""Codex Cloud sessions shared by the desktop, native agents and Neyvia MCP."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import tool_discovery
from .durability import atomic_write_json, file_transaction
from . import git_look
from .state_recovery import read_saved
from .subprocess_utils import hidden_windows_subprocess_kwargs, own_python_path, stable_working_path

COMMAND = 'connected_cloud_session_command'
HELP = 'Open chatgpt.com/codex, then Settings → Environments. Open the environment for your repository and copy the id from its URL (after /environments/). Codex on this PC has to be signed in as well: Settings, Connections.'
STR = {'type': 'string'}
DEFINITIONS = [
    ('cloud.state', 'List durable cloud sessions and the saved environment id.', {}, []),
    ('cloud.configure', 'Save the Codex Cloud environment id once for this PC.', {'environmentId': STR}, ['environmentId']),
    ('cloud.preview', 'Read the source branch and warn about unpushed local work before sending.', {'cwd': STR, 'sessionId': STR}, []),
    ('cloud.start', 'Send a coding task to Codex Cloud, not a local agent. Cloud only sees pushed commits. Read cloud.preview first; acknowledge warnings explicitly.', {'prompt': STR, 'cwd': STR, 'sessionId': STR, 'allowUnpushed': {'type': 'boolean'}}, ['prompt']),
    ('cloud.refresh', 'Refresh a cloud task state and diff size from Codex CLI.', {'id': STR}, ['id']),
    ('cloud.apply', 'Apply a ready cloud diff locally. Requires the original branch and a clean worktree.', {'id': STR}, ['id']),
]


# `codex cloud status` begins with the task's state and its title; under them stands what it changed, such as
# "+12/-3 • 1 file" or "no diff". It ends with exit code 1 for every state except READY (Codex 0.98), so an answer that
# begins with the mark is an answer whatever the exit code says.
STATUS_MARK = re.compile(r'^\[(READY|PENDING|RUNNING|QUEUED|ERROR|APPLIED)\]', re.M)
COLOURS = re.compile(r'\x1b\[[0-9;]*m')
NO_CLOUD_COMMAND = ('The Codex on this computer has no command for cloud tasks any more ("codex cloud"; newer versions of Codex '
                    'left it out), so Neyvia cannot send, follow or fetch them. Use chatgpt.com/codex for this task.')
FAILED_THERE = 'Codex could not finish this task. Open the cloud task to see why, then send it again if you still need it.'


def tool_specs(cls):
    return [cls(name='neyvia.' + name, description=desc, category='cloud',
                input_schema={'type': 'object', 'properties': props, 'required': required, 'additionalProperties': False},
                mutability_class='read' if name in {'cloud.state', 'cloud.preview'} else 'external_action' if name == 'cloud.start' else 'workspace_write', parallel_safe=False)
            for name, desc, props, required in DEFINITIONS]


def _run(cwd, args, timeout=45, answered=None):
    """``answered``: a pattern that marks a full answer of the program, also when it ends with exit code 1."""
    executable = tool_discovery.which(args[0])
    if not executable:
        raise ValueError(f'{args[0]} is not installed. {HELP}')
    # Through npm's codex.cmd a task would end at its first line break, and & would start another command.
    launch = tool_discovery.launch_argv(executable)
    if not launch:
        raise ValueError(f'Neyvia does not know how {Path(executable).name} starts {args[0]}, so nothing was sent. Remove it from the computer, install it again, then try again.')
    try:
        line, env = [*launch, *args[1:]], None
        if args[0] == 'git':
            try:
                line, env = git_look.command(cwd, *args[1:], git=executable, timeout=timeout)
            except git_look.Refused as why:
                raise ValueError(str(why)) from None
        result = subprocess.run(line, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
                                **hidden_windows_subprocess_kwargs())
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Command timed out. Check Codex Cloud before retrying a submission or apply.') from exc
    output = COLOURS.sub('', result.stdout + '\n' + result.stderr).strip()
    if args[:2] == ['codex', 'cloud'] and result.returncode and re.search(r"unrecognized subcommand '?cloud", output):
        raise ValueError(NO_CLOUD_COMMAND)
    if answered is not None and result.returncode == 1 and answered.match(output):
        return output
    # Some Codex releases print authentication errors but exit zero.
    if result.returncode or re.search(r'^Error:', output, re.M):
        raise ValueError(output[-2000:] or 'Command failed')
    return output


def preview(cwd):
    cwd = str(stable_working_path(cwd))
    branch = _run(cwd, ['git', 'branch', '--show-current']).strip()
    if not branch:
        raise ValueError('Check out a branch before sending to the cloud.')
    warnings = []
    if _run(cwd, ['git', 'status', '--porcelain']):
        warnings.append('Uncommitted files will not reach the cloud.')
    try:
        ahead = int(_run(cwd, ['git', 'rev-list', '--count', '@{upstream}..HEAD']))
        if ahead:
            warnings.append(f'{ahead} local commit(s) are not pushed. Cloud starts from the remote branch.')
    except ValueError:
        warnings.append('This branch has no upstream. Push it before launching; cloud needs a remote branch.')
    return {'cwd': cwd, 'branch': branch, 'warnings': warnings,
            'commit': _run(cwd, ['git', 'rev-parse', 'HEAD'])}


def _path(root):
    return Path(root) / '.agent_control' / 'cloud-sessions.json'


def _read(root):
    empty = {'environmentId': '', 'tasks': []}
    return read_saved(_path(root), root, 'The list of your cloud tasks could not be read, so it starts empty. Save the id of your Codex Cloud '
                      'environment again. The tasks themselves are still at chatgpt.com/codex.', instead=empty,
                      whole=lambda data: 'environmentId' in data and isinstance(data.get('tasks'), list)) or empty


def _update(root, change):
    with file_transaction(_path(root)):
        data = _read(root)
        change(data)
        atomic_write_json(_path(root), data)
        return data


def _task(root, task_id):
    task = next((t for t in _read(root)['tasks'] if t['id'] == task_id), None)
    if task is None:
        raise ValueError('Cloud task not found. Use the local id returned by cloud.state or cloud.start.')
    return task


def _patch(root, task_id, values):
    def change(data):
        next(t for t in data['tasks'] if t['id'] == task_id).update(values)
    _update(root, change)


def call(root, action, args):
    action = action.removeprefix('neyvia.cloud.').removeprefix('cloud.')
    if action == 'state':
        return {'ok': True, **_read(root), 'instructions': HELP}
    if action == 'configure':
        env = str(args.get('environmentId', '')).strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', env):
            raise ValueError('Copy the environment id, not the full URL. ' + HELP)
        _update(root, lambda d: d.update(environmentId=env))
        return call(root, 'state', {})
    if action in {'preview', 'start'}:
        cwd = args.get('cwd')
        if args.get('sessionId'):
            from .connected_sessions.broker import broker_for
            cwd = broker_for(root).session_cwd(args['sessionId'])
            if not cwd:
                raise ValueError('This chat has no project folder, so there is nothing to send. Choose a folder for it first.')
        if not cwd:
            from .caller_paths import chat_folder
            cwd = chat_folder(root)  # the project of the chat whose agent asks
        info = preview(cwd or root)
        if action == 'preview':
            return {'ok': True, **info}
        from .chat_sharing import last_look
        held = last_look(root, 'openai')
        if held:
            raise ValueError(held)
        prompt = str(args.get('prompt', '')).strip()
        if not prompt or len(prompt) > 100000:
            raise ValueError('Write a task prompt (up to 100,000 characters).')
        if info['warnings'] and args.get('allowUnpushed') is not True:
            return {'ok': False, 'message': 'Local work is not pushed. Review the branch warnings and acknowledge using the pushed version.', 'needsAcknowledgement': True, **info}
        env = _read(root)['environmentId']
        if not env:
            raise ValueError('Set your cloud environment id first. ' + HELP)
        task = {'id': uuid.uuid4().hex, 'prompt': prompt, 'title': prompt[:100], 'environmentId': env,
                'sessionId': args.get('sessionId'), 'createdAt': time.time(), 'state': 'queued', **info}
        _update(root, lambda d: d['tasks'].append(task))
        try:
            subprocess.Popen([sys.executable, '-P', '-m', 'grant_agent.cloud_sessions', str(Path(root).resolve()), task['id']],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={**os.environ, 'PYTHONPATH': own_python_path()},
                             **hidden_windows_subprocess_kwargs())
        except OSError as exc:
            _patch(root, task['id'], {'state': 'error', 'error': str(exc)})
        return {'ok': True, 'task': _task(root, task['id'])}
    task = _task(root, args['id'])
    if action == 'refresh':
        if not task.get('taskId'):
            if time.time() - task['createdAt'] > 240 and task['state'] == 'queued':
                _patch(root, task['id'], {'state': 'error', 'error': 'Submission interrupted. Check Codex Cloud before retrying to avoid duplicate tasks.'})
        else:
            try:
                text = _run(task['cwd'], ['codex', 'cloud', 'status', task['taskId']], answered=STATUS_MARK)
                status = STATUS_MARK.search(text)
                if not status:
                    raise ValueError('Unrecognized Codex status: ' + text[:500])
                state = {'PENDING': 'running', 'RUNNING': 'running', 'QUEUED': 'queued', 'READY': 'ready', 'APPLIED': 'ready', 'ERROR': 'error'}[status[1]]
                diff = re.search(r'\+(\d+)/-(\d+)\s*[•·]\s*(\d+) files?\b', text)
                pr = re.search(r'https://github\.com/[^\s]+/pull/\d+', text)
                _patch(root, task['id'], {'state': state, 'error': FAILED_THERE if state == 'error' else '', 'diff': {'added': int(diff[1]), 'removed': int(diff[2]), 'files': int(diff[3])} if diff else {'added': 0, 'removed': 0, 'files': 0} if re.search(r'^no diff\b', text, re.I | re.M) else None,
                                          'prUrl': pr[0] if pr else task.get('prUrl'), 'refreshError': '', 'checkedAt': time.time()})
            except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                _patch(root, task['id'], {'refreshError': str(exc)})
        return {'ok': True, 'task': _task(root, task['id'])}
    if action == 'apply':
        if task.get('appliedAt'):
            raise ValueError('This cloud task was already applied locally.')
        if task['state'] != 'ready' or not task.get('taskId'):
            raise ValueError('Wait until this task is ready.')
        info = preview(task['cwd'])
        if info['branch'] != task['branch'] or _run(task['cwd'], ['git', 'status', '--porcelain']):
            raise ValueError('Switch to ' + task['branch'] + ' and commit or stash local changes before applying.')
        output = _run(task['cwd'], ['codex', 'cloud', 'apply', task['taskId']], timeout=180)
        _patch(root, task['id'], {'appliedAt': time.time(), 'applyOutput': output[-2000:]})
        return {'ok': True, 'task': _task(root, task['id'])}
    raise ValueError('Unknown cloud action: ' + action)


def _submit(root, task_id):
    task = _task(root, task_id)
    try:
        output = _run(task['cwd'], ['codex', 'cloud', 'exec', '--env', task['environmentId'], '--branch', task['branch'], '--', task['prompt']], timeout=180)
        match = re.search(r'https://(?:chatgpt\.com|chat\.openai\.com)/[^\s<>]+', output)
        if not match:
            raise ValueError('Submission returned no task link. Check Codex Cloud before retrying. ' + output[-1000:])
        url = match[0].rstrip(').,')
        cloud_id = url.rstrip('/').split('/')[-1]
        _patch(root, task_id, {'taskId': cloud_id, 'url': url, 'state': 'queued'})
    except Exception as exc:
        _patch(root, task_id, {'state': 'error', 'error': str(exc)})


if __name__ == '__main__':
    _submit(sys.argv[1], sys.argv[2])
