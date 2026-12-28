"""Select authored proof outcomes through source sites and module dependencies.

Unknown changes and missing witnesses fail closed. Receipts distinguish the
contract gate from release admission while the independent LAYA step is absent.
"""
from __future__ import annotations

# evolve-helper: statement-walk
def _evolve_walk_statements(tree):
    """Statement nodes only: statements never occur inside expressions."""
    import ast as _ast
    pending = [tree]
    while pending:
        node = pending.pop()
        yield node
        for field in ('body', 'orelse', 'finalbody', 'handlers', 'cases'):
            children = getattr(node, field, None)
            if isinstance(children, list):
                pending.extend(child for child in reversed(children) if isinstance(child, _ast.AST))


import argparse
import ast
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid

REPO = Path(__file__).resolve().parents[2]
_SOURCE_PATHS = None
_PYTHON_SITES = None

# Known runner requirements are explicit, rather than quietly launching a
# different browser or claiming that an unavailable journey passed.
RUNNER_LIMITS = {}

# Old failures with an exact recorded signature. A matching failure is
# reported as known and does not stop the run; any other failure still does.
KNOWN_FAILURES_PATH = 'config/gate-known-failures.json'
KNOWN_FAILURES_SCHEMA = 'neyvia.gate-known-failures.v1'


from .contract_measurements import HARNESS_FILES  # noqa: E402 - shared with freshness
from .runs_root import p22, runs_root  # noqa: E402 - D:/NeyviaRuns, or C:/NeyviaRuns without D:


def is_release(folder):
    """True for the backend folder of a frozen release (releases/<stamp>/backend next to release.json)."""
    folder = Path(folder)
    return folder.name == "backend" and (folder.parent / "release.json").is_file()


def output_root(path, *, small=False):
    path = Path(path).resolve()
    allowed = [runs_root().resolve()]
    if small:
        allowed.append((REPO / '.agent_control/p22').resolve())
    if not any(path.is_relative_to(parent) for parent in allowed):
        raise ValueError(f'Builds and renders belong under the runs folder ({runs_root()}); only small startup state may use the owned p22 directory')
    return path


def assigned_ports(ports):
    ports = tuple(ports)
    blocks=(set(range(48871,48890)),set(range(49081,49090)))
    if len(ports) != 2 or len(set(ports)) != 2 or not any(set(ports)<=block for block in blocks):
        raise ValueError('Assign two different loopback ports within one owned gate block')
    return ports


def laya_admitted(result, allow_unavailable=False, *, advisory=False):
    return advisory is True or result.get('ok') is True or (allow_unavailable and result.get('status') == 'not available')


def wants(identities):
    """Shared case-group selection; full legacy runs remain explicit opt-in."""
    configured = os.environ.get('NEYVIA_GATE_CONTRACTS')
    if configured is None:
        return True
    identities = [identities] if isinstance(identities, str) else identities
    return bool(set(identities) & set(json.loads(configured)))


def git(*args):
    from .git_look import run
    return run(REPO, *args, stdout=subprocess.PIPE, text=True, encoding="utf-8", check=True).stdout.strip()


def git_paths(*args):
    """Preserve path spelling, including spaces, Unicode and embedded newlines."""
    return [name for name in git(*args, '-z').split('\0') if name]


def python_sites(files):
    result={}
    for name in files:
        if name.startswith('src/grant_agent/') and name.endswith('.py'):
            module=name[len('src/grant_agent/'):].removesuffix('.py').replace('/','.')
            for alias in (module,'grant_agent.'+module):result.setdefault(alias,set()).add(name)
        elif name.startswith('src/neyvia_cl/') and name.endswith('.py'):
            module='neyvia_cl.'+name[len('src/neyvia_cl/'):].removesuffix('.py').replace('/','.')
            result.setdefault(module,set()).add(name)
    # grant_agent.cl.<m> files are aliases of the vendored neyvia_cl.<m>: a
    # contract citing the old name stays bound to the code that now runs.
    for module,owners in list(result.items()):
        if module.startswith('neyvia_cl.') and module!='neyvia_cl.__init__':
            for alias in ('cl.'+module[10:],'grant_agent.cl.'+module[10:]):
                if alias in result:result[alias]|=owners
    return result


def sites(text, *, python_owners=None, source_paths=None):
    # The extension must end the name: without (?![\w]) "jsx?" matched the "js" of ".json", so no contract that
    # declared a .json file was ever selected by it (3 Dec: config/contract_path_policy.json read as ...policy.js).
    found = set(re.findall(r"(?:src|web|scripts|config|manuals|sdk|tests|apps|packages|tools|templates|plugins|rust|connectors|src-tauri|desktop-ui)/[\w/.-]+\.(?:py|[cm]?jsx?|tsx?|css|html|json|cl|rs|toml|cs|cpp|gd|lua|cfg|patch)(?![\w])", text))
    found.update(re.findall(r'\b(?:vite\.config\.mjs|package\.json|pyproject\.toml)\b',text))
    # Older authored contracts use bare Python owners (foo.Bar.method),
    # while newer ones use grant_agent.foo.Bar.method. Both name real sites.
    python_owners=_PYTHON_SITES if python_owners is None else python_owners
    source_paths=_SOURCE_PATHS if source_paths is None else source_paths
    if python_owners is not None:
        for reference in re.findall(r'\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+',text):
            parts=reference.split('.')
            for end in range(len(parts),0,-1):
                name='.'.join(parts[:end])
                if name in python_owners:
                    found.update(python_owners[name]);break
    for name in re.findall(r"\bgrant_agent\.([\w.]+)", text):
        parts = name.rstrip(".").split(".")
        for end in range(len(parts), 0, -1):
            candidate = "src/grant_agent/" + "/".join(parts[:end]) + ".py"
            if candidate in source_paths if source_paths is not None else (REPO / candidate).is_file():
                found.add(candidate)
                break
    return found


def proof_manifest_rows():
    """Area manifests in declaration order; a later file for one area wins."""
    for path in sorted((REPO / "config/proofs").glob("*.json")):
        if path.name == "test-inventory.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("area"):
            yield {**data, '_source': path.relative_to(REPO).as_posix()}


def inventory():
    from .cl.contract_sources import inventory as compile_inventory
    return compile_inventory(REPO)


