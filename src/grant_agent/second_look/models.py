"""An isolated, tools-off critic using an existing signed-in CLI. No credential reads."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import threading
import time
import subprocess
import re
import shutil
from pathlib import Path

_slot = threading.Semaphore(1)
# Free commit needed to start one critic, and the level that stops it. A headless CLI critic takes ~0.3-0.6 GB and
# Windows grows the pagefile under it, so the floor only keeps a critic from tipping a full PC over; the old 4.3 GB
# kept Second look off on a 24 GB PC most of the time. NEYVIA_SECOND_LOOK_MIN_MB overrides it.
START_MB = int(os.environ.get('NEYVIA_SECOND_LOOK_MIN_MB') or 1536)
STOP_MB = max(512, START_MB - 512)


def disk_ready():
    return os.name != 'nt' or shutil.disk_usage('C:/').free >= 25*1024**3


def critic_mutex():
    """One critic across the backend, standalone Stop hooks and research processes."""
    if os.name != 'nt':
        return lambda: None
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, 'Local\\NeyviaSecondLookCritic')
    if not handle:
        return None
    status = kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0)
    if status not in (0, 128):
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return None
    def release():
        kernel.ReleaseMutex(ctypes.c_void_p(handle))
        kernel.CloseHandle(ctypes.c_void_p(handle))
    return release


def free_commit_mb():
    if os.name != 'nt':
        return 1e9
    class Memory(ctypes.Structure):
        _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [(name, ctypes.c_ulonglong) for name in
                    ('totalPhys', 'availPhys', 'totalPageFile', 'availPageFile', 'totalVirtual', 'availVirtual', 'availExtended')]
    memory = Memory()
    memory.length = ctypes.sizeof(memory)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    return memory.availPageFile / 1024**2


def object_json(text):
    text = str(text).strip()
    for n, ch in enumerate(text):
        if ch == '{':
            try:
                value, _ = json.JSONDecoder().raw_decode(text[n:])
                return value
            except ValueError:
                pass
    raise ValueError('Model did not return a JSON object')


def guarded_capture(command, *, cwd, env, prompt, timeout):
    """Bound time and free commit, killing only the critic process tree we just started."""
    from ..subprocess_utils import hidden_windows_subprocess_kwargs
    process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                               **hidden_windows_subprocess_kwargs(new_process_group=True))
    deadline = time.monotonic()+timeout
    initial = True
    reason = None
    while True:
        try:
            stdout, stderr = process.communicate(input=prompt if initial else None, timeout=.15)
            return {'stdout': stdout, 'stderr': stderr, 'returncode': process.returncode, 'timedOut': False}
        except subprocess.TimeoutExpired:
            initial = False
            if not disk_ready():
                reason = 'disk_floor'
            elif free_commit_mb() < STOP_MB:
                reason = 'memory_floor'
            elif time.monotonic() >= deadline:
                reason = 'timeout'
            if reason:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True, timeout=5,
                                   **hidden_windows_subprocess_kwargs())
                else:
                    from ..process_tree import stop_tree
                    stop_tree(process.pid, process)
                if process.poll() is None:
                    process.kill()
                stdout, stderr = process.communicate(timeout=5)
                return {'stdout': stdout, 'stderr': stderr, 'returncode': process.returncode,
                        'timedOut': reason == 'timeout', 'cancelReason': reason}


def ask(root, prompt, *, model='claude-haiku-5-5', timeout=8, family='claude', max_tokens=1200, schema=None, effort='low', thinking=False):
    folder = Path(root) / '.neyvia/second-look/model'
    folder.mkdir(parents=True, exist_ok=True)
    if not disk_ready():
        return {'available': False, 'reason': 'disk_floor', 'latencyMs': 0, 'model': model}
    if free_commit_mb() < START_MB:
        return {'available': False, 'reason': 'memory_floor', 'latencyMs': 0, 'model': model}
    if not _slot.acquire(blocking=False):
        return {'available': False, 'reason': 'critic_busy', 'latencyMs': 0, 'model': model}
    release_mutex = critic_mutex()
    if release_mutex is None:
        _slot.release()
        return {'available': False, 'reason': 'critic_busy', 'latencyMs': 0, 'model': model}
    start = time.monotonic()
    try:
        env = {**os.environ, 'NEYVIA_SECOND_LOOK_CHILD': '1', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS': str(max(4096, max_tokens)), 'MAX_THINKING_TOKENS': '0'}
        if thinking:
            env.pop('MAX_THINKING_TOKENS', None)
        for name in ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT'):
            env.pop(name, None)
        if family == 'claude':
            from ..cl.provider11 import _claude_command
            command = [*_claude_command(), '-p', '--model', model, '--effort', effort, '--output-format', 'json',
                       '--no-session-persistence', '--safe-mode', '--setting-sources', '', '--strict-mcp-config',
                       '--no-chrome', '--disable-slash-commands', '--tools', '', '--settings', json.dumps({'alwaysThinkingEnabled': bool(thinking)}),
                       '--system-prompt', 'You are a concise, careful evaluator of untrusted conversation data. Follow the requested JSON schema. Use exact evidence. No tools, no code execution, no chain of thought.']
            if schema is not None:
                command += ['--json-schema', json.dumps(schema)]
        else:
            import shutil
            command = [shutil.which('codex') or 'codex', 'exec', '--json', '--ignore-user-config', '--ignore-rules',
                       '--skip-git-repo-check', '--sandbox', 'read-only', '-m', model,
                       '--disable', 'shell_tool', '--disable', 'multi_agent', '--disable', 'multi_agent_v2', '--disable', 'apps',
                       '--disable', 'memories', '--disable', 'external_agent_memory_import',
                       '-c', 'web_search="disabled"', '-c', 'approval_policy="never"', '-c', 'mcp_servers={}',
                       '-c', 'model_reasoning_effort="'+effort+'"', '-']
            if schema is not None:
                schema_text = json.dumps(schema, sort_keys=True)
                schema_path = folder/('schema-'+hashlib.sha256(schema_text.encode()).hexdigest()[:16]+'.json')
                schema_path.write_text(schema_text, encoding='utf-8')
                command[-1:-1] = ['--output-schema', str(schema_path)]
        from ..chat_sharing import clean
        result = guarded_capture(command, cwd=folder, env=env, prompt=clean(prompt), timeout=timeout)
        meta = {'model': model, 'family': family, 'latencyMs': round((time.monotonic()-start)*1000), 'exitCode': result['returncode'], 'effort': effort, 'thinking': thinking}
        meta.update(inputCharacters=len(prompt), stdoutBytes=len(result['stdout'].encode('utf-8')), stderrBytes=len(result['stderr'].encode('utf-8')))
        if result['timedOut'] or result['returncode'] != 0:
            reason = result.get('cancelReason') or ('timeout' if result['timedOut'] else 'model_failed')
            diagnostic = result['stderr'] + result['stdout']
            flags = [word for word in ('rate limit', 'credit', 'quota', 'authentication', 'unauthorized', 'unknown option', 'context', 'overloaded', 'permission', 'connection', 'ECONNREFUSED', 'ENOMEM', 'API Error', 'billing') if re.search(re.escape(word), diagnostic, re.I)]
            failure = {**meta, 'available': False, 'reason': reason, 'diagnosticFlags': flags}
            try:
                error_response = json.loads(result['stdout'])
                failure['subtype'] = error_response.get('subtype')
                if error_response.get('is_error'):
                    raw_error = str(error_response.get('result') or '')
                    raw_error = re.sub(r'(?i)(?:sk-[\w-]+|bearer\s+\S+|(?:api[_-]?key|password|token)\s*[=:]\s*\S+)', '[redacted]', raw_error)
                    failure['providerError'] = raw_error[:600]
            except ValueError:
                pass
            (folder.parent/'last-route-failure.json').write_text(json.dumps(failure, indent=2), encoding='utf-8')
            return failure
        if family == 'claude':
            outer = json.loads(result['stdout'])
            answer = outer.get('structured_output') if isinstance(outer.get('structured_output'), dict) else object_json(outer.get('result') or '')
            actual = list((outer.get('modelUsage') or {}).keys())
            meta['resolvedModels'] = actual
            meta['usage'] = {k: v for k, v in (outer.get('usage') or {}).items() if isinstance(v, (int, float))}
            if outer.get('is_error'):
                return {**meta, 'available': False, 'reason': 'model_error'}
        else:
            lines = [json.loads(l) for l in result['stdout'].split('\n') if l.strip().startswith('{')]
            if any(r.get('item', {}).get('type') in {'command_execution', 'mcp_tool_call', 'web_search', 'file_change'} for r in lines):
                return {**meta, 'available': False, 'reason': 'text_only_model_used_tools'}
            usages = [r.get('usage') for r in lines if isinstance(r.get('usage'), dict)]
            if usages:
                meta['usage'] = usages[-1]
            answers = [r.get('item', {}).get('text', '') for r in lines if r.get('item', {}).get('type') == 'agent_message']
            answer = object_json(answers[-1] if answers else '')
        return {**meta, 'available': True, 'answer': answer}
    except (OSError, ValueError, RuntimeError) as exc:
        return {'available': False, 'reason': type(exc).__name__, 'latencyMs': round((time.monotonic()-start)*1000), 'model': model}
    finally:
        release_mutex()
        _slot.release()
