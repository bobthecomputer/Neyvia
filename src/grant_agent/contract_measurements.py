"""Reuse source-bound execution of passing outcomes, never declared ownership."""
from __future__ import annotations

from collections import defaultdict
import ast
import copy
import hashlib
import codecs
import json
from pathlib import Path
import types

SCHEMA = 'neyvia.contract-execution-cache.v1'
# The gate's own machinery runs inside every measured area, so it is bound by every record. An edit to it says
# nothing about those outcomes; it re-runs only the contracts that declare it (measured-coverage, fast-contracts, ...).
HARNESS_FILES = frozenset({'scripts/gate.py', 'src/grant_agent/contract_gate.py', 'src/grant_agent/contract_execution.py',
                           'src/grant_agent/contract_measurements.py', 'src/grant_agent/contract_coverage.py',
                           'src/grant_agent/contract_diff.py', 'src/grant_agent/contract_resources.py',
                           'src/grant_agent/proof_verifier.py', 'src/grant_agent/proof_ports.py',
                           'src/grant_agent/proof_credential_guard.py', 'src/grant_agent/self_check.py'})


# Declaration and generated-index files: each contract's own declaration is bound by its spec digest, and the
# indexes are guarded by their generator contracts (p22.manual-compiler, p22.manual-cache, p22.module-registry).
# Binding whole files made one added contract in a manual stale every outcome that manual declares.
INDEX_FILES = frozenset({'config/fixcl_manual_cache.json', 'config/neyvia.modules.json', 'MODULES.md'})


def harness_exempt(record, contracts):
    """Bound files this record may ignore: the gate machinery, manuals and generated indexes, except any that its
    own contracts declare in checkedAt."""
    from .contract_gate import sites
    declared = {name for identity in record.get('contracts', []) if identity in contracts
                for site in contracts[identity].get('checkedAt', []) for name in sites(site)}
    manuals = {name for name in record.get('sourceBindings', {})
               if name.startswith('manuals/') and name.endswith(('.cl', '.manual.json'))}
    return (HARNESS_FILES | INDEX_FILES | manuals) - declared


def outcome_passes(report):
    """A positive summary cannot override any explicit failed witness."""
    if not isinstance(report, dict) or report.get('ok') is not True or report.get('failures'):
        return False
    for field in ('cases', 'checks', 'outcomes', 'contracts'):
        for row in report.get(field, []):
            if isinstance(row, dict) and (row.get('ok') is False
                    or str(row.get('status', '')).casefold() in {'fail', 'failed', 'error'}):
                return False
    return True


def _content_hashes(raw):
    raw_sha = hashlib.sha256(raw).hexdigest()
    try:
        normalized = raw.decode('utf-8').replace('\r\n', '\n').encode('utf-8')
    except UnicodeDecodeError:
        normalized = raw
    return hashlib.sha256(normalized).hexdigest(), raw_sha


def _snapshot_entry(path, snapshot=None):
    path = Path(path).resolve()
    key = str(path)
    if snapshot is not None and key in snapshot:
        return snapshot[key]
    hashes = _path_hashes(path)
    entry = {'hashes': hashes}
    if snapshot is not None:
        snapshot[key] = entry
    return entry


def _path_hashes(path):
    """Hash source bytes with bounded buffers, preserving LF-normalized digests."""
    raw_hash, normalized_hash = hashlib.sha256(), hashlib.sha256()
    decoder = codecs.getincrementaldecoder('utf-8')()
    valid_utf8, carry = True, b''
    with Path(path).open('rb') as source:
        while chunk := source.read(65536):
            raw_hash.update(chunk)
            if valid_utf8:
                try: decoder.decode(chunk, final=False)
                except UnicodeDecodeError: valid_utf8 = False
            combined = carry + chunk
            carry = b'\r' if combined.endswith(b'\r') else b''
            normalized_hash.update((combined[:-1] if carry else combined).replace(b'\r\n', b'\n'))
    normalized_hash.update(carry)
    if valid_utf8:
        try: decoder.decode(b'', final=True)
        except UnicodeDecodeError: valid_utf8 = False
    raw_sha = raw_hash.hexdigest()
    return normalized_hash.hexdigest() if valid_utf8 else raw_sha, raw_sha


