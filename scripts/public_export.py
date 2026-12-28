"""Export a pinned release file tree, never its private Git history.

The receipt lives outside the output tree and records every omission, rewritten
file and output hash. Existing output directories must be empty.

This script is part of every public copy, so it names nobody: the owner's own names (accounts, computers, networks,
projects) are listed in config/paul_intent/identifiers.json, which stays private. Without that list nothing is
exported. A copy this script made carries PUBLIC_COPY.json instead, so anyone can build from it. The finished
copy is read back from disk, and the export stops when anything private is still in it.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import threading
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_copy_check  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
IDENTIFIERS = 'config/paul_intent/identifiers.json'  # the owner's names; private() keeps this folder out of every copy
PUBLIC_COPY = 'PUBLIC_COPY.json'  # only a copy made here has it: the owner's names have already left
ROOT_FILES = {'.gitattributes', '.gitignore', 'LICENSE', 'README.md', 'MODULES.md',
              'THIRD_PARTY_NOTICES.md', 'package.json', 'package-lock.json',
              '.github/workflows/publish-mac-app.yml',
              'pyproject.toml', 'uv.lock', 'vite.config.mjs',
              '.github/workflows/publish-desktop-release.yml',
              '.github/workflows/check-windows-program.yml', PUBLIC_COPY}
ROOT_DIRS = {'src', 'web', 'manuals', 'config', 'scripts', 'plugins', 'tools',
             'src-tauri', 'docs', 'apps', 'native', 'packages', 'rust', 'sdk',
             'specs', 'templates', 'third_party', 'modules', '.claude-plugin', '.codex'}
# Outside those folders: what the app and its checks of itself read (a release and the installer carry the same files),
# and the tests the release workflow runs.
_LISTED = ROOT / 'config/release_files.json'
_LISTS = json.loads(_LISTED.read_text(encoding='utf-8')) if _LISTED.is_file() else {'files': {}, 'proofFiles': {}}
ROOT_FILES |= {*_LISTS['files'], *_LISTS['proofFiles']}
ROOT_FILES |= {'tests/test_dependency_inventory.py', 'tests/test_updater_contract.py'}
PRIVATE_PARTS = {'proof', 'evidence', '.neyvia', '.agent_control', 'plans',
                 '.ui-memory', 'node_modules', '__pycache__', '.venv', 'target',
                 'screenshots', 'transcripts', 'sessions', 'corpora'}
# Files of a kind that stays private, read by a person and let through as they are: path and Git's number for exactly these
# bytes. After any change the export stops until somebody has read the new version and written its number here.
REVIEWED = {
    'tools/laya/corpora/README.md': '75330480aabd882607d30d09b6e077ac9d5447a3',
    'tools/laya/corpora/cl_route.jsonl': 'b0c34fe9519592122e51c2314bf7c8100bbea0c4',
    'tools/laya/corpora/page_done.jsonl': '557459e0817c4ae6d26d9b2cf4cef131502fca22',
    'tools/laya/corpora/taste_triage.jsonl': '02cc6d2f7ee6ff410642f1e70d5c6084de35f472',
}
PERSONAL = 'working-with-paul'  # the owner's own manual; src/grant_agent/paul_manual.py reads it only where it exists
BROKER = 'config/neyvia_secret_broker.json'  # the vault's rules; the accounts somebody connected are taken out of it
# docs/ is mostly dated work notes, so a page ships only when it is named here: the guides README links to, what those
# link to, and the pages the product itself points at. Of docs/manuals only the ones written there: the others are
# generated from manuals/cl, which ships, or report on one benchmark.
PUBLIC_DOCS = ('docs/standard/', 'docs/skills/vendor/', 'docs/brand/neyvia-', 'docs/design/details-library.md',
               'docs/NEYVIA_GUIDE.md', 'docs/NEYVIA_OPERATOR_GUIDE.md', 'docs/NEYVIA_NATIVE_RUNTIME.md',
               'docs/LIVE_UI_DEVELOPMENT.md', 'docs/BUILDING_APPS_AND_MODS.md',
               'docs/NEYVIA_BRAND.md', 'docs/CLAUDE_CODE_COMPLIANCE.md', 'docs/THREAT_MODEL.md',
               'docs/AUTOMATION_LOCALHOST_API.md', 'docs/DICTATION_SETUP.md', 'docs/LAYA_SETUP.md', 'docs/model-aware-compaction.md',
               *(f'docs/manuals/{name}.md' for name in ('browser-side-pane', 'browser-ui', 'mcp', 'remote-ui', 'sidebar-cleanup')))
# Pictures, recordings and office files can show anything, so they ship only from folders whose files were looked at.
CAPTURES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.heic', '.avif', '.tif', '.tiff', '.bmp', '.pdf', '.docx', '.pptx', '.xlsx',
            '.doc', '.ppt', '.xls', '.odt', '.ods', '.odp', '.rtf', '.mp4', '.m4v', '.webm', '.mov', '.mkv', '.avi', '.wmv',
            '.wav', '.mp3', '.m4a', '.aac', '.opus', '.ogg', '.flac'}
UNREVIEWED = 'unreviewed screenshot or captured document/media'
REVIEWED_CAPTURES = ('web/', 'src-tauri/icons/', 'apps/', 'templates/', 'config/base_pack/', 'config/reference_documents/')
# Scripts that only work on the owner's own machines: their disks, their NAS, their chats, their private releases. And the
# notes beside them (A3B-README.md), which report one piece of work with files that stay here.
OWNER_SCRIPTS = re.compile(r"""^scripts/(?:_[^/]*\.py|disk_clean\.ps1|disk_guard\.py|disk_report2\.py|rc_scan\.ps1|scan_d_queue\.ps1
    # LAYA's training, measuring and evidence runs, and old one-off probes: they read work folders of one PC.
    |laya_(?:train_[^/]*|review_[^/]*|measure(?:_neural)?|label_workers|instant_session|author_contracts|calibrate
        |edit_route_head|regression_gate|round2|run_contracts|video_(?:draft|proof|taste_check))\.py|laya3d_regression\.py
    |video_author_mods\.py|core_ui_fix_proof\.py|core_gate_seam_proof\.py|c10_runtime\.py|c13i_laya\.py|seal_c2b\.py
    |c2(?!b_laya_service)[^/]*laya[^/]*|fixcl4_[^/]*|fixcl7_regenerate\.py
    # These load, run or describe the ones above.
    |c2b_corpus_align\.py|c2_browser_benchmark\.cjs|C2b?-README\.md|fixcl7_cache_receipt\.py|seal_fixcl7\.py
    # These start from the makers' tests and records, which stay out, so nobody else can start them.
    |(?:catch_up|chat_story|history_read_recovery|learn_walk|story_account|summary_usefulness|task_history)_service\.py
    |ui_polish_fixture\.py|learn_(?:rig|walk)\.mjs
    |verify_(?:mobile_navigation|phone_entry|phone_install|sidebar_background|task_history|history_read_recovery)\.mjs
    |c10_tools(?:_mcp|_manual|_checkpoint)?\.py|verify_follow_[^/]*\.py|verify_t16_(?:contract|luna)\.py|collect_t16_evidence\.py
    |cl11_(?:verify_evidence|projection_review)\.py|c2h_admit_engine\.py|rx_admit_engine\.py|rx_browser_manual\.py|verify_c4_host\.py
    |push_neyvia_[^/]*_ssh\.py|pull_neyvia_wip_ssh\.py|publish_nas_candidate[^/]*\.py|verify-release-environment\.mjs
    |publish_addons\.py|nov20_manuals\.py|lock_addon_runtimes\.py|opencode_options_gate_audit\.py|learn_replay\.py
    |import_efficiency_history\.py
    # These have work folders and programs of one PC written into them.
    |video_kronos_turntable\.py|video_recapture\.py|c13h_jevbench\.py|laya_default_proof\.py|capture_neyvia_session_ui\.ps1
    |configure_nas_provider_auth_broker\.py|nas_finish_cliproxyapi\.py|nas_grok_open_surfaces_discovery\.py
    |nas_managed_cli_phase_a_install\.py|nas_seed_cliproxy_from_codex_oauth\.py|neyvia_phase_c_live_proofs\.py
    |phase_c_live_login_retry\.mjs|phase_c_ui_mode_switch_proof\.mjs|prepare_release_environment\.py
    |regrade_harness_comparison\.py|run_live_harness_comparison\.py|run_live_native_harness_proof\.py
    |run_nas_runtime_doctor_ssh\.py|verify_nas_provider_cli_spawns\.py|verify_nas_ssh_prompt\.ps1
    |verify_neyvia_candidate_nas\.py|verify-project-downloads-http\.mjs|[^/]*-README\.md)$""", re.X)
# A real key is long and exactly shaped; a made-up one in an example is not.
SECRETS = (('a private key', rb'-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----(?:\\r|\\n|\s)*[A-Za-z0-9+/=]{48}'),
           ('an Anthropic key', rb'\bsk-ant-[a-z]+\d\d-[\w-]{40}'), ('an OpenAI key', rb'\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20}T3BlbkFJ'),
           ('a GitHub token', rb'\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{60})'), ('an AWS key', rb'\bAKIA[0-9A-Z]{16}\b'),
           ('a Google key', rb'\bAIza[\w-]{35}\b'), ('a Slack token', rb'\bxox[abprs]-\d{8,}-[\w-]{10,}'),
           ('a Hugging Face token', rb'\bhf_[A-Za-z0-9]{34}\b'), ('an npm token', rb'\bnpm_[A-Za-z0-9]{36}\b'),
           ('an OpenRouter key', rb'\bsk-or-v1-[0-9a-f]{64}\b'), ('a Tailscale key', rb'\btskey-[a-z]+-\w{10,}-\w{20,}'),
           # The key that signs updates, as minisign writes it and as Tauri packs it into one line.
           ('an update signing key', rb'encrypted secret key(?:\\r|\\n|\s)+RWRT[A-Za-z0-9+/=]{40}|IGVuY3J5cHRlZCBzZWNyZXQga2V5[A-Za-z0-9+/=]{40}'))
# Tailscale gives every computer a name under one tailnet and an address in 100.64.0.0/10. File names spell an address with
# _ or - between its numbers. Nobody owns the network itself, its first and last addresses and the made-up ones in examples; with
# 192.0.2.10 in their place the pairing page would tell people to type an address Neyvia refuses.
TAILNET_HOST = r'(?i)\b(?:[a-z0-9-]+\.)*tail[0-9a-f]{5,8}\.ts\.net\b'
TAILNET_ADDRESS = (r'(?<!\d)(?<!\d\.)(?!(?:100\.64\.0\.0/10|100\.64\.0\.1|100\.64\.1\.2|100\.127\.255\.254|100\.101\.102\.103)(?!\d))'
                   r'100([._-])(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\1\d{1,3}\1\d{1,3}(?!\d)')
# Codex names a chat's folder after its day and the first words said in it: .../Codex/2026-01-31/my-project. Three
# words or more are taken for such a sentence; shorter names stand in made-up examples. Claude Code writes - for each /.
CHAT_FOLDER = r'(?i)(\bCodex(?:[\\/]+|-|%5C|%2F)\d{4}-\d\d-\d\d(?:[\\/]+|-|%5C|%2F))[a-z0-9]+(?:-[a-z0-9]+){2,}'
# Account names that say nothing about anybody: examples, build machines and shared folders.
COMMON_ACCOUNTS = {'user', 'users', 'example', 'you', 'me', 'dev', 'proof', 'someone', 'shared', 'public', 'root', 'admin',
                   'administrator', 'runner', 'runneradmin', 'systemprofile', 'home', 'test', 'build'}


# The add-on lists people's copies need: the download button reads them. Any other add-on stays private until added here.
PUBLIC_ADD_ONS = ('config/addon_components/dictation/manifest.json', 'config/addon_components/laya-weights/manifest.json')


def private(path: str) -> str | None:
    """Why a file belongs to this PC's owner, or None. The one list: the public source tree and the installer's backend
    (scripts/prepare_backend_bundle.mjs) both leave these files out."""
    p = PurePosixPath(path)
    lower = path.lower()
    if re.search(r'\.(key|pem|p8|p12|pfx|ppk|jks|keystore|kdbx|ovpn|mobileprovision)$', lower):
        return 'protected credential/key storage'
    if {part.lower() for part in p.parts} & PRIVATE_PARTS or PERSONAL in lower:
        return 'private records/profile or generated runtime state'
    if re.search(r'\.sqlite[^/]*$|\.(jsonl|db|pyc|pyo|zip|tar|tgz|gz|7z|log|har)$', lower):
        return 'database, transcript, archive or run log'
    if lower.startswith(('config/paul_intent/', 'config/evolver/paul_intent.')) or re.search(r'/personal[./]', lower):
        return 'personal intent/profile data'
    if lower.startswith(('docs/research/', 'docs/verification/', 'docs/standard/examples/today/')):
        return 'recorded private research or run observations'
    if re.search(r'(^|/)(auth\.json|credentials[^/]*|\.env(?!\.example)|id_rsa|id_ed25519)', lower):
        return 'saved credentials'
    if re.search(r'^scripts/[^/]*(c14|paul_)|/evolver_paul_intent\.py$', lower):
        return 'private intent benchmark helper'
    if OWNER_SCRIPTS.search(path) or lower.startswith(('specs/deferred/', 'apps/journey-proof-notes-')):
        return "works only on the owner's machines, or a leftover of one piece of work"
    if lower == 'config/inception_journeys.json':
        return 'recorded private research or run observations'
    if lower.startswith('config/addon_components/') and lower not in PUBLIC_ADD_ONS:
        return 'an add-on whose download has not been made public'
    if '.egg-info/' in lower or lower == 'src-tauri/2':
        return 'left over from a build'
    return None


def unreviewed(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in CAPTURES and not path.lower().startswith(REVIEWED_CAPTURES)


def reviewed(path: str, data: bytes) -> bool:
    return REVIEWED.get(path) == hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def exclusion(path: str) -> str | None:
    """Why a tracked file is not part of the public source tree, or None."""
    p = PurePosixPath(path)
    lower = path.lower()
    if p.parts[0] not in ROOT_DIRS and path not in ROOT_FILES:
        return 'outside release roots'
    if p.parts[0] == '.codex' and not lower.startswith('.codex/skills/'):
        return 'local agent configuration'
    if lower.startswith('web/dist/'):
        return 'built interface: every start and every build makes it from web/src'
    if unreviewed(path):
        return UNREVIEWED
    if p.parts[0] == 'docs' and not path.startswith(PUBLIC_DOCS):
        return 'internal work note'
    return private(path)


def owner_names(root: Path | None = None) -> list[tuple[str, str, str | None]]:
    """(what it is, pattern, what stands there instead) for every name only the owner uses. Empty in a public copy, which
    has none left; without the list or that mark nobody can say what is private, so nothing may ship."""
    root = root or ROOT
    if (root / IDENTIFIERS).is_file():
        rows = json.loads((root / IDENTIFIERS).read_text(encoding='utf-8'))['names']
        if not rows:
            raise ValueError(f'{IDENTIFIERS} lists no names, so nothing was exported.')
        return [(row['what'], row['pattern'], row.get('with')) for row in rows]
    if (root / PUBLIC_COPY).is_file():
        return []
    raise ValueError(f"The list of the owner's private names is missing ({IDENTIFIERS}), so nothing was exported: the copy "
                     'would have carried them. Put the file back, or work from a public copy of Neyvia.')


def scrub_json(value):
    """Remove the excluded profile's catalog/cache entries, including projections."""
    if isinstance(value, dict):
        if PERSONAL in (value.get('labels') or ()) and 'bias' in value:  # a trained head: its numbers stay in step with its labels
            keep = [i for i, label in enumerate(value['labels']) if label != PERSONAL]
            value = {**value, 'labels': [value['labels'][i] for i in keep], 'bias': [value['bias'][i] for i in keep],
                     'weights': {token: [row[i] for i in keep] for token, row in value['weights'].items()}}
        return {k: scrub_json(v) for k, v in value.items()
                if PERSONAL not in k and k != 'paul_intent'
                and not (isinstance(v, str) and PERSONAL in v)}
    if isinstance(value, list):
        return [scrub_json(v) for v in value
                if not (isinstance(v, dict) and any(PERSONAL in str(v.get(k) or '') for k in ('id', 'label')))
                and not (isinstance(v, str) and PERSONAL in v)]
    return value


