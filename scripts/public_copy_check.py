"""Is a public copy whole? Nothing it names is missing, and what was made ahead of time still fits its files.

scripts/public_export.py takes files out by where they lie, and nothing said so when the app needs one of them: the
first-run base pack lost its icons, an update lost its test programs, the self-check lost its fixtures. The export and
the installer's builder run this on the finished copy and stop on what it finds:

* a file that was taken out while a program or a settings file in the copy still names it. A path in a comment, a
  docstring or a guide opens nothing and does not count. What may be named without being there has a line in HARMLESS
  with the reason; anything else has to ship, or must no longer be named;
* a compiled manual cache that no longer fits the manuals: the app would refuse it and work every manual out again;
* a module map that no longer fits the sources, which the installer's builder refuses after it has built the interface;
* a file of the first-run base pack that no longer has the checksum its list gives.

    python scripts/public_copy_check.py FOLDER            the names of the files taken out come on stdin, NUL between them
    python scripts/public_copy_check.py --manuals FOLDER  only the manual cache
"""
from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import sys

# (which file is missing, who names it, why nothing breaks). Both patterns match a whole path.
HARMLESS = tuple((re.compile(gone), re.compile(reader), why) for gone, reader, why in (
    (r'tests/conftest\.py', r'src/grant_agent/proofs_judge_local\.py',
     'a made-up edit inside a planted example of a gamed check; no file is opened'),
    (r'.*', r'config/(neyvia\.modules|proofs/test-inventory|proofs-d-scope)\.json|config/proofs-a/.*',
     'a list of what the source holds or of where each check once came from; nothing opens the files'),
    (r'.*', r'scripts/(?!(run_web|run_neyvia|run_grant|launch_|nx_|apply_proof|gate|build_|cl_compile|prepare_|stage_evolver|generate_|verify_proofs|'
            r'proofs|p22_)).*',
     'a script for the makers, which works with records, tests or computers that only they have, or lists what stays out'),
    (r'tests/(?!fixtures/fake_).*|(plans|docs)/.*|scripts/evidence/.*|scripts/learn_walk\.mjs|bench/.*', r'manuals/.*|config/(proofs/.*|inception_[^/]*\.json|fixcl_manual_cache\.json)',
     'says where a lesson, a claim or a check came from'),
    (r'tests/.*', r'src/grant_agent/(harness_comparison|proofs_d_runtime_auth)\.py', 'names a test of the makers, or work for their own comparison script'),
    (r'docs/(?!standard/\d).*', r'(src|scripts|web|apps)/.*|config/(?!release_files\.json).*',
     "a page for reading, or a file of that name in a person's own project; pages the app opens are in config/release_files.json"),
    (r'web/dist/.*', r'scripts/prepare_backend_bundle\.mjs|src/grant_agent/mission_control_release\.py|src-tauri/src/pc_service\.rs',
     'the built interface: npm run frontend:build makes it, and the installer stops when it is not there'),
    (r'docs/manuals/notes\.md', r'src-tauri/src/service_stop\.rs', 'a made-up file in a test of what deleting the data leaves alone'),
    (r'(AGENTS|MEMORY)\.md|vercel\.json|\.claude/.*', r'.*', "the file of that name in a person's own project"),
    (r'(.*/)?\.neyvia/.*', r'.*', 'what a running Neyvia writes for itself'),
    (r'config/[a-z]+_intent/.*|manuals/(cl/)?working-with-.*|src/grant_agent/evolver_[a-z]+_intent\.py|'
     r'tools/laya/(capabilities/personal\.json|memory-seed\.sqlite|corpora/.*)', r'.*',
     "one person's own words and habits; whoever reads them goes on without"),
    (r'config/evolver/[a-z]+_intent\.panels\.json', r'src/grant_agent/neyvia_evolver\.py',
     "one person's own test cases; Improve looks first whether they are there, and says to choose another recipe"),
    (r'config/proofs/fixtures/image-gameart/.*', r'src/grant_agent/.*|config/proofs/image-gameart\.json',
     'pictures from a game mod that nobody cleared for publishing; only their own check uses them'),
    (r'\.github/workflows/.*', r'src/grant_agent/(mission_control_release|system_audit)\.py',
     "the makers' release review, which says which workflow a checkout does not have"),
    (r'proof/idea-atlas/games/.*', r'src/grant_agent/(stance_watch\.py|options_engine/atlas_data/playables\.json)',
     'demo games; the shelf offers one only where its file is'),
    (r'scripts/evidence/(C2|browser-context)[^/]*\.json', r'src/grant_agent/(browser_obscura|laya_glance_gate)\.py|scripts/(nx_|p22_).*',
     'the record of the browser engine built on one PC; without it Neyvia says it has no engine of its own'),
    (r'bench/atlas-search\.json|scripts/evidence/apply-update/apply-runs\.jsonl|config/inception_[^/]*\.json',
     r'src/grant_agent/(options_engine/atlas_search|neyvia_apply|neyvia_inception)\.py',
     'measurements and recorded journeys of the makers; the app reads or adds to them only where they are'),
))
READ = {'.py', '.mjs', '.cjs', '.js', '.jsx', '.ts', '.tsx', '.rs', '.swift', '.toml', '.yml', '.json', '.ps1', '.sh', '.html'}
WORD = re.compile(r'[\w.@+\-/\\]+')