def _digests(path, snapshot=None):
    # Reuse bytes only inside an explicit admission snapshot. Never key a
    # correctness decision to timestamps, which are not content-change tokens
    # on every supported filesystem.
    return _snapshot_entry(path, snapshot)['hashes']


def digest(path, snapshot=None):
    return _digests(path, snapshot)[0]


def hashes(path, snapshot=None):
    return set(_digests(path, snapshot))


def _json(path, snapshot):
    entry = _snapshot_entry(path, snapshot)
    if 'json' not in entry:
        with Path(path).resolve().open(encoding='utf-8') as source:
            parsed = json.load(source)
        if _path_hashes(path) != entry['hashes']:
            raise ValueError('Receipt changed during measured-cache validation')
        entry['json'] = parsed
    return entry['json']


def spec_digest(row):
    spec = {key: value for key, value in row.items() if key not in {'areas', 'source'}}
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_cache(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'schema': SCHEMA, 'records': []}
    if data.get('schema') != SCHEMA or not isinstance(data.get('records'), list):
        raise ValueError('Invalid measured coverage cache')
    return data


def write_cache(path, records):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    from .durability import atomic_write_json
    atomic_write_json(path, {'schema': SCHEMA, 'records': records})


def owned_receipt(repo, path):
    path=Path(path).resolve()
    if not any(path.is_relative_to(parent.resolve()) for parent in
               [__import__('grant_agent.runs_root',fromlist=['runs_root']).runs_root(),repo/'.agent_control/p22']):
        raise ValueError('Execution receipt must stay in the owned evidence roots')
    return path


def source_path(repo, name):
    if not isinstance(name,str) or Path(name).is_absolute():raise ValueError('Invalid relative source binding')
    path=(repo/name).resolve()
    if not path.is_relative_to(repo.resolve()):raise ValueError('Source binding escapes candidate')
    return path


def bound_digest(repo, name, snapshot):
    """(path, digest) of a bound source, or (None, '') when it is gone. Read once per snapshot: dozens of outcomes bind
    the same thousands of files, and looking each one up again took longer than running the outcomes."""
    key = (str(repo), name)
    if key not in snapshot:
        path = source_path(repo, name)
        snapshot[key] = (path, digest(path, snapshot)) if path.is_file() else (None, '')
    return snapshot[key]


def scope_binding(repo, trace, *, snapshot=None):
    """Validate scoped observations without granting the scope execution credit."""
    scope = trace.get('traceScope')
    if scope is None: return None  # Previously measured and browser receipts.
    if not isinstance(scope, dict) or scope.get('schema') != 'neyvia.python-trace-scope.v1':
        raise ValueError('Invalid execution trace scope')
    path = owned_receipt(repo, scope['path'])
    if _digests(path, snapshot)[1] != scope.get('sha256'):
        raise ValueError('Execution trace scope changed')
    document = _json(path, {} if snapshot is None else snapshot)
    if (not isinstance(document, dict) or not isinstance(document.get('files'), dict)
            or document.get('files') != scope.get('files') or document.get('pathPolicy') != scope.get('pathPolicy')):
        raise ValueError('Scope receipt differs from the executed scope')
    policy = scope['pathPolicy']
    if not isinstance(policy, dict): raise ValueError('Invalid trace path-policy binding')
    if policy.get('origin') == 'repository': policy_path = repo/'config/contract_path_policy.json'
    elif policy.get('origin') == 'bundled-default': policy_path = Path(__file__).resolve().parents[2]/'config/contract_path_policy.json'
    else: raise ValueError('Unknown trace path-policy origin')
    if _digests(policy_path, snapshot)[1] != policy.get('sha256'):
        raise ValueError('Trace path policy changed')
    for name, row in trace.get('files', {}).items():
        declared = document['files'].get(name)
        if not isinstance(declared, dict) or not isinstance(row, dict): raise ValueError('Observed file is outside the trace scope')
        if (row.get('lineData') is True and declared.get('lineData') is True
                and not set(row.get('lines', [])) <= set(declared.get('lines', []))):
            raise ValueError('Observed lines are outside the trace scope')
    return {'path': str(path), 'sha256': scope['sha256'], 'pathPolicy': policy}


_UNITS: dict[str, dict] = {}