def json_as_it_was(value, was: str) -> str:
    """``value`` written the way the text it came from was written, so that its generator finds its own file again."""
    ends, before = '\r\n' if '\r\n' in was else '\n', was.replace('\r\n', '\n')
    ascii_only = was.isascii()
    if '\n' not in before.rstrip('\n') and json.dumps(json.loads(was), separators=(',', ':'), ensure_ascii=ascii_only) == before.rstrip('\n'):
        return json.dumps(value, separators=(',', ':'), ensure_ascii=ascii_only) + ends
    return (json.dumps(value, indent=2, ensure_ascii=ascii_only) + '\n').replace('\n', ends)


def without_personal(line: str) -> str:
    """A line of a generated page without the owner's manual: one link leaves a list of links, a line about it leaves whole."""
    if PERSONAL not in line:
        return line
    listed = re.fullmatch(r'(- \*\*[^*]+:\*\* )(\[[^\]]*\]\([^)]*\)(?:, \[[^\]]*\]\([^)]*\))*)(\.\s*)', line)
    if not listed:
        return ''
    return listed[1] + ', '.join(link for link in re.findall(r'\[[^\]]*\]\([^)]*\)', listed[2]) if PERSONAL not in link) + listed[3]


def scrub_broker(value):
    """The vault's rules without what somebody connected to it: a new installation starts with no account."""
    if isinstance(value, dict):
        return {k: [] if k in ('accounts', 'handles', 'destinations') else scrub_broker(v) for k, v in value.items()}
    return value