def words(text: str, names: set[str]) -> set[str]:
    """Everything in the text that looks like a path and ends in one of these file names, with plain slashes."""
    found = set()
    for word in WORD.findall(text):
        word = re.sub(r'/+', '/', word.replace('\\', '/')).rstrip('.')
        if '.' in word and word.rpartition('/')[2] in names:
            found.add(word)
    return found


def opened(path: str, text: str) -> str:
    """The part of a file that can open something: no comments and no docstrings."""
    if path.endswith('.py'):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return text
        said = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
        return '\n'.join(node.value for node in ast.walk(tree)
                         if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in said)
    if path.endswith(('.toml', '.yml', '.ps1', '.sh')):
        return re.sub(r'(?m)(^|\s)#.*$', ' ', text)
    if path.endswith('.json'):
        return text
    return re.sub(r'(?m)(^|\s)//.*$', ' ', re.sub(r'(?s)/\*.*?\*/', ' ', text))


def missing(folder: Path, gone: dict[str, str]) -> list[str]:
    """One line for each file in ``gone`` ({path: why it was taken out}) that something in ``folder`` still names."""
    here = [file.relative_to(folder).as_posix() for file in folder.rglob('*') if file.is_file()]
    folders = {posixpath.dirname(path) for path in here}
    owners = defaultdict(list)
    for path in [*here, *gone]:
        owners[posixpath.basename(path)].append(path)
    names = {posixpath.basename(path) for path in gone}

    def meant(word: str, reader: str) -> str | None:
        """The missing file this word stands for, or None: a file that is here, or a name too common to say."""
        full = posixpath.normpath(posixpath.join(posixpath.dirname(reader), word))
        if full in gone:
            return full
        word = re.sub(r'^(?:\.{0,2}/)+', '', word)
        fits = [path for path in owners[posixpath.basename(word)] if path == word or path.endswith('/' + word) or word.endswith('/' + path)]
        if len(fits) != 1 or fits[0] not in gone:
            return None
        # Part of a path means this file only when the app has that folder; proof/ and plans/ hold hundreds of report.json.
        return fits[0] if word.endswith(fits[0]) or posixpath.dirname(fits[0]) in folders else None

    found = defaultdict(set)
    for path in here:
        if PurePosixPath(path).suffix not in READ or path.startswith('docs/'):
            continue
        data = (folder / path).read_bytes()
        if b'\0' in data[:8192]:
            continue
        text = data.decode('utf-8', errors='replace')
        if any(meant(word, path) for word in words(text, names)):  # reading a program properly takes longer, so only then
            for name in {meant(word, path) for word in words(opened(path, text), names)} - {None}:
                if not any(out.fullmatch(name) and reader.fullmatch(path) for out, reader, _ in HARMLESS):
                    found[name].add(path)
    return [f'{name} was left out ({gone[name]}), but this names it: {", ".join(sorted(readers)[:3])}'
            + (f' and {len(readers) - 3} more' if len(readers) > 3 else '') for name, readers in sorted(found.items())]


def stale_manuals(read: Callable[[str], bytes | None]) -> list[str]:
    """The files the compiled manual cache was not made from; ``read`` gives a file's bytes as a checkout has them.
    neyvia_manuals.py refuses the whole cache over one file of the compiler, and one manual over its own two files."""
    raw = read('config/fixcl_manual_cache.json')
    if raw is None:
        return [] if read('config/neyvia_manuals.json') is None else ['config/fixcl_manual_cache.json is missing']
    cache = json.loads(raw)
    made_from = {**cache['compiler'], 'config/neyvia_manuals.json': cache['indexSourceSha256']}
    for row in cache['manuals'].values():
        made_from |= {row['source']: row['sourceSha256'], row['artifact']: row['artifactSha256']}
    with ThreadPoolExecutor(max_workers=8) as readers:
        now = dict(zip(made_from, readers.map(read, made_from)))
    return sorted(name for name, digest in made_from.items() if now[name] is None or hashlib.sha256(now[name]).hexdigest() != digest)