def dependencies():
    """Import edges are the local module map, including optional plan-21 maps."""
    global _SOURCE_PATHS, _PYTHON_SITES
    files = [name for name in git_paths("ls-files", "--cached", "--others", "--exclude-standard", "src", "web/src", "scripts")
             if not name.startswith("scripts/evidence/") and "/vendor/" not in name]
    known = set(files)
    _SOURCE_PATHS = known
    _PYTHON_SITES=python_sites(files)
    cache_path = REPO / ".agent_control/p22/module-imports.json"
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = {}
    saved = {}
    edges = {}
    for name in files:
        path = REPO / name
        if not path.is_file() or path.suffix not in {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs"}:
            continue
        info = path.stat()
        stamp = [info.st_mtime_ns, info.st_size]
        if cached.get(name, {}).get("stamp") == stamp:
            saved[name] = cached[name]
            edges[name] = set(cached[name]["refs"])
            continue
        source = path.read_text(encoding="utf-8-sig")
        refs = set()
        if path.suffix == ".py":
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            for node in _evolve_walk_statements(tree):
                if isinstance(node, ast.Import):
                    refs.update(site for alias in node.names for site in sites(alias.name))
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if node.level and name.startswith(("src/grant_agent/", "src/neyvia_cl/")):
                        base = name.removesuffix(".py").split("/")[:-node.level]
                        module = ".".join(base[1:] + module.split(".")) if module else ".".join(base[1:])
                    refs.update(sites(module))
                    refs.update(site for alias in node.names for site in sites(module + "." + alias.name))
        else:
            for ref in re.findall(r"(?:from\s*|import\s*\(|import\s*)['\"]([^'\"]+)['\"]", source):
                if ref.startswith("."):
                    stem = (path.parent / ref).resolve()
                    for candidate in [stem, *[Path(str(stem) + suffix) for suffix in (".js", ".jsx", ".ts", ".tsx", ".css")]]:
                        if candidate.is_relative_to(REPO) and candidate.relative_to(REPO).as_posix() in known:
                            refs.add(candidate.relative_to(REPO).as_posix())
        edges[name] = refs
        saved[name] = {"stamp": stamp, "refs": sorted(refs)}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    from .durability import atomic_write_json
    atomic_write_json(cache_path, saved)
    # An explicit map may add non-import dependencies; never replaces real edges.
    map_path = REPO / "config/contract_module_map.json"
    if map_path.is_file():
        for owner, refs in json.loads(map_path.read_text(encoding="utf-8")).items():
            edges.setdefault(owner, set()).update(refs)
    return edges


def exact_renames(since):
    """Preserve current ownership for Git-confirmed unchanged code moves."""
    rows=git('diff','--name-status','--find-renames=100%','--diff-filter=R',since,'HEAD','--',
             'src','web/src','scripts','apps','tools','connectors','plugins','desktop-ui',
             ':(exclude)scripts/evidence').splitlines()
    return {old:new for status,old,new in (row.split('\t') for row in rows) if status=='R100'}


def select(changed, *, renames=None):
    from .contract_coverage import model, uncovered_by_module
    changed_set = set(changed)
    edges = dependencies()
    contracts, manifests = inventory()
    ownership=model(REPO,changed,contracts,sites,renames=renames)
    for owner,refs in ownership['dependencies'].items():edges.setdefault(owner,set()).update(refs)
    consumers = {}
    for owner, refs in edges.items():
        for ref in refs:
            consumers.setdefault(ref, set()).add(owner)
    origins = {}
    origins_by_module = {}
    direct_origins = {}
    for name,target in ownership['origins'].items():
        direct_origins.setdefault(target,set()).add(name)
        visited, pending = set(), [target]
        # Python impact is measured (sys.monitoring traces and function-level reach), not inferred from imports:
        # the web backend imports nearly every module, so walking importers selected ~93 of 106 areas for any one file.
        if name.endswith(('.py','.pyw')):
            pending = []
            visited.add(target)
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            pending.extend(consumers.get(current, ()))
        origins[name] = visited
        for module in visited:
            origins_by_module.setdefault(module, set()).add(name)
    affected = set().union(*origins.values()) if origins else set()
    selected, coverage = {}, {path: [] for path in ownership['origins']}
    module_files={}
    for file,module in ownership['owners'].items():
        for identity in ownership['outcomes'][module]:module_files.setdefault(identity,set()).add(file)
    for identity, row in contracts.items():
        # A manual edit selects only the contracts whose own declaration changed (see run: spec digests),
        # not every contract that manual declares.
        bound = set().union(*(sites(text) for text in row.get("checkedAt", []) + row.get("impact", [])))
        bound.update(module_files.get(identity,()))
        for area in row.get("areas", []):
            bound.add(manifests[area]['_source'])
            # Editing a runner impacts its witnesses. Its imports must not
            # make an unrelated source edit select every case in that runner.
            manifest=manifests[area]
            runner_sites=sites(manifest.get('runner','')) | sites(manifest.get('module',''))
            bound.update(runner_sites & changed_set)
        covered_origins = set().union(*(origins_by_module.get(module, set()) for module in bound))
        proof_input_changed = any(manifests[area]['_source'] in changed_set for area in row.get('areas', []))
        if covered_origins or proof_input_changed:
            selected[identity] = row
            # The reverse index preserves each independent changed origin,
            # without scanning an entire release diff for every contract.
            # Imports expand impact selection, but an unrelated consumer's
            # smoke check cannot satisfy the changed owner's outcome obligation.
            direct_coverage=set().union(*(direct_origins.get(file,set()) for file in bound))
            for name in direct_coverage:
                coverage[name].append(identity)
    metadata = [name for name,row in ownership['classes'].items() if row['kind']=='no behaviour']
    metadata_set = set(metadata)
    uncovered = [name for name, ids in coverage.items() if not ids and name not in metadata_set]
    jobs = {}
    unbound = []
    for identity, row in selected.items():
        if not row.get("areas"):
            unbound.append(identity)
        for area in row.get("areas", []):
            jobs.setdefault(area, []).append(identity)
    return {"contracts": selected, "jobs": jobs, "uncovered": uncovered,
            "unboundContracts": unbound, "coverage": coverage, "metadataOnly": metadata,
            "pathPolicyCounts":ownership['counts'],
            "renamedPaths":{name:row['ownerPath'] for name,row in ownership['classes'].items() if 'ownerPath' in row},
            "uncoveredByModule":uncovered_by_module(uncovered,ownership['classes'],ownership['owners']),
            "uncoveredByCategory":dict(Counter(ownership['classes'][name]['kind'] for name in uncovered)),
            "generatedPaths":{name:row['generator'] for name,row in ownership['classes'].items() if row['kind']=='generated'},
            "affectedModules": sorted(affected), "manifests": manifests}


def process(command, root, timeout, env=None):
    from .contract_resources import capture_resource_bounded
    started = time.perf_counter()
    try:
        process_env = dict(env or os.environ, NEYVIA_PROOF_AREA_TIMEOUT=str(timeout))
        # Only the read-only compiler check has this measured profile. Keep the
        # CPU/heavy permits, host RAM floors and watchdog. An unusually large
        # catalog can retry under the ordinary reservation within the deadline.
        compiler = [sys.executable, str(REPO / "scripts/cl_compile_manuals.py"), "--check"]
        small = command == compiler or command == [*compiler, "--manuals-only"]
        options = dict(cwd=REPO, env=process_env, input_text=None, logs_root=root,
                       acquire_slot="--worker" not in command)
        profile = dict(reservation_mb=512, limit_bytes=256 * 1024**2) if small else {}
        captured = capture_resource_bounded(command, timeout=timeout, **options, **profile)
        if small and captured.get("memoryExceeded"):
            remaining = timeout - (time.perf_counter() - started)
            if remaining > 0:
                captured = capture_resource_bounded(command, timeout=remaining, **options)
    except OSError as error:
        return {'ok':False,'error':str(error),'durationMs':round((time.perf_counter()-started)*1000),'logs':str(root)}
    root.mkdir(parents=True, exist_ok=True)
    # The resource collector returns bounded diagnostic tails, but structured
    # consumers need the complete disk-backed stream (a glance can exceed 64KiB).
    # Copy the owned logs without loading the whole stream into memory.
    import shutil
    for stream in ('stdout', 'stderr'):
        source = captured.get('logs', {}).get(stream)
        target = root / (stream + '.log')
        if source:
            shutil.copyfile(source, target)
        else:
            target.write_text(captured[stream], encoding='utf-8')
    return {"ok": captured["returncode"] == 0 and not captured["timedOut"] and not captured.get('memoryExceeded'),
            "exitCode": captured["returncode"], "timedOut": captured["timedOut"],
            "memoryExceeded": captured.get('memoryExceeded', False),
            "peakPrivateBytes": captured.get('peakPrivateBytes'),
            **({"resourceWait": "slot-timeout"} if captured.get("reason") == "slot-timeout" else {}),
            "durationMs": round((time.perf_counter() - started) * 1000), "logs": str(root)}


def evaluate_witnesses(report, identities):
    """Apply the gate's outcome and witness requirements to a fresh area receipt."""
    from .contract_measurements import outcome_passes
    if not outcome_passes(report):
        report.update(ok=False)
    witnessed = witnessed_contracts(report)
    missing = sorted(set(identities) - witnessed)
    if missing:
        report.update(ok=False, missingWitnesses=missing)
    return witnessed, missing


def passing_areas(results):
    return {row['step'] for row in results if row.get('ok') is True}


def bind_tokenizer_cache(root):
    """Bind installed public tokenizer bytes before isolating runtime homes."""
    import tempfile
    name=hashlib.sha1(b'https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken').hexdigest()
    source=Path(os.environ.get('TIKTOKEN_CACHE_DIR') or Path(tempfile.gettempdir())/'data-gym-cache')/name
    if not source.is_file():return None
    data=source.read_bytes()
    if hashlib.sha256(data).hexdigest() != '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d':
        raise ValueError('Installed tokenizer resource differs from its pinned public bytes')
    target=root/'resources/tiktoken'
    target.mkdir(parents=True,exist_ok=True)
    (target/name).write_bytes(data)
    return target


def baseline_bindings(document):
    """Independently bind the debt payload to its committed Git ancestry."""
    from .contract_ratchet import BASELINE_PATH, payload_sha256
    from .git_look import run
    committed=json.loads(git('show','HEAD:'+BASELINE_PATH))
    if committed != document:
        raise ValueError('The release baseline has uncommitted changes')
    def bind(row, policy_ref=None):
        candidate=row['sourceBinding']['commit']
        if run(REPO,'merge-base','--is-ancestor',candidate,'HEAD',capture_output=True).returncode:
            raise ValueError('Baseline candidate is not an ancestor of this checkout')
        policy_bytes=run(REPO,'show',policy_ref+':config/contract_path_policy.json',stdout=subprocess.PIPE,check=True).stdout if policy_ref else (REPO/'config/contract_path_policy.json').read_bytes()
        blob=run(REPO,'show',(policy_ref or 'HEAD')+':'+BASELINE_PATH,stdout=subprocess.PIPE,check=True).stdout
        return {'path':BASELINE_PATH,'sha256':payload_sha256(row),'commit':candidate,
                'policySha256':hashlib.sha256(policy_bytes.replace(b'\r\n',b'\n')).hexdigest(),
                'tracked':True,'committed':True,'measuredCommitAncestor':True,
                'containingCommit':policy_ref or git('rev-parse','HEAD'),
                'blobSha256':hashlib.sha256(blob).hexdigest()}
    previous=None
    previous_binding=None
    for revision in git('log','--format=%H','HEAD','--',BASELINE_PATH).splitlines():
        old=json.loads(git('show',revision+':'+BASELINE_PATH))
        if old != committed:
            previous=old
            previous_binding=bind(old,revision)
            break
    return bind(committed),previous,previous_binding


def witnessed_contracts(report):
    """Contract identities an outcome report itself records as passing."""
    witnessed = {identity for case in report.get('cases',[]) if case.get('ok') is True
                 for identity in case.get('contracts',[case.get('id')]) if identity}
    witnessed.update(row if isinstance(row,str) else row.get('id') for row in report.get('contracts',[])
                     if isinstance(row,str) or row.get('status') == 'passed')
    witnessed.update(row.get('id') for row in report.get('outcomes',[])
                     if isinstance(row,dict) and row.get('status') == 'PASS')
    return witnessed


def known_failures(path=None):
    """Committed baseline of old failures; every entry names why and since when."""
    path = Path(path) if path else REPO / KNOWN_FAILURES_PATH
    if not path.is_file():
        return []
    document = json.loads(path.read_text(encoding='utf-8'))
    if document.get('schema') != KNOWN_FAILURES_SCHEMA:
        raise ValueError('Unknown gate known-failure baseline schema: ' + str(path))
    entries = document.get('failures', [])
    for row in entries:
        missing = [key for key in ('id', 'step', 'pattern', 'reason', 'added') if not row.get(key)]
        if missing:
            raise ValueError('Known failure ' + str(row.get('id')) + ' lacks ' + ', '.join(missing))
        re.compile(row['pattern'])
    identities = [row['id'] for row in entries]
    if len(identities) != len(set(identities)):
        raise ValueError('Duplicate known failure identity')
    return entries


def _failure_text(value):
    """Receipts escape Windows paths differently; match one stable spelling."""
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return re.sub(r'\s+', ' ', re.sub(r'\\+', '/', text)).strip()[:800]


def failure_signatures(result):
    """Every independent failure a step recorded, as {case, contracts, message}."""
    found = []
    try:
        report = json.loads((Path(result['logs'])/'outcomes.json').read_text(encoding='utf-8'))
    except (KeyError, TypeError, OSError, ValueError):
        report = None
    passed_cases = set()
    if isinstance(report, dict):
        explained = set()
        def failed(row):
            return isinstance(row, dict) and (row.get('ok') is False
                or str(row.get('status', '')).casefold() in {'fail', 'failed', 'error'})
        for field in ('cases', 'checks', 'outcomes', 'contracts', 'failures'):
            for row in report.get(field) or []:
                if isinstance(row, str) and field == 'failures':
                    found.append({'case': None, 'contracts': [], 'message': _failure_text(row)})
                    continue
                if isinstance(row, dict) and row.get('ok') is True and row.get('id'):
                    passed_cases.add(row['id'])
                if not failed(row):
                    continue
                case = row.get('id') or row.get('contract') or row.get('name')
                contracts = row.get('contracts') or [row.get('contract') or case]
                explained.update(contracts)
                found.append({'case': case, 'contracts': sorted(item for item in contracts if item),
                              'message': _failure_text(row.get('error') or row.get('reason') or row.get('detail') or 'failed')})
        if report.get('error'):
            # An area-level exception explains every witness it prevented.
            found.append({'case': '<area>', 'contracts': [], 'message': _failure_text(report['error'])})
        else:
            skipped = {row.get('contract'): row.get('reason') for row in report.get('skipped') or [] if isinstance(row, dict)}
            for identity in report.get('missingWitnesses') or []:
                if identity not in explained:
                    found.append({'case': identity, 'contracts': [identity],
                                  'message': _failure_text('missing witness: ' + str(skipped.get(identity) or 'no passing observation'))})
    if not found:
        if result.get('status') == 'not run' or result.get('reason'):
            message = (result.get('status') or 'failed') + ': ' + str(result.get('reason'))
        elif result.get('timedOut'):
            message = 'timed out after ' + str(result.get('durationMs')) + ' ms'
        elif result.get('memoryExceeded'):
            message = 'memory limit exceeded (peak ' + str(round((result.get('peakPrivateBytes') or 0) / 2**20)) + ' MiB)'
        else:
            message = 'exit code ' + str(result.get('exitCode'))
            try:
                with open(Path(result['logs'])/'stderr.log', 'rb') as stream:
                    stream.seek(0, os.SEEK_END)
                    stream.seek(max(0, stream.tell() - 4096))
                    lines = [line for line in stream.read().decode('utf-8', 'replace').splitlines() if line.strip()]
                if lines:
                    message += ': ' + lines[-1]
            except (KeyError, TypeError, OSError):
                pass
        found.append({'case': '<process>', 'contracts': [], 'message': _failure_text(message)})
    # Some runners list one failure both as a case and as a bare message.
    cased = {row['message'] for row in found if row['case'] is not None}
    unique, seen = [], set()
    for row in found:
        key = (row['case'], row['message'])
        if key in seen or (row['case'] is None and row['message'] in cased):
            continue
        seen.add(key)
        unique.append(row)
    return unique, report, passed_cases


def classify_failure(result, entries):
    """Known only when every recorded failure matches a baseline entry for this step."""
    signatures, report, passed_cases = failure_signatures(result)
    step_entries = [row for row in entries if row['step'] == result['step']]
    matched, unmatched = set(), []
    for signature in signatures:
        hits = [row['id'] for row in step_entries if row.get('case') in (None, signature['case'])
                and re.search(row['pattern'], signature['message'])]
        if hits:
            matched.update(hits)
            signature['knownAs'] = hits
        else:
            unmatched.append(signature)
    known = bool(signatures) and not unmatched
    classified = {'failureClass': 'known' if known else 'new', 'failureSignatures': signatures,
                  'knownFailures': sorted(matched), 'passedCases': sorted(passed_cases)}
    if isinstance(report, dict):
        classified['passedContracts'] = sorted(item for item in witnessed_contracts(report) if item)
    if known:
        classified.setdefault('status', result.get('status') or 'known failure')
    return classified


def step_admitted(row):
    """Passed, or failed only with baselined signatures. Never coverage credit."""
    return row.get('ok') is True or row.get('failureClass') == 'known'


def failure_summary(results, entries, *, path=KNOWN_FAILURES_PATH, enabled=True):
    """New failures first, then known, then baseline entries that now pass."""
    new = [{'step': row['step'], 'signatures': [item for item in row.get('failureSignatures', []) if 'knownAs' not in item],
            'logs': row.get('logs')} for row in results if row.get('failureClass') == 'new']
    known = [{'step': row['step'], 'knownFailures': row.get('knownFailures', []), 'logs': row.get('logs')}
             for row in results if row.get('failureClass') == 'known']
    matched = {identity for row in results for identity in row.get('knownFailures', [])}
    fixed, unobserved = [], []
    for entry in entries:
        if entry['id'] in matched:
            continue
        rows = [row for row in results if row['step'] == entry['step'] and row.get('status') != 'not run']
        passed = any(row.get('ok') is True for row in rows) or any(
            entry.get('case') and entry['case'] in set(row.get('passedCases', [])) | set(row.get('passedContracts', []))
            for row in rows)
        if passed:
            fixed.append({'id': entry['id'], 'step': entry['step'], 'added': entry['added'],
                          'evidence': next((row.get('status') or 'passed' for row in rows if row.get('ok') is True), 'case passed')})
        else:
            unobserved.append(entry['id'])
    return {'newFailures': new, 'knownFailures': known, 'fixedKnownFailures': fixed,
            'unobservedKnownFailures': unobserved,
            'baseline': {'path': path, 'enabled': enabled, 'entries': len(entries)},
            'counts': {'new': len(new), 'known': len(known), 'fixedKnown': len(fixed), 'unobservedKnown': len(unobserved)}}


def execute_fail_fast(tasks, execute, classify=None):
    """Launch only after the preceding receipt passed or failed only as baselined;
    never queue future effects."""
    results, build_result = [], None
    for index, (name, command, folder) in enumerate(tasks):
        result = {'step': name, **execute(command, folder)}
        if not result.get('ok') and classify is not None:
            result.update(classify(result))
        results.append(result)
        if name == 'build':
            build_result = result
        if not step_admitted(result):
            results.extend({'step': later, 'ok': False, 'status': 'not run',
                            'reason': 'Stopped after first failure: ' + name, 'durationMs': 0}
                           for later, _, _ in tasks[index + 1:])
            break
    return results, build_result


def run(since, *, changed=None, root=None, workers=1, timeout=55, build=True, laya_command=None,
        ports=(49087, 49088), allow_unavailable_laya=False, committed_only=False,
        coverage_map=None, measure_all=False, measurement_indices=(), release=False,
        bootstrap_baseline=False, laya_advisory=False, known_failures_path=None, use_known_failures=True, laya_glance=False):
    from .contract_diff import changed_lines, trace_scope
    from .contract_coverage import classify, uncovered_by_module, uncovered_by_surface
    from .contract_measurements import read_cache, write_cache, fresh, impacted, admission, measured_record, import_index, reach_valid, known_failure_record
    started = time.perf_counter()
    phase_times = {}
    if not 1 <= workers <= 2: raise ValueError('At most two heavy runs may execute concurrently')
    deadline = started + timeout
    commit = git("rev-parse", "HEAD")
    base = git("rev-parse", "--verify", since + "^{commit}")
    ports = assigned_ports(ports)
    baseline_failures = known_failures(known_failures_path) if use_known_failures else []
    known_steps = {row['step'] for row in baseline_failures}
    focused = changed is not None
    if changed is None:
        changed = git_paths("diff", "--name-only", "--no-renames", base, "HEAD") if committed_only else (
            git_paths("diff", "--name-only", "--no-renames", base) + git_paths("ls-files", "--others", "--exclude-standard"))
    changed = sorted(set(changed))
    policy=json.loads((REPO/'config/contract_path_policy.json').read_text(encoding='utf-8'))
    classes={name:classify(name,policy) for name in changed}
    obligations=[name for name,row in classes.items() if row['kind'] in {'behaviour','unknown'}]
    details=changed_lines(REPO,base,committed_only=committed_only,paths=obligations)
    deleted=sorted(name for name in git('diff','--name-only','--diff-filter=D','--no-renames','-z',base,
                                      *(['HEAD'] if committed_only else [])).split('\0') if name in classes)
    active_changed=[name for name in changed if name not in deleted]
    excluded_working_changes = git('status', '--porcelain').splitlines() if committed_only else []
    root = output_root(root or p22() / 'gates' / uuid.uuid4().hex, small=not build)
    root.mkdir(parents=True, exist_ok=True)
    scope_path = root / 'trace-scope.json'
    scope_path.write_text(json.dumps({'schema':'neyvia.python-trace-scope.v1','source':'git:'+base,
                                    'files':trace_scope(REPO, base, details=details)},
                                   separators=(',', ':')), encoding='utf-8')
    plan = select(active_changed)
    phase_times['selectionMs'] = round((time.perf_counter() - started) * 1000)
    historical_contracts = sorted(plan['contracts'])
    baseline_document = None
    if release or bootstrap_baseline:
        if focused or not build or measure_all:
            raise ValueError('A release ratchet requires an unfocused built candidate')
        from .contract_ratchet import BASELINE_PATH
        if release:
            baseline_document = json.loads((REPO/BASELINE_PATH).read_text(encoding='utf-8'))
            if baseline_document['coverageSince'] != base:
                raise ValueError('Release coverage reference differs from the committed baseline')
            outcome_base = baseline_document['sourceBinding']['commit']
        else:
            if (REPO/BASELINE_PATH).exists():
                raise ValueError('A coverage baseline already exists; bootstrap cannot replace published debt')
            outcome_base = commit
        # Historic obligations remain in the debt receipt. The ratchet makes
        # newly edited outcomes mandatory without rerunning four days of legacy
        # declarations on every release. Old stale receipts receive no credit.
        outcome_changes = git_paths('diff','--name-only','--no-renames',outcome_base,
                                    *(['HEAD'] if committed_only else []))
        if not committed_only:
            outcome_changes += git_paths('ls-files','--others','--exclude-standard')
        current_plan = select([name for name in sorted(set(outcome_changes))
                               if (REPO/name).exists()])
        plan.update(contracts=current_plan['contracts'], jobs=current_plan['jobs'],
                    unboundContracts=current_plan['unboundContracts'],
                    outcomeImpactSince=outcome_base,
                    historicalImpactedContracts=historical_contracts)
    contracts,manifests=inventory()
    coverage_map=output_root(coverage_map or p22()/'execution-cache.json',small=True)
    cached=read_cache(coverage_map)['records']
    import_errors=[]
    for index in measurement_indices:
        try:cached.extend(import_index(REPO,index,contracts,manifests))
        except (OSError,ValueError,KeyError,TypeError) as error:
            import_errors.append({'index':str(index),'reason':str(error)})
    impact_changes=outcome_changes if release or bootstrap_baseline else active_changed
    # The gate's own machinery runs inside every measured area, so its files appear in every trace. Those edges say
    # nothing about the outcomes; the machinery is covered by its own declared contracts (measured-coverage, fast-contracts).
    measured_changes=impact_changes if release or bootstrap_baseline else [name for name in impact_changes if name not in HARNESS_FILES]
    for identity in impacted(cached,measured_changes,contracts) | (set(contracts) if measure_all else set()):
        row=contracts[identity]
        plan['contracts'][identity]=row
        if not row.get('areas'):plan['unboundContracts'].append(identity)
        for area in row.get('areas',[]):plan['jobs'].setdefault(area,[]).append(identity)
    # Edited manuals: their contracts whose declaration differs from every measured record (or that are new).
    from .contract_measurements import spec_digest
    edited_manuals={name for name in active_changed if name.startswith('manuals/') and name.endswith(('.cl','.manual.json'))}
    if edited_manuals:
        measured_specs={(identity,row.get('specs',{}).get(identity)) for row in cached for identity in row.get('contracts',[])}
        for identity,row in contracts.items():
            manual={row['source'],'manuals/'+Path(row['source']).stem+'.manual.json'}
            if manual & edited_manuals and (identity,spec_digest(row)) not in measured_specs:
                plan['contracts'][identity]=row
                for area in row.get('areas',[]):plan['jobs'].setdefault(area,[]).append(identity)
    plan['jobs']={area:sorted(set(ids)) for area,ids in plan['jobs'].items()}
    # Generator validation is itself a measured outcome and supplies the
    # actual execution edge for checked generated artifacts.
    if plan['generatedPaths'] and 'generator-outcomes' in manifests:
        identities=[row['id'] for row in manifests['generator-outcomes']['contracts']]
        plan['jobs']['generator-outcomes']=identities
        plan['contracts'].update({identity:contracts[identity] for identity in identities})
    snapshot={}
    # Browser and web journeys observe the built interface, which their Python trace cannot bind. Each such record keeps
    # the digest of the web sources it ran against and is reused only while they are identical.
    from .proof_verifier import RUNNERS as _RUNNERS
    from .contract_measurements import digest as _digest
    def web_area(area):
        return str(_RUNNERS.get(area,'')).endswith(('.mjs','.js')) or bool(manifests.get(area,{}).get('requiresBuild'))
    web_tree=hashlib.sha256('\n'.join(name+':'+_digest(REPO/name) for name in sorted(_SOURCE_PATHS or ())
                                     if name.startswith('web/') and (REPO/name).is_file()).encode()).hexdigest()
    def web_bound(row):
        return web_area(row.get('area','')) and row.get('webTree')!=web_tree
    valid=[row for row in cached if not web_bound(row) and fresh(row,REPO,contracts,snapshot=snapshot)]
    reusable={identity for row in valid for identity in row['contracts']}
    # Function-level reuse: an outcome whose run executed none of the edited functions (and saw no edited top level,
    # spec or bound input) still holds. Python impact by imports alone selected nearly every area for any one file.
    # Non-Python changes keep their declared static selection.
    reach_records=[] if release or bootstrap_baseline or measure_all else [
        row for row in cached if row not in valid and not web_bound(row) and reach_valid(row,REPO,contracts,snapshot=snapshot)]
    static_inputs=[name for name in active_changed if not name.endswith(('.py','.pyw'))]
    statically_selected=set(select(static_inputs)['contracts']) if static_inputs and reach_records else set()
    reach_reused={identity for row in reach_records for identity in row['contracts']}-statically_selected
    reusable|=reach_reused
    phase_times['reachMs']=round((time.perf_counter()-started)*1000)-sum(phase_times.values())
    if release or bootstrap_baseline:
        required = {'p22.pdf-render','p22.panels','p22.chips','p22.visible-copy',
                    'p22.coverage-ratchet.monotonic','p22.static-web-reach',
                    'p22.build-cache.source-and-artifacts','p22.production-build',
                    'p22.path-policy-outcomes','p22.laya-advisory'}
        if 'scripts/package_onboarding_packs.py' in plan['generatedPaths'].values():
            required.add('p22.pack-generator.local-components')
        # All registered declarations need a runner even if their old coverage
        # obligation is debt. Newly impacted stale witnesses must be remeasured.
        from .proof_verifier import ADAPTERS, RUNNERS
        plan['unboundContracts'] = sorted(identity for identity,row in contracts.items()
            if not row.get('areas') or any(area not in ADAPTERS and area not in RUNNERS
                                          and area not in {'fast-ui','build'} for area in row.get('areas',[])))
        plan['staleUncreditedContracts']=sorted({identity for row in cached
            for identity in row.get('contracts',[]) if identity in contracts and identity not in reusable})
        for identity in sorted(required):
            row=contracts[identity]
            plan['contracts'][identity]=row
            for area in row.get('areas',[]):
                plan['jobs'].setdefault(area,[]).append(identity)
        plan['jobs']={area:sorted(set(ids)) for area,ids in plan['jobs'].items()}
        # The release always obtains a fresh mounted observation of today's bugs.
        reusable.difference_update(plan['jobs'].get('fast-ui',[]))
    # Keep only freshness verdicts. Parsed receipts otherwise survive across
    # every worker and are duplicated by final admission's fresh snapshot.
    snapshot.clear()
    # Static release archives have no executable claim. Uncovered paths already
    # fail admission. Bind the covered source and actual witness inputs rather
    # than reading tens of thousands of archived screenshots before checking it.
    bound_paths = (set(active_changed) - set(plan['metadataOnly'])) | {row['source'] for row in plan['contracts'].values()}
    bound_paths.difference_update(name for name,row in classes.items() if row['kind']=='configuration')
    bound_paths.difference_update(plan['generatedPaths'])
    bound_paths.update(plan['generatedPaths'].values())
    bound_paths.update(plan['renamedPaths'].values())
    bound_paths.update(['config/contract_path_policy.json','config/neyvia.modules.json','config/contract_module_outcomes.json'])
    bound_paths.update(path for row in plan['contracts'].values() for site in row.get('checkedAt',[]) for path in sites(site))
    if build:
        bound_paths.update(name for name in _SOURCE_PATHS if name.startswith('web/'))
        bound_paths.update(['vite.config.mjs','package.json','package-lock.json'])
    def bindings():
        from .contract_measurements import _path_hashes
        from .proof_credential_guard import check_access
        for name in bound_paths:
            if (REPO/name).is_file():check_access(REPO/name)
        return {name:_path_hashes(REPO/name)[1] if (REPO/name).is_file() else None for name in sorted(bound_paths)}
    before = bindings()
    cached_build=None
    build_directory=root/'build'
    build_inputs=None
    build_cache_path=p22()/'build-cache.json'
    if build:
        from .contract_build_cache import load, source_paths
        cached_build=load(REPO,build_cache_path)
        if cached_build:
            build_directory=cached_build['build']
        else:
            build_inputs=source_paths(REPO)
    known_cache_path=p22()/'known-failure-cache.json'
    try:known_cached=json.loads(known_cache_path.read_text(encoding='utf-8')).get('records',[])
    except (OSError,ValueError):known_cached=[]
    baseline_ids={row['id'] for row in baseline_failures}
    def replay(area, identities):
        for row in known_cached:
            if (row.get('area')==area and set(identities)<=set(row.get('contracts',[]))
                    and set(row.get('knownFailures',[]))<=baseline_ids and not web_bound(row)
                    and reach_valid(row,REPO,contracts,require_pass=False)):
                return row
        return None
    tasks = []
    blocked_steps = []
    # Job specs are written when their step launches. Each small write on the
    # evidence drive costs ~0.1 s; a fail-fast stop must not pay for 100 areas.
    specs = {}
    for area, identities in sorted(plan["jobs"].items()):
        if area in {'fast-ui','build'}:
            continue  # The actual mounted journey depends on this build.
        limits=RUNNER_LIMITS.get(area,{})
        unavailable={identity:limits.get(identity,limits.get('*')) for identity in identities
                     if identity in limits or '*' in limits}
        if unavailable:
            blocked_steps.append({'step':area,'ok':False,'status':'not available',
                                  'requestedContracts':sorted(unavailable),'unavailableContracts':unavailable})
            identities=sorted(set(identities)-set(unavailable))
            if not identities:continue
        if set(identities)<=reusable:
            blocked_steps.append({'step':area,'ok':True,'status':'cached passing execution',
                                  'requestedContracts':identities})
            continue
        replayed=None if release or bootstrap_baseline or not use_known_failures else replay(area,identities)
        if replayed:
            blocked_steps.append({'step':area,'ok':False,'status':'cached known failure','failureClass':'known',
                                  'knownFailures':replayed['knownFailures'],'requestedContracts':identities,
                                  'receipt':replayed['receipt']['path']})
            continue
        job_root = root / area
        spec = job_root / "job.json"
        state_root=p22()/'state/gate'/root.name/area
        specs[str(spec)] = {"area": area, "contracts": identities,'measure':True,
                            'stateRoot':str(state_root), 'traceScope':str(scope_path)}
        tasks.append((area, [sys.executable, str(REPO / "scripts/gate.py"), "--worker", str(spec)], job_root))
    # A frozen release has no web sources or git history of its own, so it checks its manuals and leaves the module map
    # (a property of the whole source tree) to the tree it was built from.
    compile_check = [sys.executable, str(REPO / "scripts/cl_compile_manuals.py"), "--check", *(["--manuals-only"] if is_release(REPO) else [])]
    tasks.append(("cl-compile", compile_check, root / "compile"))
    if build and cached_build is None:
        config = root / "vite.config.mjs"
        config.write_text("import config from " + json.dumps((REPO / "vite.config.mjs").as_posix()) + ";\nexport default env => ({...config(env),build:{...config(env).build,sourcemap:true},cacheDir:" + json.dumps(str(root / "vite-cache")) + "});\n", encoding="utf-8")
        tasks.append(("build", ["node", str(REPO / "node_modules/vite/bin/vite.js"), "build", "--config", str(config), "--configLoader", "runner", "--outDir", str(root / "build")], root / "build-log"))
    port_block='49081-49089' if ports[0]>=49081 else '48871-48889'
    from .worker_wall import strip_live
    env = dict(strip_live(site="contract-gate", credentials=True), PYTHONIOENCODING="utf-8", NEYVIA_TOOL_AUTO_UPDATE="0", FLUXIO_WATCHDOG_AUTOSTART="0", NEYVIA_COORDINATOR_AUTOSTART="0",
               NEYVIA_BROWSER_PROOF_PORTS=port_block, NEYVIA_GATE_ASSIGNED_PORTS=port_block,
               NEYVIA_GATE_WORKER_PORTS=json.dumps(ports),
               NEYVIA_P22_TRACE_SCOPE=str(scope_path), NEYVIA_P22_TRACE_SINCE=base,
               TEMP=str(root/'temp'), TMP=str(root/'temp'), PYTHONDONTWRITEBYTECODE='1')
    tokenizer_cache=bind_tokenizer_cache(root)
    if tokenizer_cache is not None:env['TIKTOKEN_CACHE_DIR']=str(tokenizer_cache)
    if build:
        env['NEYVIA_PROOF_BUILD_ROOT']=str(build_directory)
    (root/'temp').mkdir(exist_ok=True)
    # One index keeps every area rerunnable by hand after a fail-fast stop:
    # `gate.py --worker <root>/<area>/job.json` materialises its spec from it.
    (root/'jobs.json').write_text(json.dumps({Path(name).parent.name:job for name,job in specs.items()}), encoding='utf-8')
    # A measured parent can need the second heavy slot for a real Python child.
    # Queue worker launches before either parent reserves a slot; two parents
    # must not occupy both permits and then wait for each other's children.
    worker_admission = threading.Lock()
    def bounded(command, folder):
        if '--worker' in command:
            spec=Path(command[command.index('--worker')+1])
            job=specs.get(str(spec))
            if job is None:
                job=json.loads(spec.read_text(encoding='utf-8'))
            else:
                spec.parent.mkdir(parents=True, exist_ok=True)
                spec.write_text(json.dumps(job), encoding='utf-8')
            if manifests.get(job['area'],{}).get('requiresBuild') and build:
                if build_result is not None and not build_result['ok']:
                    return {'ok':False,'status':'not available','reason':'Required production build failed'}
        if '--worker' in command:
            queued=time.perf_counter()
            with worker_admission:
                remaining=deadline-time.perf_counter()
                if remaining<=0:return {'ok':False,'status':'not run','reason':'Gate wall deadline exhausted'}
                wait_ms=round((time.perf_counter()-queued)*1000)
                return {**process(command,folder,remaining,env),'workerQueueMs':wait_ms}
        remaining=deadline-time.perf_counter()
        if remaining<=0:return {'ok':False,'status':'not run','reason':'Gate wall deadline exhausted'}
        return process(command,folder,remaining,env)
    def mounted(build_result):
        if set(plan['jobs']['fast-ui'])<=reusable:
            return {'step':'fast-ui','ok':True,'status':'cached passing execution',
                    'requestedContracts':plan['jobs']['fast-ui']}
        if cached_build or (build_result is not None and build_result['ok']):
            names = {'p22.pdf-render':'pdf', 'p22.panels':'panels', 'p22.chips':'chips', 'p22.visible-copy':'copy', 'image.library.missing-file':'image-missing'}
            folder = root/'render'
            command = [sys.executable, str(REPO/'scripts/p22_render.py'), '--build', str(build_directory), '--root', str(folder),
                       '--ports', *map(str, ports), '--only', *sorted({names[identity] for identity in plan['jobs']['fast-ui']})]
            result = {'step':'fast-ui', **bounded(command, root/'render-log')}
            try:
                rendered=json.loads((folder/'receipt.json').read_text(encoding='utf-8'))
                witnessed={row['contract'] for row in rendered['checks'] if row.get('ok') is True}
                missing=sorted(set(plan['jobs']['fast-ui'])-witnessed)
                from .contract_measurements import outcome_passes
                result.update(ok=result['ok'] and outcome_passes(rendered) and not missing,
                                   missingWitnesses=missing,receipt=str(folder/'receipt.json'))
            except (OSError,ValueError,KeyError,TypeError):
                result.update(ok=False,reason='Fresh render receipt missing or invalid')
        else:
            result = {'step':'fast-ui','ok':False,'status':'not available','reason':'Fresh mounted outcomes require a successful build'}
        return result
    # Keep admission deterministic and stop before launching further effects.
    # Areas with baselined failures run last, so a new failure surfaces first.
    tasks.sort(key=lambda item: (item[0] not in {'build', 'cl-compile'}, item[0] in known_steps))
    phase_times['preparationMs'] = round((time.perf_counter() - started) * 1000) - phase_times['selectionMs']
    execution_started = time.perf_counter()
    build_result = None
    results, build_result = execute_fail_fast(tasks, bounded,
                                              classify=lambda result: classify_failure(result, baseline_failures))
    phase_times['executionMs'] = round((time.perf_counter() - execution_started) * 1000)
    # A rendered journey needs both slots for its engine and backend. Starting
    # it beside a trace with its own child can deadlock all four participants.
    if 'fast-ui' in plan['jobs']:
        if all(step_admitted(row) for row in results):
            rendered_step = mounted(build_result)
            if not rendered_step.get('ok'):
                rendered_step.update(classify_failure(rendered_step, baseline_failures))
            results.append(rendered_step)
        else:
            results.append({'step':'fast-ui','ok':False,'status':'not run','reason':'Stopped after first failure'})
    results.extend(blocked_steps)
    if cached_build:
        results.append({'step':'build','ok':True,'exitCode':0,'status':'cached source-bound Vite build',
                        'durationMs':0,'receipt':cached_build['receipt'],'build':str(build_directory)})
    new_records=[]
    new_known=[]
    for result in results:
        if result.get('failureClass')!='known' or result.get('status')=='cached known failure':continue
        try:
            execution_path=root/result['step']/'execution.json'
            trace=json.loads(execution_path.read_text(encoding='utf-8'))
            record=known_failure_record(REPO,result['step'],plan['jobs'].get(result['step'],[]),trace,contracts,
                                        receipt=execution_path,manifest=manifests.get(result['step']),
                                        known=result.get('knownFailures',[]))
            if web_area(result['step']):record['webTree']=web_tree
            new_known.append(record)
        except (OSError,ValueError,KeyError,TypeError) as error:
            result['replayError']=str(error)
    for result in results:
        area=result['step']
        if area in {'build','cl-compile'} or result.get('status')=='cached passing execution':continue
        if result.get('ok') is not True:continue
        if area=='fast-ui':
            rendered=json.loads((root/'render/receipt.json').read_text(encoding='utf-8'))
            execution=rendered.get('executionCoverage',{})
            passing={row['contract'] for row in rendered['checks'] if row.get('ok') is True}
            group=execution.get('browser',{}).get('measurementGroup',{}).get('id')
            for kind,trace in [('backend',execution.get('backend',{})),
                               ('browser',execution.get('browser',{}).get('sourceMapped',{}))]:
                if trace.get('ok') is not True:continue
                ids=trace.get('contracts',[])
                if not ids or not set(ids)<=passing or not set(plan['jobs'][area])<=set(ids):continue
                if not group or trace.get('measurementGroupId')!=group:continue
                try:
                    execution_path=root/'render'/(kind+'-execution.json')
                    execution_path.write_text(json.dumps(trace,indent=2)+'\n',encoding='utf-8')
                    record=measured_record(REPO,area,ids,trace,contracts,receipt=execution_path,
                                           manifest=manifests.get(area))
                    from .contract_measurements import digest
                    # Render outcomes depend on the complete built candidate,
                    # even when native CDP cannot expose its script execution.
                    record['sourceBindings'].update({name:digest(REPO/name) for name in _SOURCE_PATHS
                                                    if name.startswith('web/') and (REPO/name).is_file()})
                    new_records.append(record)
                except (OSError,ValueError,KeyError,TypeError) as error:
                    result.setdefault('measurementErrors',[]).append(str(error))
            continue
        try:
            execution_path=root/area/'execution.json'
            trace=json.loads(execution_path.read_text(encoding='utf-8'))
            record=measured_record(REPO,area,trace['contracts'],trace,contracts,
                                   receipt=execution_path,manifest=manifests.get(area))
            if web_area(area):record['webTree']=web_tree
            new_records.append(record)
        except (OSError,ValueError,KeyError,TypeError) as error:
            result.update(ok=False,coverageError=str(error))
    records=valid+new_records
    # A stale trace is still this area's impact edge (see impacted). Keep it until
    # the area is remeasured; dropping it made the next run select by imports alone.
    remeasured={identity for row in new_records for identity in row['contracts']}
    edges=[row for row in cached if row not in valid and isinstance(row,dict) and row.get('contracts')
           and set(row['contracts'])<=set(contracts) and not set(row['contracts'])&remeasured]
    measured=admission(REPO,details,records,contracts,
                       reached=[row for row in reach_records if set(row['contracts'])<=reach_reused and not set(row['contracts'])&remeasured])
    # Generated views inherit only actual execution of their declared generator.
    generator_details={name:{'status':'changed','lines':[],'lineData':False}
                       for name in plan['generatedPaths'].values()}
    generators=admission(REPO,generator_details,records,contracts)
    passing = {identity for row in results if row.get('ok') is True
               for identity in plan['jobs'].get(row['step'],[])}
    generator_contracts = {'scripts/generate_module_map.py':'p22.module-registry',
                          'scripts/cl_compile_manuals.py':'p22.manual-compiler',
                          'scripts/build_fixcl_manual_cache.py':'p22.manual-cache',
                          'vite.config.mjs':'p22.production-build',
                          'scripts/package_onboarding_packs.py':'p22.pack-generator.local-components'}
    generated_coverage={name:[generator_contracts[generator]]
        for name,generator in plan['generatedPaths'].items()
        if generator_contracts.get(generator) in passing}
    generated_coverage.update({name:generators['coverage'][generator]
        for name,generator in plan['generatedPaths'].items() if generator in generators['coverage']})
    generated_uncovered=sorted(set(plan['generatedPaths'])-set(generated_coverage))
    static_coverage={}
    if (release or bootstrap_baseline) and 'fast-ui' in passing_areas(results):
        from .contract_web_reach import analyze
        entries={'p22.pdf-render':['web/src/neyvia/next/NxPdfApp.jsx'],
                 'p22.panels':['web/src/neyvia/next/NxPlacement.jsx'],
                 'p22.chips':['web/src/neyvia/next/NxComposer.jsx','web/src/neyvia/next/nxShell.css'],
                 'p22.visible-copy':['web/src/neyvia/next/NxComposer.jsx','web/src/neyvia/next/NxSidebar.jsx'],
                 'image.library.missing-file':['web/src/neyvia/ImagePlayground.jsx']}
        journeys={identity:{'status':'PASS','entries':entries[identity],
                           'sourceBindings':{name:before[name] for name in entries[identity]}}
                  for identity in plan['jobs'].get('fast-ui',[]) if identity in passing and identity in entries}
        try:
            reached=analyze(REPO,journeys,aliases={'~':'web/src'})
        except (OSError,ValueError) as error:
            reached={'ok':False,'files':{},'error':str(error)}
            results.append({'step':'static-web-reach','ok':False,'status':'production graph refused',
                            'reason':str(error)})
        (root/'static-web-reach.json').write_text(json.dumps(reached,indent=2)+'\n',encoding='utf-8')
        static_coverage={name:row['journeyIDs'] for name,row in reached['files'].items()
                         if name in classes and classes[name]['kind'] in {'behaviour','unknown'}}
        plan['staticJourneyCoverage']={'classification':'statically reached by passing journey',
                                      'coverage':static_coverage,'receipt':str(root/'static-web-reach.json')}
    declared_coverage=plan['coverage']
    plan['coverage']=measured['coverage'] | generated_coverage
    plan['generatedCoverage']=generated_coverage
    # Static reachability affects debt admission only in its explicitly weaker
    # class. It never enters the measured execution map or executed count.
    plan['uncovered']=sorted((set(measured['uncovered'])-set(static_coverage)) | set(generated_uncovered))
    registry=json.loads((REPO/'config/neyvia.modules.json').read_text(encoding='utf-8'))
    owners={name:row['id'] for row in registry['modules'] for name in row['files']}
    plan['uncoveredByModule']=uncovered_by_module(plan['uncovered'],classes,owners)
    plan['uncoveredBySurface']=uncovered_by_surface(plan['uncovered'],classes,owners,registry)
    plan['uncoveredByCategory']=dict(Counter(classes[name]['kind'] for name in plan['uncovered']))
    plan.update(deletedPaths=deleted,configurationPaths=sorted(name for name,row in classes.items() if row['kind']=='configuration'),
                pathPolicyCounts=dict(Counter(classes[name]['kind'] for name in active_changed)) | {'deleted':len(deleted)},
                executionCoverage={'map':str(coverage_map),'newRecords':len(new_records),'reusedRecords':len(valid),
                                   'reachReusedRecords':len(reach_records),'reachReusedContracts':len(reach_reused),
                                   'importErrors':import_errors,
                                   'unexecutedChangedLines':measured['unexecutedChangedLines'],
                                   'noExecutableChanges':measured['noExecutableChanges']})
    for result in results:
        if result['step']=='build':
            result['requestedContracts']=plan['jobs'].get('build',[])
            result['witnessedContracts']=plan['jobs'].get('build',[]) if result.get('ok') else []
    if 'build' in plan['jobs'] and not build:
        results.append({'step':'build','ok':False,'status':'not run','reason':'Selected generator outcome requires a build',
                        'requestedContracts':plan['jobs']['build']})
    surfaces = sorted({name for name in (outcome_changes if release or bootstrap_baseline else changed)
                       if name.startswith("web/") and (REPO/name).is_file()})
    laya = {"status": "not available", "ok": False, "surfaces": surfaces}
    if not surfaces:
        laya = {"status": "not applicable", "ok": True, "surfaces": []}
    else:
        installed_laya = REPO/'scripts/laya_glance_gate.py'
        if laya_command is None and installed_laya.is_file():
            laya_command = [sys.executable, str(installed_laya), '--budget', str(max(1,deadline-time.perf_counter()))]
    if surfaces and laya_advisory and not laya_glance and not (release or bootstrap_baseline):
        # Advisory findings never decide the gate; the glance cost ~4 min per run. --laya-glance runs it.
        laya = {"status": "skipped (advisory)", "ok": True, "surfaces": surfaces}
    elif surfaces and laya_command and all(step_admitted(row) for row in results):
        request = root / "laya-request.json"
        request.write_text(json.dumps({"commit": commit, "sourceBindings":before,"changedSurfaces": surfaces, "renderReceipt":str(root/'render/receipt.json'),
                                       "build":str(build_directory),"assignedPorts":list(ports),
                                       "observerPorts":[48875,48876] if min(ports)<49000 else [49085,49086],
                                       "variants": ["dark-desktop", "light-desktop", "dark-phone", "light-phone"]}), encoding="utf-8")
        laya = {"status": "completed", **bounded([*laya_command, str(request)], root / "laya")}
        try:
            verdict = json.loads((root/'laya/stdout.log').read_text(encoding='utf-8'))
            expected = {(surface,variant) for surface in surfaces for variant in ['dark-desktop','light-desktop','dark-phone','light-phone']}
            admitted = {(row['surface'],row['variant']) for row in verdict['observations'] if row.get('verdict')=='looks fine' and row.get('admitted') is True and row.get('screenshotSha256') and row.get('reason')}
            laya['ok'] = laya['ok'] and verdict.get('commit') == commit and admitted == expected
            laya['verdict'] = verdict
        except (OSError,ValueError,KeyError,TypeError):
            laya.update(ok=False,status='invalid response')
    after=bindings()
    changed_sources=sorted(name for name in set(before)|set(after) if before.get(name)!=after.get(name))
    commit_stable=commit == git('rev-parse','HEAD')
    stable = before == after and commit_stable
    if stable:
        write_cache(coverage_map,records+edges)
        if new_known or known_cached:
            replaced={row['area'] for row in new_known}
            from .durability import atomic_write_json
            atomic_write_json(known_cache_path,{'schema':'neyvia.known-failure-cache.v1',
                'records':[row for row in known_cached if row.get('area') not in replaced]+new_known})
    elif commit_stable:
        # One file edited during an hour-long run must not discard every other area's trace.
        # Keep the records that bind none of the changed files; the rest rerun next time.
        moved=set(changed_sources)
        write_cache(coverage_map,[row for row in records+edges if not moved & set(row.get('sourceBindings',{}))])
    ratchet=None
    # A known failure earns no measured coverage. A changed path whose declared
    # outcome was witnessed passing inside that known-failing area is listed
    # apart instead of failing the check; a release still counts it as debt.
    credited={identity for row in results if row.get('failureClass')=='known'
              for identity in row.get('passedContracts',[])}
    plan['uncoveredByKnownFailure']=[] if release or bootstrap_baseline else sorted(
        name for name in plan['uncovered'] if set(declared_coverage.get(name,())) & credited)
    coverage_ok=not set(plan['uncovered'])-set(plan['uncoveredByKnownFailure'])
    if bootstrap_baseline:
        from .contract_ratchet import BASELINE_PATH, SCHEMA, payload_sha256
        pending={'schema':SCHEMA,'coverageSince':base,'paths':plan['uncovered']}
        from .contract_measurements import digest
        pending['sourceBinding']={'path':BASELINE_PATH,'sha256':payload_sha256(pending),
                                  'commit':commit,'policySha256':digest(REPO/'config/contract_path_policy.json')}
        (root/'baseline-proposal.json').write_text(json.dumps(pending,indent=2)+'\n',encoding='utf-8')
        ratchet={'status':'bootstrap proposal','ok':False,'baselineProposal':str(root/'baseline-proposal.json')}
    elif release:
        from .contract_ratchet import evaluate
        binding,previous,previous_binding=baseline_bindings(baseline_document)
        ratchet=evaluate(baseline_document,plan['uncovered'],source_binding=binding,
                         previous_baseline=previous,previous_source_binding=previous_binding,
                         bootstrap_authorized=previous is None,
                         failed_contracts=[identity for row in results if row.get('ok') is not True
                                           for identity in plan['jobs'].get(row['step'],[row['step']])],
                         missing_runners=plan['unboundContracts'],
                         execution_counts={'coveredFiles':len(measured['coverage'])},
                         static_web_counts={'coveredFiles':len(static_coverage)})
        coverage_ok=ratchet['ok']
    contracts_ok = stable and coverage_ok and not plan["unboundContracts"] and all(step_admitted(row) for row in results)
    glance_ok = laya_admitted(laya, allow_unavailable_laya, advisory=laya_advisory)
    executed = [row for row in results if row.get('durationMs') and row.get('status') != 'cached passing execution']
    report = {"schema": "neyvia.fast-contract-gate.v1", "commit": commit, "since": base,
              "scope":"focused" if focused else "committed-diff" if committed_only else "diff",
              "failureSummary": failure_summary(results, baseline_failures,
                                                path=str(known_failures_path or KNOWN_FAILURES_PATH), enabled=use_known_failures),
              "changedFiles": changed, **{key: value for key, value in plan.items() if key not in {"contracts", "manifests"}},
              "excludedWorkingChanges": excluded_working_changes,
              "selectedContracts": sorted(plan["contracts"]), "steps": results, "laya": laya,
              "timings": {**phase_times, 'postprocessingMs': round((time.perf_counter() - started) * 1000) - sum(phase_times.values()),
                          'stepMs': {row['step']: row['durationMs'] for row in executed},
                          'stepTotalMs': sum(row['durationMs'] for row in executed),
                          'slowestSteps': [row['step'] for row in sorted(executed, key=lambda row: -row['durationMs'])[:5]]},
              "contractsOk": contracts_ok, "releaseGate": contracts_ok and glance_ok and build and not focused and not bootstrap_baseline,
              'ratchet':ratchet, 'releaseMode':release,
              'baselineProposalReady':bool(bootstrap_baseline and stable and not plan['unboundContracts']
                                          and all(row['ok'] for row in results) and glance_ok),
              "layaPolicy": {"allowUnavailable": allow_unavailable_laya, "pending": laya['status'] == 'not available',
                             "advisory": laya_advisory is True,
                             "boundary": "Findings are retained as advisory and do not block this release" if laya_advisory is True
                             else "An unavailable hook may be explicitly pending; a failed or uncertain hook is never admitted"},
              "assignedPorts": list(ports),
              "sourceStable": stable, "sourceBindings": before,
              "sourceChangedPaths": changed_sources, "commitStable": commit_stable,
              "ok": contracts_ok and glance_ok, "buildIncluded": build,
              'buildDirectory':str(build_directory),
              "durationMs": round((time.perf_counter() - started) * 1000)}
    (root / "receipt.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if build and cached_build is None and stable:
        build_step=next((row for row in results if row['step']=='build' and row.get('ok')),None)
        if build_step:
            from .contract_build_cache import save
            save(REPO,build_cache_path,build_directory,build_inputs,build_step,root/'receipt.json')
    return report


def group_uses_ports(area, manifest, contracts=None):
    """Whether a group starts fixture services on the assigned ports (its runner asks proof_port for one)."""
    from .proof_verifier import ADAPTERS, RUNNERS
    if contracts is not None and 'networkContracts' in manifest:
        return bool(set(contracts) & set(manifest['networkContracts']))
    owner = REPO/RUNNERS[area] if area in RUNNERS else REPO/'src'/Path(*ADAPTERS[area].split('.')).with_suffix('.py')
    return bool(manifest.get('networkContracts', True)) and bool(re.search(r'\b(?:proof_port|proofPort)\(', owner.read_text(encoding='utf-8')))


def worker(spec):
    from .subprocess_utils import install_hidden_subprocess_default
    install_hidden_subprocess_default()
    if not spec.is_file() and (spec.parent.parent/'jobs.json').is_file():
        # A step stopped by fail-fast has its spec only in the gate's job index.
        indexed = json.loads((spec.parent.parent/'jobs.json').read_text(encoding='utf-8')).get(spec.parent.name)
        if indexed is not None:
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text(json.dumps(indexed), encoding='utf-8')
    job = json.loads(spec.read_text(encoding="utf-8"))
    root = Path(job.get('stateRoot', spec.parent / "state")).resolve()
    if not root.is_relative_to(p22().resolve()):
        raise ValueError(f'Worker stateRoot must stay under {p22()}')
    root.mkdir(parents=True, exist_ok=True)
    # Bind installed code resources before isolating user/runtime homes.
    # Their exact bytes are public tooling data, never account state.
    import tempfile
    import shutil
    original_home=Path.home()
    os.environ.setdefault('NEYVIA_GATE_RESOURCE_HOME',str(original_home))
    if os.name != 'nt':  # outside Windows the runs folder is in the home folder, which is about to change
        os.environ['NEYVIA_RUNS_ROOT']=str(runs_root())
    import site
    os.environ.setdefault('PYTHONUSERBASE',site.getuserbase())
    token_cache=bind_tokenizer_cache(root)
    rustc=Path(os.environ.get('RUSTUP_HOME') or original_home/'.rustup')/'toolchains/stable-x86_64-pc-windows-msvc/bin/rustc.exe'
    if rustc.is_file():os.environ['NEYVIA_GATE_RUSTC']=str(rustc)
    os.environ["NEYVIA_GATE_CONTRACTS"] = json.dumps(job["contracts"])
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "CODEX_HOME", "HERMES_HOME", "OPENCLAW_STATE_DIR", "TEMP", "TMP"):
        target = root / "home" / key.lower()
        target.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(target)
    if os.name != 'nt':  # Windows keeps this list under LOCALAPPDATA; elsewhere a check's programs shared the person's own
        os.environ['NEYVIA_RESOURCE_DIR'] = str(root / 'home/localappdata/Neyvia-resources')
    (root / "home/userprofile/AppData/Local").mkdir(parents=True, exist_ok=True)  # Chrome refuses to start in a profile without it
    tempfile.tempdir=str(root/'home/temp')
    for key in list(os.environ):
        if any(word in key.upper() for word in ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH_FILE")):
            os.environ.pop(key)
    if token_cache is not None:os.environ['TIKTOKEN_CACHE_DIR']=str(token_cache)
    for key in ("NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL", "FLUXIO_WORKSPACE_ROOT"):
        os.environ.pop(key, None)
    from .proof_ports import configure_ports, configure_asyncio
    declared=os.environ.get('NEYVIA_GATE_ASSIGNED_PORTS','49081-49089')
    first,last=map(int,declared.split('-'))
    admitted=list(range(first,last+1))
    os.environ['NEYVIA_PROOF_UI_PORT']=str(last)  # the module server of checks that draw a screen; no fixture role uses the last port
    # Only this area's manifest: parsing every authored proof cost ~0.3 s per worker.
    manifest={row['area']:row for row in proof_manifest_rows()}.get(job['area'], {})
    if 'portRoles' in manifest:
        admitted=list(assigned_ports(job.get('ports') or json.loads(os.environ.get('NEYVIA_GATE_WORKER_PORTS', '[49087,49088]'))))
        configure_ports(admitted, roles=manifest['portRoles'], phases=manifest.get('portPhases'))
        os.environ['NEYVIA_BROWSER_PROOF_PORTS']=','.join(map(str,admitted))
    else:
        configure_ports(admitted[:6])
    # Also where no fixture role is declared: every event loop opens a wake-up connection of its own.
    configure_asyncio(admitted[:6],pairs=manifest.get('asyncioLoops',1))
    # A group whose subject picks any free port itself (the project preview's proxy) may use this PC's own ports, never
    # the running app's.
    own_ports=manifest.get('freeLoopbackPorts') is True
    os.environ['NEYVIA_SYSTEM_PYTHON']=sys.executable
    os.environ['NEYVIA_LAYA_AUTOSTART']='0'
    from .proof_credential_guard import install
    install(root, temporary=root/'home/temp')
    # The guard admits this exact synthetic proof subtree, not its parent or
    # any real account store. Every adapter fixture must live beneath it.
    proof_root=root/'.agent_control/proofs'
    proof_root.mkdir(parents=True,exist_ok=True)
    def audit(event, args):
        if event == 'subprocess.Popen':
            executable=str(args[0]).lower()
            # A stand-in the check wrote itself; a bare name is looked up on PATH, whatever the current folder is.
            own=Path(executable).is_absolute() and Path(executable).resolve().is_relative_to(Path(str(root).lower()))
            if not own and Path(executable).name in {'chrome.exe','chromium.exe','chrome','chromium','msedge.exe'}:
                raise PermissionError('P22 journeys require the admitted headless Obscura engine')
        if event in {"socket.bind", "socket.connect"}:
            address = args[1]
            if (own_ports and isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}
                    and not 47870 <= address[1] <= 47920):
                return
            if not isinstance(address, tuple) or address[0] not in {"127.0.0.1", "::1"} or address[1] not in {*admitted, last}:
                raise PermissionError("P22 proof may only use its assigned loopback ports, not " + str(address)[:80])
    sys.addaudithook(audit)
    from .proof_verifier import _run_area
    # Historical adapters declare six distinct fixture roles. They share the
    # assigned block only while executing; pure adapters retain parallelism.
    from .proof_verifier import ADAPTERS, RUNNERS
    if job['area'] not in RUNNERS and job['area'] not in ADAPTERS:
        report={'ok':False,'contracts':[],'cases':[], 'error':'No registered runner for area: '+job['area'], 'missingWitnesses':job['contracts']}
        (spec.parent/'outcomes.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps({'area':job['area'],'ok':False,'error':report['error']}))
        return 1
    network = group_uses_ports(job['area'], manifest, job['contracts'])
    inputs = None
    if job.get('inputs'):
        from .self_check import Inputs
        inputs = Inputs(REPO)
    trace = None
    if job.get('measure'):
        from .contract_execution import start, start_children
        scope_path = output_root(job.get('traceScope') or os.environ.get('NEYVIA_P22_TRACE_SCOPE'))
        trace_start = start_children if manifest.get('traceMode') == 'children' else start
        trace = trace_start(REPO, spec.parent/'trace', job['contracts'], scope=scope_path)
    try:
        if network:
            from .harness_jobs import _exclusive_job_lock
            # The ports belong to the PC, so the lock does too: a release's self-check and a checkout's gate used to
            # hold one lock each and take the same ports.
            guard_dir = p22() / 'ports'
            guard_dir.mkdir(parents=True, exist_ok=True)
            with _exclusive_job_lock(guard_dir / ('ports-' + '-'.join(map(str, admitted))), timeout_seconds=240):
                report=_run_area(job['area'],proof_root)
        else:
            report=_run_area(job['area'],proof_root)
    except Exception as error:
        # Preserve a failed observation and its trace rather than losing both
        # receipts when an adapter raises. Such execution never earns coverage.
        report={'ok':False,'contracts':[],'cases':[],
                'error':f'{type(error).__name__}: {error}'}
    finally:
        execution = trace.stop() if trace is not None else None
    witnessed, missing = evaluate_witnesses(report, job['contracts'])
    if execution is not None:
        execution['ok'] = execution.get('ok') is True and report.get('ok') is True and not missing
        execution['contracts'] = sorted(set(job['contracts']) & witnessed) if execution['ok'] else []
        (spec.parent/'execution.json').write_text(json.dumps(execution,indent=2)+'\n',encoding='utf-8')
    if inputs is not None:
        (spec.parent/'inputs.json').write_text(json.dumps(inputs.rows()),encoding='utf-8')
    (spec.parent / "outcomes.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"area": job["area"], "ok": report.get("ok"), "requestedContracts": job["contracts"]}))
    return int(not report.get("ok"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--paths", nargs="+", help="Explicit impact paths for a focused CL procedure")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--workers", type=int, default=1,
                        help='Default reserves the second heavy slot for an owned worker child')
    parser.add_argument("--timeout", type=float, default=240, help="Total wall deadline in seconds; use 55 for a commit check, release diffs default to 240")
    parser.add_argument("--skip-build", action="store_true", help="Startup/focused contract checks only; never release admission")
    parser.add_argument("--laya-command", nargs="+", help="Pluggable LAYA process, given a JSON request file as its last argument")
    parser.add_argument('--ports', nargs=2, type=int, default=[49087, 49088], help='Two owned ports in the explicitly assigned gate block')
    parser.add_argument('--allow-unavailable-laya', action='store_true', help='Explicit release policy: report an unavailable glance as pending; failed or uncertain responses still fail')
    parser.add_argument('--laya-advisory', action='store_true', help='Explicit release policy: retain all glance findings as advisory without blocking release')
    parser.add_argument('--laya-glance', action='store_true', help='Run the advisory LAYA glance too (skipped by default when advisory)')
    parser.add_argument('--committed-only', action='store_true', help='Check the committed candidate diff; preserve unrelated local working state')
    parser.add_argument('--coverage-map',type=Path,help='Source-bound passing execution cache; defaults to the owned P22 evidence root')
    parser.add_argument('--measure-all',action='store_true',help='Bootstrap execution measurement of all authored outcomes once; never runs pytest')
    parser.add_argument('--import-measurements',nargs='+',type=Path,default=[],help='Admit source-bound PASS receipts from bounded measurement batches')
    parser.add_argument('--known-failures',type=Path,help='Known-failure baseline; defaults to '+KNOWN_FAILURES_PATH)
    parser.add_argument('--no-known-failures',action='store_true',help='Strict: every failure stops the run, as before the baseline')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--release',action='store_true',help='Admit only non-growing debt against the committed coverage baseline')
    mode.add_argument('--bootstrap-baseline',action='store_true',help='Write a debt proposal after real outcomes; proposal cannot admit a release')
    args = parser.parse_args()
    if args.worker:
        return worker(args.worker)
    if args.release and not args.since:
        from .contract_ratchet import BASELINE_PATH
        args.since=json.loads((REPO/BASELINE_PATH).read_text(encoding='utf-8'))['coverageSince']
    if not args.since or args.workers < 1 or args.timeout <= 0:
        parser.error("--since, positive workers and a positive deadline are required")
    report = run(args.since, changed=args.paths, root=args.root, workers=args.workers, timeout=args.timeout, build=not args.skip_build,
                 laya_command=args.laya_command, ports=args.ports, allow_unavailable_laya=args.allow_unavailable_laya,
                 committed_only=args.committed_only,coverage_map=args.coverage_map,measure_all=args.measure_all,
                 measurement_indices=args.import_measurements,release=args.release,
                 bootstrap_baseline=args.bootstrap_baseline, laya_advisory=args.laya_advisory, laya_glance=args.laya_glance,
                 known_failures_path=args.known_failures, use_known_failures=not args.no_known_failures)
    print(json.dumps(report, indent=2))
    print(summary_text(report), file=sys.stderr)
    return int(not report["ok"])


def summary_text(report):
    """Short human verdict: new failures first, then known, fixed-known and time."""
    summary, timings = report['failureSummary'], report['timings']
    lines = ['gate ' + ('PASS' if report['ok'] else 'FAIL') + ' in ' + str(round(report['durationMs'] / 1000, 1)) + ' s'
             + ' (selection ' + str(round(timings.get('selectionMs', 0) / 1000, 1))
             + ' s, preparation ' + str(round(timings.get('preparationMs', 0) / 1000, 1))
             + ' s, steps ' + str(round(timings.get('executionMs', 0) / 1000, 1)) + ' s)']
    for row in summary['newFailures']:
        first = (row['signatures'] or [{}])[0]
        lines.append('  NEW   ' + row['step'] + ': ' + str(first.get('case')) + ' - ' + str(first.get('message', ''))[:200])
    for row in summary['knownFailures']:
        lines.append('  known ' + row['step'] + ': ' + ', '.join(row['knownFailures']))
    for row in summary['fixedKnownFailures']:
        lines.append('  FIXED ' + row['id'] + ' (' + row['step'] + ' passes; remove it from the baseline)')
    stopped = [row['step'] for row in report['steps'] if row.get('status') == 'not run']
    if stopped:
        lines.append('  not run: ' + str(len(stopped)) + ' steps')
    if report.get('uncoveredByKnownFailure'):
        lines.append('  uncovered only because of a known failure: ' + str(len(report['uncoveredByKnownFailure'])) + ' paths')
    uncovered = len(report['uncovered']) - len(report.get('uncoveredByKnownFailure', []))
    if uncovered:
        lines.append('  uncovered changed paths: ' + str(uncovered))
    slow = timings.get('stepMs', {})
    if slow:
        lines.append('  slowest: ' + ', '.join(name + ' ' + str(round(slow[name] / 1000, 1)) + ' s' for name in timings['slowestSteps']))
    return '\n'.join(lines)