def public_bytes(path: str, data: bytes, names: list | None = None) -> bytes:
    if b'\0' in data[:8192]:
        return data
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return data
    mark, text = text[:1] if text[:1] == '\ufeff' else '', text.removeprefix('\ufeff')  # Windows PowerShell needs the mark
    if path.endswith('.json') and PERSONAL in text:
        text = json_as_it_was(scrub_json(json.loads(text)), text)
    elif path.endswith('.md') and PERSONAL in text:  # the generated lists: skill pages and MODULES.md
        text = ''.join(map(without_personal, text.splitlines(keepends=True)))
    if path == BROKER and scrub_broker(json.loads(text)) != json.loads(text):
        text = json_as_it_was(scrub_broker(json.loads(text)), text)
    # Public examples/defaults retain their structure without the owner's identity.
    for _, pattern, instead in owner_names() if names is None else names:
        if instead is not None:
            text = re.sub(pattern, instead, text)
    text = re.sub(TAILNET_HOST, 'example.invalid', text)
    text = re.sub(CHAT_FOLDER, r'\1my-project', text)
    if path == '.gitignore':  # the public tree leaves the built interface out; a tracked one would block every pull
        text = text.rstrip('\n') + '\n\n# The interface, built on this PC by every start\n/web/dist/\n'
    text = re.sub(TAILNET_ADDRESS, r'192\g<1>0\g<1>2\g<1>10', text)
    return (mark + text).encode('utf-8')