def code_units(path, snapshot=None):
    """A Python file's behaviour units: each function's code, and the top level with every function body removed.

    Hashes come from the syntax tree without positions, so moved lines, comments and blank lines change nothing.
    Decorators, defaults and class bodies run at import and stay in the top level. A file that does not parse
    has no units, so nothing in it can be reused.
    """
    key = digest(path, snapshot)
    if key in _UNITS:
        return _UNITS[key]
    try:
        tree = ast.parse(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, SyntaxError, ValueError):
        _UNITS[key] = None
        return None
    units = {}

    def visit(body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + node.name
                unit = hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()[:20]
                if name in units:  # a setter, an overload, or one version per system: a change to any of them counts
                    unit = hashlib.sha256((units[name] + unit).encode()).hexdigest()[:20]
                units[name] = unit
                visit(node.body, name + '.<locals>.')
            elif isinstance(node, ast.ClassDef):
                visit(node.body, prefix + node.name + '.')
            elif isinstance(node, (ast.If, ast.Try, ast.TryStar, ast.Match, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)):
                for field in ('body', 'orelse', 'finalbody'):
                    visit(getattr(node, field, []) or [], prefix)
                for branch in [*getattr(node, 'handlers', []), *getattr(node, 'cases', [])]:
                    visit(branch.body, prefix)
    visit(tree.body, '')
    top = copy.deepcopy(tree)
    for node in ast.walk(top):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node.body = [ast.Pass()]
    value = {'top': hashlib.sha256(ast.dump(top, include_attributes=False).encode()).hexdigest()[:20], 'units': units}
    _UNITS[key] = value
    return value


def _unit_name(name, units):
    """The fingerprinted function a started code object belongs to (a lambda or generator inside it maps to the
    function); None for module and class-body code, which the top-level hash covers."""
    while name not in units:
        if '.<locals>.' in name:
            name = name.rsplit('.<locals>.', 1)[0]
        elif '.' in name:
            name = name.rsplit('.', 1)[0]
        else:
            return None
    return name


def reach_bindings(repo, trace):
    """Per reached file: its digest, top-level hash and the hashes of the functions that actually ran."""
    reach = {}
    for name, row in (trace.get('reach') or {}).items():
        if name in HARNESS_FILES:
            continue  # exempt from validity (see harness_exempt); its own contracts cover it
        path = source_path(repo, name)
        if not path.is_file() or row.get('sha256') not in hashes(path):
            raise ValueError('Reached source changed before receipt admission: ' + name)
        fingerprint = code_units(path)
        if fingerprint is None:
            raise ValueError('Reached source has no parseable behaviour units: ' + name)
        ran = {_unit_name(unit, fingerprint['units']) for unit in row.get('units', [])}
        reach[name] = {'sha256': digest(path), 'top': fingerprint['top'],
                       'units': {unit: fingerprint['units'][unit] for unit in sorted(ran - {None})}}
    return reach


def reach_valid(record, repo, contracts, *, snapshot=None, require_pass=True):
    """A passing outcome still holds when every edit since it ran touched only code it never executed.

    Bound non-Python inputs (specs, manuals, configuration) must be byte-identical, as in fresh(). A reached
    Python file may differ only in functions this outcome never ran; its top level must be unchanged.
    """
    if not isinstance(record, dict) or not isinstance(record.get('reach'), dict) or not record.get('contracts'):
        return False
    snapshot = {} if snapshot is None else snapshot
    try:
        receipt = record.get('receipt')
        if not receipt:
            return False
        path = owned_receipt(repo, receipt['path'])
        if digest(path, snapshot) != receipt['sha256']:
            return False
        trace = _json(path, snapshot)
        if trace.get('sourceStable') is not True:
            return False
        if require_pass and (trace.get('ok') is not True or set(record['contracts']) != set(trace.get('contracts', []))):
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return inputs_unchanged(record, repo, contracts, snapshot=snapshot)


def inputs_unchanged(record, repo, contracts, *, snapshot=None):
    """True while the claims, the bound files and the functions that ran are all what they were (see reach_valid)."""
    snapshot = {} if snapshot is None else snapshot
    reach = record['reach']
    try:
        for identity in record['contracts']:
            if identity not in contracts or record.get('specs', {}).get(identity) != spec_digest(contracts[identity]):
                return False
        if any(source_path(repo, name).exists() for name in record.get('absentSources', [])):
            return False

        def unchanged(name, sha):
            current, now = bound_digest(repo, name, snapshot)
            if now == sha:
                return True
            row = reach.get(name)
            if row is None or current is None:
                return False
            fingerprint = code_units(current, snapshot)
            return (fingerprint is not None and fingerprint['top'] == row['top']
                    and all(fingerprint['units'].get(unit) == value for unit, value in row['units'].items()))
        exempt = harness_exempt(record, contracts)
        for name, sha in record.get('sourceBindings', {}).items():
            if name not in exempt and not unchanged(name, sha):
                return False
        for name, row in reach.items():
            if name not in exempt and not unchanged(name, row['sha256']):
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def measured_record(repo, area, identities, trace, contracts, *, receipt=None, manifest=None):
    """Call only after all requested witnesses and the outcome itself passed."""
    if trace.get('ok') is not True or trace.get('sourceStable') is not True:
        raise ValueError('Failed or unstable execution cannot supply coverage')
    if not set(identities) <= set(trace.get('contracts', [])):
        raise ValueError('Trace omitted requested passing outcome identities')
    scoped = scope_binding(repo, trace)
    files, bindings, absent = {}, {}, set()
    for name, row in trace.get('files', {}).items():
        path = (repo/name).resolve()
        if not path.is_relative_to(repo.resolve()) or not path.is_file():
            raise ValueError('Execution source is outside the candidate: '+name)
        if row.get('sha256') not in hashes(path):
            raise ValueError('Executed source changed before receipt admission: '+name)
        files[name] = {**row, 'sha256': digest(path)}
        bindings[name] = files[name]['sha256']
    # Specifications and their actual adapter are inputs to the observation.
    if manifest:
        paths = [manifest.get('_source', 'config/proofs/'+area+'.json')]
        module = manifest.get('module', '')
        runner = manifest.get('runner')
        if module: paths.append('src/'+module.replace('.', '/')+'.py')
        if runner: paths.append(runner)
        paths.extend(manifest.get('sourceFiles', []))
        for name in paths:
            path = source_path(repo, name)
            if path.is_file(): bindings[name] = digest(path)
            else: absent.add(name)
    from .contract_gate import sites
    for identity in identities:
        spec=contracts[identity]
        names={spec.get('source')} | {name for site in spec.get('checkedAt',[]) for name in sites(site)}
        for name in names:
            if name:
                if source_path(repo,name).is_file():bindings[name]=digest(repo/name)
                else:absent.add(name)
    if not receipt:raise ValueError('A passing execution receipt is required')
    path=owned_receipt(repo,receipt)
    if json.loads(path.read_text(encoding='utf-8')) != trace:
        raise ValueError('Execution receipt differs from the admitted observation')
    receipt_row = {'path': str(path), 'sha256': digest(path)}
    record = {'area': area, 'measurementUnit':'passing outcome group', 'contracts': sorted(identities), 'files': files,
              'sourceBindings': bindings, 'absentSources': sorted(absent),
              'specs': {identity: spec_digest(contracts[identity]) for identity in identities},
              'receipt': receipt_row, 'scopeBinding': scoped}
    if 'reach' in trace:
        record['reach'] = reach_bindings(repo, trace)
    return record


def fresh(record, repo, contracts, *, snapshot=None):
    if not isinstance(record,dict):return False
    # A passing outcome whose trace hit no changed lines is still reusable while its bindings hold; it earns no
    # line credit in admission. Requiring hits made 44 of 96 areas re-run on every gate.
    if not record.get('contracts'):
        return False
    # An omitted snapshot is local to this call, so later calls always reread
    # current bytes while all checks within this call see the same receipt.
    snapshot = {} if snapshot is None else snapshot
    try:
        for identity in record['contracts']:
            if identity not in contracts or record.get('specs', {}).get(identity) != spec_digest(contracts[identity]):return False
        if any(source_path(repo,name).exists() for name in record.get('absentSources',[])):return False
        from .contract_gate import sites
        for identity in record['contracts']:
            spec=contracts[identity]
            required={spec.get('source')} | {name for site in spec.get('checkedAt',[]) for name in sites(site)}
            if any(name and name not in record['sourceBindings'] and name not in record.get('absentSources',[])
                   for name in required):return False
        exempt = harness_exempt(record, contracts)
        if any(digest(source_path(repo,name), snapshot) != sha for name, sha in record['sourceBindings'].items()
               if name not in exempt): return False
        receipt = record.get('receipt')
        if not receipt:return False
        path=owned_receipt(repo,receipt['path'])
        trace = _json(path, snapshot)
        if digest(path, snapshot) != receipt['sha256']:return False
        if trace.get('ok') is not True or trace.get('sourceStable') is not True:return False
        if record.get('scopeBinding') != scope_binding(repo, trace, snapshot=snapshot):return False
        if set(record['contracts']) != set(trace.get('contracts',[])):return False
        if set(record['files']) != set(trace.get('files',{})):return False
        for name,row in record['files'].items():
            observed=trace['files'][name]
            if name in exempt:continue
            if observed.get('sha256') not in hashes(source_path(repo,name), snapshot):return False
            if row.get('sha256') != record['sourceBindings'].get(name):return False
            if row.get('lines') != observed.get('lines') or row.get('lineData') != observed.get('lineData'):return False
            if row.get('kind') != observed.get('kind'):return False
    except (OSError,ValueError,KeyError,TypeError):
        return False
    return True


def import_index(repo, path, contracts, manifests):
    """Admit only the independently passing worker receipts in a measured batch."""
    path=owned_receipt(repo,path)
    index=json.loads(path.read_text(encoding='utf-8'))
    if index.get('schema') != 'neyvia.execution-measurement.v1':raise ValueError('Unknown measurement index')
    records=[]
    selected = [(area, None) for area in index.get('areasPassing', []) if isinstance(area, str)]
    passing_areas = {area for area, _ in selected}
    for partial in index.get('areasPartial', []):
        if not isinstance(partial, dict) or partial.get('ok') is not True or partial.get('status') != 'partial':
            continue
        area = partial.get('area')
        if (not isinstance(area, str) or not area or Path(area).name != area
                or area in passing_areas):
            continue
        requested = partial.get('requestedContracts')
        passed = partial.get('passedContracts')
        excluded = partial.get('excludedIDs', partial.get('notAvailableContracts', {}))
        if isinstance(excluded, dict):
            excluded = list(excluded)
        if (not isinstance(requested, list) or not requested
                or not all(isinstance(item, str) and item for item in requested)
                or len(set(requested)) != len(requested)
                or not isinstance(passed, list)
                or not all(isinstance(item, str) and item for item in passed)
                or len(set(passed)) != len(passed) or set(passed) != set(requested)
                or not isinstance(excluded, list)
                or not all(isinstance(item, str) and item for item in excluded)
                or set(requested) & set(excluded)):
            continue
        selected.append((area, set(requested)))
        passing_areas.add(area)
    for area, partial_contracts in selected:
        folder=path.parent/area
        outcome=json.loads((folder/'outcomes.json').read_text(encoding='utf-8'))
        trace_path=folder/'execution.json'
        trace=json.loads(trace_path.read_text(encoding='utf-8'))
        if not outcome_passes(outcome):raise ValueError('Failed or contradictory outcome in passing measurement index')
        witnessed={identity for case in outcome.get('cases',[]) if case.get('ok') is True
                   for identity in case.get('contracts',[case.get('id')]) if identity}
        witnessed.update(row if isinstance(row,str) else row.get('id') for row in outcome.get('contracts',[])
                         if isinstance(row,str) or row.get('status')=='passed')
        witnessed.update(row.get('id') for row in outcome.get('outcomes',[]) if row.get('status')=='PASS')
        identities=trace.get('contracts',[])
        if not identities or not set(identities)<=witnessed:raise ValueError('Measured outcome omitted passing witnesses')
        if partial_contracts is not None:
            if (trace.get('ok') is not True or trace.get('sourceStable') is not True
                    or set(identities) != partial_contracts):
                continue
        records.append(measured_record(repo,area,identities,trace,contracts,receipt=trace_path,manifest=manifests.get(area)))
    return records


def known_failure_record(repo, area, identities, trace, contracts, *, receipt, manifest=None, known=()):
    """A step that failed only with baselined signatures, bound like a passing outcome (sources, specs, reach).

    It is replayed as the same known failure until something it ran changes; it never earns coverage.
    """
    if trace.get('sourceStable') is not True or not known:
        raise ValueError('Only a source-stable, baselined failure can be replayed')
    bindings, absent = {}, set()
    for name, row in trace.get('files', {}).items():
        path = source_path(repo, name)
        if not path.is_file() or row.get('sha256') not in hashes(path):
            raise ValueError('Executed source changed before receipt admission: ' + name)
        bindings[name] = digest(path)
    names = set()
    if manifest:
        names.add(manifest.get('_source', 'config/proofs/' + area + '.json'))
        if manifest.get('module'): names.add('src/' + manifest['module'].replace('.', '/') + '.py')
        if manifest.get('runner'): names.add(manifest['runner'])
        names.update(manifest.get('sourceFiles', []))
    from .contract_gate import sites
    for identity in identities:
        spec = contracts[identity]
        names |= {spec.get('source')} | {name for site in spec.get('checkedAt', []) for name in sites(site)}
    for name in filter(None, names):
        path = source_path(repo, name)
        if path.is_file(): bindings[name] = digest(path)
        else: absent.add(name)
    path = owned_receipt(repo, receipt)
    if json.loads(path.read_text(encoding='utf-8')) != trace:
        raise ValueError('Execution receipt differs from the replayed observation')
    return {'area': area, 'measurementUnit': 'known failure', 'contracts': sorted(identities),
            'knownFailures': sorted(known), 'sourceBindings': bindings, 'absentSources': sorted(absent),
            'specs': {identity: spec_digest(contracts[identity]) for identity in identities},
            'receipt': {'path': str(path), 'sha256': digest(path)}, 'reach': reach_bindings(repo, trace)}


def executable_lines(path):
    """Python comments/blank lines have no executable changed-line obligation."""
    if Path(path).suffix != '.py': return None
    try: code = compile(Path(path).read_text(encoding='utf-8-sig'), str(path), 'exec')
    except (OSError, SyntaxError): return None
    pending, lines = [code], set()
    while pending:
        current = pending.pop()
        lines.update(line for _, _, line in current.co_lines() if line)
        pending.extend(value for value in current.co_consts if isinstance(value, types.CodeType))
    return lines


def admission(repo, details, records, contracts, *, reached=()):
    snapshot = {}
    valid = [row for row in records if fresh(row, repo, contracts, snapshot=snapshot)]
    # An outcome reused by function-level reach keeps line credit only for files that are byte-identical,
    # so shifted line numbers in an edited file never earn coverage.
    for record in reached:
        kept = {name: row for name, row in record.get('files', {}).items()
                if source_path(repo, name).is_file() and digest(source_path(repo, name), snapshot) == row.get('sha256')}
        valid.append({**record, 'files': kept})
    observed = defaultdict(list)
    for record in valid:
        for name, row in record['files'].items(): observed[name].append((record, row))
    coverage, uncovered, missing_lines, no_executable = {}, [], {}, []
    for name, change in details.items():
        if change['status'] == 'deleted': continue
        entries = observed.get(name, [])
        lines = set(change.get('lines', []))
        executable = executable_lines(repo/name)
        if change.get('lineData') is True and executable is not None:
            lines &= executable
            if not lines:
                no_executable.append(name)
                continue
        passed, seen = set(), set()
        for record, row in entries:
            # Opening an input (including for hashing) is not execution.
            # Keep these reads bound for invalidation, never as coverage credit.
            if row.get('kind') == 'configuration-read':continue
            measured = set(row.get('lines', []))
            seen.update(measured)
            if change.get('lineData') is not True or row.get('lineData') is not True or bool(lines & measured):
                passed.update(record['contracts'])
        if passed: coverage[name] = sorted(passed)
        else: uncovered.append(name)
        if lines and lines-seen: missing_lines[name] = sorted(lines-seen)
    return {'coverage': coverage, 'uncovered': sorted(uncovered), 'unexecutedChangedLines': missing_lines,
            'noExecutableChanges': no_executable, 'validRecords': len(valid)}


def impacted(records, changed, contracts):
    """An old trace is an impact edge even when its hashes require remeasurement."""
    changed = set(changed)
    return {identity for row in records if changed & set(row.get('sourceBindings', {}))
            for identity in row.get('contracts', []) if identity in contracts}