def manual_problem(read: Callable[[str], bytes | None]) -> str | None:
    stale = stale_manuals(read)
    if not stale:
        return None
    return (f'the compiled manuals are out of date ({", ".join(stale[:5])}{f" and {len(stale) - 5} more" if len(stale) > 5 else ""}), so every '
            'agent would wait while they are worked out again. Run python scripts/cl_compile_manuals.py, then python '
            'scripts/build_fixcl_manual_cache.py, and commit what they write')


def map_problem(repo: Path, revision: str) -> str | None:
    """What scripts/prepare_backend_bundle.mjs would refuse later about the module map of this commit: a file it lists
    that is gone, or a source that changed since the map was made."""
    raw = commit_reader(repo, revision)('config/neyvia.modules.json')
    if raw is None:
        return None
    registry = json.loads(raw)
    rows = subprocess.run(['git', 'ls-tree', '-r', '-z', revision], cwd=repo, check=True, capture_output=True).stdout.decode().split('\0')
    here = {path: meta.split()[2] for meta, path in (row.split('\t', 1) for row in rows if row)}
    hashes = registry.get('sourceHashes', {})
    old = {name for name in [*registry['ownedFiles'], *hashes] if name not in here}
    there = [name for name in hashes if name in here]
    # One Git for all of them: starting one for each of 4,000 files takes minutes on Windows.
    out = subprocess.run(['git', 'cat-file', '--batch'], cwd=repo, check=True, capture_output=True,
                         input=''.join(here[name] + '\n' for name in there).encode()).stdout
    at = 0
    for name in there:
        end = out.index(b'\n', at)
        size = int(out[at:end].split()[2])
        data, at = out[end + 1:end + 1 + size], end + size + 2
        try:
            data = data.decode('utf-8').replace('\r\n', '\n').encode('utf-8')
        except UnicodeDecodeError:
            pass
        if hashlib.sha256(data).hexdigest() != hashes[name]:
            old.add(name)
    if not old:
        return None
    some = sorted(old)
    return (f'the module map is out of date ({", ".join(some[:5])}{f" and {len(some) - 5} more" if len(some) > 5 else ""}), so the '
            'installer could not be built from the copy. Run python scripts/generate_module_map.py, and commit what it writes')


def base_pack(folder: Path) -> list[str]:
    """Files of the first-run base pack that are not what its list says, so setup would end with an error."""
    wrong = []
    for manifest in sorted((folder / 'config' / 'base_pack').glob('*.json')):
        for row in json.loads(manifest.read_text(encoding='utf-8')).get('files', []):
            file = manifest.parent / row['url']
            if '://' not in row['url'] and (not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != row['sha256']):
                wrong.append(f'{file.relative_to(folder).as_posix()} is missing or changed, but {manifest.name} lists it for first-run setup')
    return wrong


def file_reader(folder: Path) -> Callable[[str], bytes | None]:
    return lambda name: (folder / name).read_bytes() if (folder / name).is_file() else None


def commit_reader(repo: Path, revision: str) -> Callable[[str], bytes | None]:
    """The files of a commit, with the line endings a checkout gives them."""
    def read(name: str) -> bytes | None:
        found = subprocess.run(['git', 'cat-file', '--filters', f'{revision}:{name}'], cwd=repo, capture_output=True)
        return None if found.returncode else found.stdout
    return read


def windows_ends(repo: Path, paths: list[str]) -> set[str]:
    """The files .gitattributes gives Windows line endings. The app compares a few of them byte for byte, so a copy made
    from Git's own store has to hold what a checkout would."""
    answer = subprocess.run(['git', 'check-attr', '-z', '--stdin', 'eol'], cwd=repo, check=True, capture_output=True,
                            input='\0'.join(paths).encode()).stdout.decode().split('\0')
    return {path for path, value in zip(answer[::3], answer[2::3]) if value == 'crlf'}


def refuse(folder: Path, gone: dict[str, str], old_manuals: bool = False) -> None:
    """Stop when the copy is not whole. ``old_manuals``: a trial build may carry compiled manuals that are out of date."""
    found = [*missing(folder, gone), *base_pack(folder)]
    if not old_manuals and (folder / 'config' / 'fixcl_manual_cache.json').is_file():
        found += [row for row in [manual_problem(file_reader(folder))] if row]
    if found:
        raise ValueError(f'Do not publish {folder}: parts of it would not work.\n  ' + '\n  '.join(found)
                         + '\nA file that was left out has to ship, or HARMLESS in scripts/public_copy_check.py says why nothing breaks.')


if __name__ == '__main__':
    only_manuals = sys.argv[1] == '--manuals'
    root = Path(sys.argv[-1]).resolve()
    if only_manuals:
        problem = manual_problem(file_reader(root))
        raise SystemExit(f'In {root}, {problem}.' if problem else 0)
    try:
        refuse(root, {name: 'private' for name in sys.stdin.read().split('\0') if name})
    except ValueError as error:
        raise SystemExit(str(error))