def builder_home() -> list[tuple[str, str, None]]:
    """The home folder of whoever builds: compilers write it into programs, where nothing can rewrite it."""
    homes = {str(Path.home())}
    if os.name != 'nt':
        import pwd
        with contextlib.suppress(KeyError):  # a container may run under an account that has no entry
            homes.add(pwd.getpwuid(os.getuid()).pw_dir)
    rows = [[part for part in re.split(r'[\\/]+', home) if part and not part.endswith(':')] for home in homes]
    return [("the builder's home folder", r'(?i)[\\/]+' + r'[\\/]+'.join(map(re.escape, row)) + r'(?![\w-])', None)
            for row in rows if len(row) > 1 and row[-1].lower() not in COMMON_ACCOUNTS]


def views(data: bytes):
    """Every way private text can sit in a file: plain, two bytes wide as in Windows programs, or packed as in office files."""
    yield data
    if b'\0' in data:
        yield data.replace(b'\0', b'')
    if data[:4] == b'PK\3\4':
        with zipfile.ZipFile(io.BytesIO(data)) as pack:
            for name in pack.namelist():
                yield name.encode()
                yield from views(pack.read(name))


def leaks(folder: Path, names: list) -> list[str]:
    """What is still private in a finished copy, read back from disk: "file: what it is", never the text itself."""
    rules = [(what, re.compile(pattern.encode())) for what, pattern, _ in
             [*names, *builder_home(), ('a tailnet name', TAILNET_HOST, None), ('a tailnet address', TAILNET_ADDRESS, None),
              ("a folder named after a chat", CHAT_FOLDER, None)]]
    rules += [(what, re.compile(pattern)) for what, pattern in SECRETS]

    def read(file):
        path = file.relative_to(folder).as_posix()
        content = os.fsencode(os.readlink(file)) if file.is_symlink() else file.read_bytes()
        why = None if reviewed(path, content) else private(path)
        found = {what for what, rule in rules if rule.search(path.encode())}
        try:
            for view in views(content):
                found |= {what for what, rule in rules if rule.search(view)}
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError):  # damaged, or locked with a password
            found.add('a packed file that cannot be looked into')
        return [f'{path}: {what}' for what in [*([why] if why else []), *sorted(found)]]
    with ThreadPoolExecutor(max_workers=8) as pool:
        return sorted(row for rows in pool.map(read, [p for p in folder.rglob('*') if p.is_file() or p.is_symlink()]) for row in rows)


def refuse_leaks(folder: Path, names: list) -> None:
    found = leaks(folder, names)
    if found:
        raise ValueError(f'Do not publish {folder}: {len(found)} private thing(s) are still in it.\n  ' + '\n  '.join(found[:40])
                         + ('\n  ...' if len(found) > 40 else ''))


def mark_public(folder: Path) -> str:
    """Lets the copy build and export itself again: it has no private list, and needs none."""
    (folder / PUBLIC_COPY).write_bytes((json.dumps({
        'schema': 'neyvia.public-copy.v1',
        'about': "Made by scripts/public_export.py: the owner's private files and names were taken out of this copy."}, indent=2) + '\n').encode('utf-8'))
    return PUBLIC_COPY


def without_links(text: str, gone: set[str]) -> str:
    """A generated module page without its links to files and modules that are not in this copy."""
    def line(match):
        keep = [link for link in re.findall(r'\[[^\]]*\]\([^)]*\)', match[2]) if link[link.index('](') + 2:-1] not in gone]
        return match[1] + (', '.join(keep) or 'None statically declared') + '.'
    return re.sub(r'(?m)^(- \*\*(?:Dependencies|Files):\*\* )(\[.*)\.$', line, text)


def settle(folder: Path) -> tuple[list[str], list[str]]:
    """The generated records that describe the other files, made true again for a folder the private files left:
    the module map names only files and modules a person gets, and the compiled manual cache stays usable. Returns what
    changed and what left with the last file of its module."""
    changed, dropped = [], []
    def digest(file: Path) -> str:
        return hashlib.sha256(file.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
    def write_json(file: Path, data) -> None:
        file.write_bytes(json_as_it_was(data, file.read_bytes().decode('utf-8')).encode('utf-8'))
        changed.append(file.relative_to(folder).as_posix())
    registry, cache, index = (folder / 'config' / name for name in ('neyvia.modules.json', 'fixcl_manual_cache.json', 'neyvia_manuals.json'))
    if registry.is_file():
        data = json.loads(registry.read_text(encoding='utf-8'))
        data['ownedFiles'] = [name for name in data['ownedFiles'] if not exclusion(name)]
        data['sourceHashes'] = {name: value for name, value in data['sourceHashes'].items() if not exclusion(name)}
        for hashes in (data['sourceHashes'], data.get('configurationHashes', {}), data.get('generatorSources', {})):
            for name in hashes:
                if (folder / name).is_file():
                    hashes[name] = digest(folder / name)
        pages, kept, away = {}, [], set()  # a page is shared by modules whose names differ only in case
        for row in data['modules']:
            pages.setdefault(row['id'].casefold(), row['id'])
            (away.add(row['id']) if row['files'] and all(exclusion(name) for name in row['files']) else kept.append(row))
        links = {f'../{pages[name.casefold()]}/README.md' for name in away}
        edit = set()
        for row in kept:
            gone = {name for name in row['files'] if exclusion(name)}
            if gone or away & set(row.get('dependencies', [])):
                links |= {'../../' + name for name in gone}
                row['files'] = [name for name in row['files'] if name not in gone]
                row['dependencies'] = [name for name in row['dependencies'] if name not in away]
                edit.add(pages[row['id'].casefold()])
        data['modules'] = kept
        write_json(registry, data)
        for name in sorted(edit):
            page = folder / 'modules' / name / 'README.md'
            if page.is_file():
                page.write_bytes(without_links(page.read_bytes().decode('utf-8'), links).encode('utf-8'))
                changed.append(page.relative_to(folder).as_posix())
        for name in sorted(away):
            page = folder / 'modules' / pages[name.casefold()] / 'README.md'
            if page.is_file() and not any(row['id'].casefold() == name.casefold() for row in kept):
                page.unlink()
                dropped.append(page.relative_to(folder).as_posix())
                if not any(page.parent.iterdir()):
                    page.parent.rmdir()
        overview = folder / 'MODULES.md'
        if away and overview.is_file():
            rows = overview.read_bytes().decode('utf-8').splitlines(keepends=True)
            overview.write_bytes(''.join(row for row in rows if not any(row.startswith(f'| [{name}](') for name in away)).encode('utf-8'))
            changed.append('MODULES.md')
    if cache.is_file() and index.is_file():
        data = json.loads(cache.read_text(encoding='utf-8'))
        data['indexSourceSha256'] = hashlib.sha256(index.read_bytes()).hexdigest()
        sources = {hashlib.sha256(file.read_bytes()).hexdigest() for file in (folder / 'manuals' / 'cl').glob('*.cl')}
        if sources and 'proofDeclarations' in data:  # kept by the number of the manual they came from: the owner's left
            data['proofDeclarations'] = {number: rows for number, rows in data['proofDeclarations'].items() if number in sources}
        write_json(cache, data)
    return changed, dropped


GENERATORS = ('cl_compile_manuals.py', 'generate_module_map.py', 'build_fixcl_manual_cache.py')


def refuse_drift(folder: Path) -> None:
    """Ask the generators in a finished copy whether its generated files are what they would write there: whoever gets the
    copy runs the same commands, and has nothing else to go by. What the commands leave behind is taken out again."""
    def here():
        return {path for path in folder.rglob('*')}
    before = here()
    env = {**os.environ, 'PYTHONPATH': str(folder / 'src'), 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1'}  # never this checkout's code
    wrong = []
    try:
        for name in GENERATORS:
            if not (folder / 'scripts' / name).is_file():
                continue
            try:
                done = subprocess.run([sys.executable, str(folder / 'scripts' / name), '--check'], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
            except subprocess.TimeoutExpired:
                wrong.append(f'python scripts/{name} --check: no answer after 15 minutes')
                continue
            if done.returncode:
                said = (done.stderr.strip() or done.stdout.strip() or 'it gave no reason').splitlines()[-1]
                wrong.append(f'python scripts/{name} --check: {said[:600]}')
    finally:
        for path in sorted(here() - before, key=lambda p: -len(p.parts)):
            path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()
    if wrong:
        raise ValueError(f"Do not publish {folder}: Neyvia's own check of its generated files fails in it, and would fail for everyone who "
                         'gets it.\n  ' + '\n  '.join(wrong) + '\nIf a Python package is missing, start the export with uv run python. Otherwise '
                         'scripts/public_export.py changed a generated file in a way its generator does not.')


def make_public(folder: Path, names: list | None = None) -> dict:
    """Turn a staged copy of this checkout into what any person may have, by the same rules as the export."""
    names = owner_names() if names is None else names
    removed, rewritten = [], []
    for file in [p for p in folder.rglob('*') if p.is_file()]:
        path = file.relative_to(folder).as_posix()
        if private(path) or unreviewed(path):  # the installer copies whole folders, so also what nobody committed
            file.unlink()
            removed.append(path)
            continue
        data = file.read_bytes()
        public = public_bytes(path, data, names)
        if public != data:
            file.write_bytes(public)
            rewritten.append(path)
    for parent in sorted({(folder / path).parent for path in removed}, key=lambda p: -len(p.parts)):
        while parent != folder and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    changed, dropped = settle(folder)
    mark_public(folder)
    refuse_leaks(folder, names)
    public_copy_check.refuse(folder, {**{path: private(path) or UNREVIEWED for path in removed}, **{path: 'described only files that are not in this copy' for path in dropped}},
                             os.environ.get('NEYVIA_BUNDLE_DOGFOOD') == '1')
    return {'removed': sorted([*removed, *dropped]), 'rewritten': sorted({*rewritten, *changed} - set(dropped))}


def export(commit: str, output: Path, receipt: Path, branch: str = 'neyvia31/integrate') -> dict:
    revision = subprocess.check_output(['git', 'rev-parse', '--verify', commit + '^{commit}'], cwd=ROOT).decode().strip()
    if subprocess.run(['git', 'merge-base', '--is-ancestor', revision, branch], cwd=ROOT).returncode:
        raise ValueError(f'{commit} is not on {branch}. Publish only what the release branch holds, or name another with --branch.')
    output, receipt = output.resolve(), receipt.resolve()
    if output == ROOT or output.is_relative_to(ROOT) or ROOT.is_relative_to(output):
        raise ValueError('Output must be outside the source checkout')
    if receipt.is_relative_to(output):
        raise ValueError('Receipt must be outside the publication tree')
    stale = [public_copy_check.manual_problem(public_copy_check.commit_reader(ROOT, revision)), public_copy_check.map_problem(ROOT, revision)]
    if any(stale):
        raise ValueError(f'Nothing was exported. In {commit}, ' + '. Then: '.join(row for row in stale if row) + '.')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Output is not empty; preserve it and choose a fresh folder')
    names = owner_names()
    # A private temporary index makes git ls-files independent of dirty/sparse state.
    with tempfile.TemporaryDirectory(prefix='neyvia-public-') as temp:
        env = {**os.environ, 'GIT_INDEX_FILE': str(Path(temp) / 'index')}
        subprocess.run(['git', 'read-tree', revision], cwd=ROOT, env=env, check=True)
        tracked = subprocess.check_output(['git', 'ls-files', '-s', '-z'], cwd=ROOT, env=env)
    numbers = {path.decode('utf-8'): meta.split()[1].decode() for meta, path in
               (row.split(b'\t', 1) for row in tracked.split(b'\0') if row)}
    changed = [f'{path} is now {numbers[path]}' for path, oid in REVIEWED.items() if numbers.get(path, oid) != oid]
    if changed:
        raise ValueError('Nothing was exported. These files were changed after a person read them:\n  ' + '\n  '.join(changed)
                         + '\nRead them, then write their new numbers into REVIEWED in scripts/public_export.py.')
    output.mkdir(parents=True, exist_ok=True)
    files, omitted = [], []
    selected = []
    for row in tracked.split(b'\0'):
        if not row:
            continue
        meta, rawpath = row.split(b'\t', 1)
        mode, oid, _ = meta.decode().split()
        path = rawpath.decode('utf-8')
        p = PurePosixPath(path)
        if p.is_absolute() or '..' in p.parts or '\\' in path:
            raise ValueError('Unsafe tracked path: ' + path)
        reason = None if REVIEWED.get(path) == oid else exclusion(path)
        if reason:
            omitted.append({'path': path, 'reason': reason})
        elif mode not in {'100644', '100755'}:
            raise ValueError('Review symlink/submodule before publishing: ' + path)
        else:
            selected.append((path, mode, oid))
    windows = public_copy_check.windows_ends(ROOT, [path for path, _, _ in selected])
    reader = subprocess.Popen(['git', 'cat-file', '--batch'], cwd=ROOT,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    # Keep the Git pipe fed; per-file request/response round trips are slow on Windows.
    def feed():
        try:
            for _, _, oid in selected:
                reader.stdin.write(oid.encode() + b'\n')
            reader.stdin.close()
        except BrokenPipeError:
            pass
    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    writers = ThreadPoolExecutor(max_workers=8)
    pending = []
    def write_file(dest, public, mode):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(public)
        if mode == '100755':
            dest.chmod(0o755)
    try:
        for index, (path, mode, oid) in enumerate(selected):
            header = reader.stdout.readline().split()
            if len(header) != 3 or header[1] != b'blob' or header[0].decode() != oid:
                raise ValueError('Missing blob: ' + path)
            size = int(header[2])
            data = reader.stdout.read(size)
            if len(data) != size or reader.stdout.read(1) != b'\n':
                raise ValueError('Truncated blob: ' + path)
            public = public_bytes(path, data, names)
            dest = output / path
            if path in windows:
                public = re.sub(rb'(?<!\r)\n', b'\r\n', public)
            pending.append(writers.submit(write_file, dest, public, mode))
            if len(pending) == 64:
                for job in pending:
                    job.result()
                pending.clear()
            files.append({'path': path, 'mode': mode, 'sha256': hashlib.sha256(public).hexdigest(),
                          'bytes': len(public), 'rewritten': public != data})
            if (index + 1) % 1000 == 0:
                print(f'Exported {index + 1}/{len(selected)} files', flush=True)
        for job in pending:
            job.result()
    finally:
        writers.shutdown(wait=True)
        if len(files) != len(selected):
            reader.terminate()
        feeder.join()
        reader.wait()
    changed, dropped = settle(output)
    settled = set(changed)
    omitted += [{'path': row['path'], 'reason': 'described only files that are not in this copy'} for row in files if row['path'] in set(dropped)]
    files = [row for row in files if row['path'] not in set(dropped)]
    if mark_public(output) not in {row['path'] for row in files}:
        files.append({'path': PUBLIC_COPY, 'mode': '100644'})
        settled.add(PUBLIC_COPY)
    for row in files:
        if row['path'] in settled:
            data = (output / row['path']).read_bytes()
            row.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), rewritten=True)
    refuse_leaks(output, names)  # before the receipt: a copy without one was not finished
    public_copy_check.refuse(output, {row['path']: row['reason'] for row in omitted})
    refuse_drift(output)
    result = {'schema': 'neyvia.public-export.v1', 'sourceCommit': revision,
              'files': files, 'excluded': omitted,
              'profile': 'Personal manual omitted; its reader finds no file and adds nothing.'}
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'commit': revision, 'files': len(files), 'bytes': sum(f['bytes'] for f in files),
                      'excluded': len(omitted), 'rewritten': sum(f['rewritten'] for f in files),
                      'exclusionReasons': dict(Counter(f['reason'] for f in omitted))}), flush=True)  # the check of the chats has the last word
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged', type=Path, help='make this staged copy public in place, and print what left it; every other option is ignored')
    parser.add_argument('--commit', help='Pinned commit on the release branch')
    parser.add_argument('--branch', default='neyvia31/integrate', help='Release branch the commit must be on')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args()
    if args.staged:
        # Other tracked names may come on stdin (NUL between them): the installer asks which of them are private.
        tracked = [] if sys.stdin.isatty() else sys.stdin.read().split('\0')
        try:
            names = owner_names()
            made = make_public(args.staged.resolve(), names)
        except ValueError as error:
            raise SystemExit(str(error))
        print(json.dumps({**made, 'private': [name for name in tracked if name and (private(name) or any(re.search(row[1], name) for row in names))]}))
        raise SystemExit(0)
    if not (args.commit and args.output and args.receipt):
        parser.error('--commit, --output and --receipt are needed for an export')
    try:
        export(args.commit, args.output, args.receipt, args.branch)
    except ValueError as error:
        raise SystemExit(str(error))
    if not owner_names():
        raise SystemExit(0)  # exported from a public copy: the chats on this PC are not the owner's
    # Names only catch the private files someone thought of. This reads what is about to ship against the owner's own
    # messages on this PC, and fails when one is repeated. Agents' paraphrases are not caught: read the receipt too.
    raise SystemExit(subprocess.run([sys.executable, str(ROOT / 'scripts' / 'owner_words.py'), str(args.output), '--show']).returncode)
