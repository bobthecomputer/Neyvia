"""Private, repo-wide task episodes. Worktrees share the git common-dir identity.

Public functions take ``root`` (any directory in the checkout); it defaults to cwd.
``record_episode(root, episode)`` also accepts episode fields as keyword arguments.
All writes, including FTS documents, pass through the same bounded redaction path.
Schema versions belong to this module, leaving code_map's tables/version alone.
"""
from __future__ import annotations

import ast
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import difflib
import hashlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import time
import uuid

from .search_words import indexed, pieces, quoted
from .shown_text import well_formed
from .state_recovery import database_address, in_order, use_wal


_SEARCH_DEADLINE = ContextVar('task_memory_search_deadline', default=None)

_JSON = ("decisions", "measurements", "open_items", "commits")
_TEXT = {"source_ref": 1000, "started_at": 80, "finished_at": 80, "request": 4000,
         "intent_kind": 80, "title": 300, "summary": 2000, "done_means": 2000, "branch": 300,
         "reported_outcome": 80, "verified_outcome": 80}
_SOURCES = {"neyvia-run", "claude-code", "codex", "git", "plan", "note"}
_SECRET_KEY = re.compile(r"(?:password|passwd|pwd|secret|token|api[_ -]?key|authorization|credential|private[_ -]?key|access[_ -]?key)", re.I)
# JSON kept as text inside JSON writes a quote as \" and, one level deeper, as \\\". Such a value ends at a quote behind
# the same number of backslashes; in a text that was cut off, at the end of the outer text or of the line.
_NESTED_VALUE = (r"""(?P<slashes>\\{1,31})(?P<quote>["'])[^\r\n]*?"""
                 r"""(?:(?<!\\)(?P=slashes)(?P=quote)|(?=(?<!\\)(?P=quote)|[\r\n]|\Z))""")
# Both scans start only where a word starts. Without the look-behind, a long unbroken run (a base64 image in a tool
# output) was retried from every position: 8 KB took 5.6 s, a 1 MB run about a day, holding the GIL the whole time
# (13 Nov: history capture froze the live service). Same redactions, linear time.
_ASSIGNMENT = re.compile(
    r'''(?ix)(?<![\w.-])([\w.-]*(?:password|passwd|pwd|secret|token|api[_ -]?key|authorization|credential|private[_ -]?key|access[_ -]?key)[\w.-]*(?:\\{0,31}["'])?\s*[:=]\s*)'''
    r"(?:\{[^{}]{0,2000}\}|" + _NESTED_VALUE + r'''|"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*'|[^\s,;}]+)''')  # {...}: a secret may be kept as {"value": ...} under its name
_TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]+|gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|xox[baprs]-[A-Za-z0-9-]+|glpat-[A-Za-z0-9_-]+|hf_[A-Za-z0-9]{20,}|AIza[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b")
_BEARER = re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9+/_=.-]+", re.I)
_FLAG = re.compile(r'''(?ix)(?<![\w-])(--[\w-]*(?:password|passwd|secret|token|api-key|credential)[\w-]*\s+)(?:''' + _NESTED_VALUE + r'''|"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*'|\S+)''')
_PRIVATE = re.compile(r"-----BEGIN [^-]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [^-]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
# The patterns below match only what ordinary writing never holds, so a filter that refuses or cleans what people write
# can use them too: "sk-learn", "npm_config_prefix", "Basic setup is done" and "max_tokens: 4096" are not secrets. What
# is looked for ahead has a limit, so one long unbroken run stays quick (see 13 Nov above).
KEY_SHAPE = re.compile(
    r"\b(?:sk-(?=[A-Za-z0-9_-]{0,60}\d)[A-Za-z0-9_-]{20,}|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}|glpat-[A-Za-z0-9_-]{16,}|xox[a-z]-[A-Za-z0-9-]{16,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{30,}"
    r"|AIza[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}\w*|eyJ[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    # The other keys Connections asks for: Groq, Fireworks, xAI, Cerebras, Z.ai. Then Google and Slack apps, Tailscale.
    r"|(?:gsk|fw)_(?=[A-Za-z0-9]{0,60}\d)[A-Za-z0-9]{20,}|(?:xai|csk)-[A-Za-z0-9]{32,}|[0-9a-f]{32}\.(?=[A-Za-z]{0,15}\d)[A-Za-z0-9]{16}\b"
    # SendGrid, DigitalOcean, Shopify, age. Then a Telegram bot's token ("123456789:AA..."), and Slack's and Discord's
    # webhook addresses, which let anyone who has them post.
    r"|SG\.(?=[\w-]{0,60}\d)[\w-]{16,}\.[\w-]{16,}|do[opr]_v1_[0-9a-f]{40,}|shp(?:at|ca|pa|ss)_[0-9a-fA-F]{32}|AGE-SECRET-KEY-1[A-Z0-9]{20,}"
    r"|(?:bot)?\d{8,10}:AA[A-Za-z0-9_-]{30,}|hooks\.slack(?:-gov)?\.com/(?:services|workflows|triggers)/(?=[A-Za-z0-9/_-]{0,80}\d)[A-Za-z0-9/_-]{20,}"
    r"|discord(?:app)?\.com/api/(?:v\d{1,2}/)?webhooks/\d{10,}/[A-Za-z0-9_-]{20,}"
    r"|GOCSPX-[A-Za-z0-9_-]{20,}|ya29\.[A-Za-z0-9_-]{20,}|xapp-\d-[A-Za-z0-9-]{20,}|tskey-[a-z]{2,12}-[A-Za-z0-9-]{16,}"
    r"|(?i:Bearer)\s+(?=[A-Za-z0-9._~+/=-]{0,60}\d)[A-Za-z0-9._~+/=-]{20,}"
    r"|(?i:Basic)\s+(?=[a-z0-9+/]{0,60}[A-Z])(?=[A-Z0-9+/]{0,60}[a-z])(?=[A-Za-z+/]{0,60}\d)[A-Za-z0-9+/]{16,}={0,2})")
# "https://name:password@host", whatever the address starts with; the password may hold an "@". No password: the port in
# "http://localhost:8080?mail=a@b.c", and an address and a mail in one line of JSON ("https://a.com","mail":"b@c.d").
_URL_PASSWORD = re.compile(
    r"""(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{0,30}://)[^\s/@:?#"'<>()\[\]{}`,;|\\]*:(?!\d{1,5}[?#"'<>()\[\]{}`,;|&\\])"""
    r"""[^\s/@]+(?:@[^\s/@"'<>,;\\]+)*(?=@)""")
_COOKIE = re.compile(
    r"""(?i)\b((?:set-)?cookie(?:\\{0,31}["'])?\s*:\s*(?:\\{0,31}["'])?)(?=[^\r\n"']{0,400}=[^\s;,"'\[]{12})[^\s=;,'"]{1,200}=[^\r\n'"]{8,}""")
# DB_PASSWORD=..., as in a shell line or an .env file, and DB_PASSWORD: ... as in YAML, there with a digit in it.
# "PASSWORD=$NAME" and "PASSWORD=<yours>" hold no password.
_ENV_SECRET = re.compile(
    r"""(?<![A-Za-z0-9_])((?:[A-Z][A-Z0-9_]*_)?(?:PASSWORD|PASSWD|SECRET|TOKEN|(?:API|ACCESS|SECRET|PRIVATE|AUTH)_KEY)"""
    r"""(?:=(?:\\{0,31}["'])?|(?:\\{0,31}["'])?\s?[:=]\s?(?:\\{0,31}["'])?(?=[^\s"'<]{0,60}\d)))(?!\[REDACTED|[$<%{])"""
    r"""(?:(?<=")(?:[^"\\\r\n]|\\(?!\\{0,31}")){6,}|(?<=')(?:[^'\\\r\n]|\\(?!\\{0,31}')){6,}|[^\s"'<]{6,})""")
# The same in small letters and in JSON ("apiKey": "...", aws_secret_access_key = ...), after an Authorization header and
# after a flag (--api-key ...): only a long value with letters and digits, never a path or a line of code.
_NAMED_KEY = re.compile(
    r"""(?i)((?:(?:api|access|auth|account|private|secret|secret[_-]?access)[_-]?key|(?:access|auth|refresh|session)[_-]?token"""
    r"""|client[_-]?secret|authorization)(?:\\{0,31}["'])?\s{0,4}[:=]\s{0,4}(?:\\{0,31}["'])?(?:(?:token|key|apikey)\s{1,4})?|(?<![\w-])--(?:[a-z]{1,20}-){0,3}"""
    r"""(?:api-?key|token|secret|password)(?:=|\s{1,4})(?:\\{0,31}["'])?)"""
    r"""(?=[A-Za-z0-9_/+=-]{0,60}\d)(?=[0-9_/+=-]{0,60}[A-Za-z])[A-Za-z0-9_+=-][A-Za-z0-9_/+=-]{19,}(?:\.[A-Za-z0-9_/+=-]{1,400}){0,4}""")
# "?key=..." and "&sig=..." in a web address: a long value with letters and digits.
_ADDRESS_KEY = re.compile(r"""(?i)([?&](?:key|sig)=)(?=[^\s&"'<>#]{0,60}\d)(?=[^\s&"'<>#]{0,60}[a-z])[^\s&"'<>#]{20,}""")
# A password written into a command: curl -u name:password, curl -b "session=...", sshpass -p ..., mysql -p..., docker
# login -p ... "$NAME", "<yours>" and the ports in "docker run mysql -p3306:3306" are none. A command may go on in the
# next line, after a "\" (or "`" and "^" on Windows).
_COMMAND_PASSWORD = re.compile(
    r"""(\b(?:curl|https?)(?:\.exe)?\s(?:(?:[^\r\n]|[\\`^]\r?\n){0,400}?\s)?(?:(?:-(?!Uri\b)[A-Za-z]{0,6}[uU]\s{0,4}|--(?:proxy-)?user[\s=]\s{0,4}|(?:-a|--auth)[\s=]\s{0,4})["']?[^\s:"'$<{%]{1,200}:"""
    r"""|(?:-b|--cookie)[\s=]{0,4}["']?(?=[^\s;,"'=]{1,200}=)(?=[^\r\n"']{0,400}=[^\s;"'=]{8}))"""
    r"""|\bSSHPASS=["']?|\bsshpass\s{1,4}-p\s{0,4}["']?|\bredis-cli(?:\.exe)?\s(?:[^\r\n]{0,400}?\s)?-a\s{1,4}["']?"""
    r"""|\b(?:(?:docker|podman)(?:\.exe)?\s{1,4}login|mongo(?:sh|dump|restore)?(?:\.exe)?)\s(?:(?:[^\r\n]|[\\`^]\r?\n){0,400}?\s)?-p\s{0,4}["']?"""
    r"""|\b(?:mysql|mysqldump|mysqladmin|mariadb|mariadb-dump)(?:\.exe)?\s(?:(?:[^\r\n]|[\\`^]\r?\n){0,400}?\s)?(?:-p(?=[^\s])(?!\d{1,5}:\d)|--password=)["']?)"""
    r"""(?!\[REDACTED|[$<{%/])(?:(?<=")[^"\r\n]+|(?<=')[^'\r\n]+|[^\s"']+)""")
# A pattern with a group keeps what the group holds: only the secret behind it goes.
KEY_PATTERNS = (_PRIVATE, KEY_SHAPE, _URL_PASSWORD, _ADDRESS_KEY, _COMMAND_PASSWORD, _NAMED_KEY, _ENV_SECRET, _COOKIE)
# "my password is hunter-22" and a .netrc line. Only for strip_secrets: a sentence about passwords can look like it.
_SAID_PASSWORD = re.compile(
    r"""(?im)(\b(?:password|passcode|passphrase|(?:api|access|secret|private)[ _-]?key)\s{1,4}(?:is|was)\s*:?\s{1,4}["'`]?|\blogin\s{1,20}[^\s]{1,200}\s{1,20}password\s{1,20}|^[ \t]{0,20}password[ \t]{1,20}(?=[^\s]{6,}[ \t]*$))"""
    r"""(?=[^\s"'`]{0,60}(?:\d|[!@#$%^&+~][A-Za-z]))[^\s"'`]{4,}""")


def strip_keys(text: str) -> str:
    """Remove private keys, known key formats, passwords in web addresses, keys behind their name, and cookie headers."""
    text = _PRIVATE.sub("[REDACTED PRIVATE KEY]", well_formed(str(text or "")))
    for pattern in (_URL_PASSWORD, _ADDRESS_KEY, _COMMAND_PASSWORD, _NAMED_KEY, _ENV_SECRET, _COOKIE):  # the last one takes the rest of its line
        text = pattern.sub(r"\1[REDACTED]", text)
    return KEY_SHAPE.sub("[REDACTED]", text)


def strip_secrets(text: str) -> str:
    """Remove common credential assignments, headers, key formats and PEM bodies."""
    text = _PRIVATE.sub("[REDACTED PRIVATE KEY]", well_formed(str(text or "")))
    text = strip_keys(_BEARER.sub("[REDACTED AUTH]", text))  # first: "Authorization: token <key>" loses only "token" below
    text = _ASSIGNMENT.sub(lambda m: m[1] + "[REDACTED]", text)
    text = _FLAG.sub(lambda m: m[1] + "[REDACTED]", text)
    text = _SAID_PASSWORD.sub(r"\1[REDACTED]", text)
    return _TOKEN.sub("[REDACTED]", text)


def _clean(value, depth=0):
    if depth > 6:
        return "[bounded]"
    if isinstance(value, dict):
        return {strip_secrets(str(k))[:120]: "[REDACTED]" if _SECRET_KEY.search(str(k)) else _clean(v, depth + 1)
                for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple, set)):
        return [_clean(v, depth + 1) for v in list(value)[:100]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return strip_secrets(str(value))[:2000]


def _git(root, *args, check=True):
    from .git_look import run
    result = run(root, *args, capture_output=True, timeout=15)
    if check and result.returncode:
        # Git errors can include remote URLs or private paths; never propagate stderr.
        raise ValueError("Task memory git observation unavailable")
    return result.stdout if result.returncode == 0 else b""


def repo_identity(root=None) -> tuple[Path, str]:
    """Return checkout root and sha256(resolved git common directory)."""
    return _repo_identity(str(Path(root or Path.cwd()).expanduser().resolve()))


@lru_cache(maxsize=128)
def _repo_identity(directory):
    cwd = Path(directory)
    # Project-less chat homes are ordinary folders. A failed git subprocess is
    # neither their identity nor a reason to reject a turn. Avoid launching it
    # at all when there is no worktree marker (including ancestor worktrees).
    if not os.environ.get('GIT_DIR') and not any((parent / '.git').exists() for parent in (cwd, *cwd.parents)):
        raise ValueError('Task memory folder is not a git checkout')
    common = Path(os.fsdecode(_git(cwd, "rev-parse", "--git-common-dir").strip()))
    common = (cwd / common).resolve() if not common.is_absolute() else common.resolve()
    repo_id = hashlib.sha256(str(common).encode("utf-8")).hexdigest()
    checkout = Path(os.fsdecode(_git(cwd, "rev-parse", "--show-toplevel").strip())).resolve()
    return checkout, repo_id


def repository_at(folder) -> str:
    """What repo_identity called an ordinary checkout that lay in this folder; it may be gone, so nothing is looked up."""
    return hashlib.sha256(str(Path(folder) / ".git").encode("utf-8")).hexdigest()


def scoped_storage_root() -> Path | None:
    """Private launcher setting; the Syntelos alias survives legacy launchers."""
    scoped = os.environ.get("NEYVIA_TASK_MEMORY_ROOT") or os.environ.get("SYNTELOS_TASK_MEMORY_ROOT")
    if scoped:
        directory = Path(scoped).expanduser()
        if not directory.is_absolute():
            raise ValueError("NEYVIA_TASK_MEMORY_ROOT must be an absolute directory.")
        return directory.resolve()
    return None


def storage_directory(*, home=None) -> Path:
    """Keep default repo sharing; an isolated host explicitly owns its store.

    An explicit backfill home retains its existing caller-owned location.
    """
    scoped = scoped_storage_root() if home is None else None
    return scoped if scoped is not None else Path(home or Path.home()) / ".neyvia" / "task-memory"


def scope_identity(root=None) -> tuple[str, bool]:
    """Repository sharing where available; otherwise the existing private folder scope."""
    from .memory_scope import repository_scope
    directory = Path(root or Path.cwd()).expanduser().resolve()
    identity = repository_scope(str(directory))
    if identity:
        return identity, True
    # Match MemoryContext.project's canonical path fingerprint exactly, so
    # existing private cue scopes and revocations are not moved or merged.
    return _folder_identity(directory), False


def _folder_identity(directory) -> str:
    encoded = json.dumps(str(directory).casefold(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()[:24]


def database_path(root=None) -> Path:
    identity, repository = scope_identity(root)
    return storage_directory() / ((identity if repository else 'folder-' + identity) + '.sqlite3')


EPISODES_DAMAGED = ("What Neyvia remembers of the earlier work in one project was damaged. What could still be read is kept, "
                    "and it goes on learning.")


def make_missing_tables(_, fresh):
    """After damage some tables may be gone although the version says they are there: count from the start."""
    with closing(sqlite3.connect(fresh)) as db:
        db.execute("DROP TABLE IF EXISTS task_memory_meta")
        db.commit()


@in_order(lambda root=None: (database_path(root), root or Path.cwd()), EPISODES_DAMAGED, fill=make_missing_tables)
@contextmanager
def _database(root=None):
    path = database_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        # WAL lets the turn path's short read-only reads proceed while maintenance or back-fill writes.
        use_wal(db)
        # A module-local, transactional migration: safe alongside code_map's schema.
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS task_memory_meta(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO task_memory_meta VALUES(1,0)")
            version = db.execute("SELECT version FROM task_memory_meta WHERE id=1").fetchone()[0]
            if version > 2:
                raise ValueError("Task memory database requires a newer runtime")
            if version < 1:
                db.execute("""CREATE TABLE IF NOT EXISTS episodes(
                    id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, source TEXT NOT NULL,
                    source_ref TEXT NOT NULL DEFAULT '', started_at TEXT, finished_at TEXT,
                    request TEXT, intent_kind TEXT, title TEXT, summary TEXT,
                    decisions TEXT NOT NULL DEFAULT '[]', measurements TEXT NOT NULL DEFAULT '[]',
                    open_items TEXT NOT NULL DEFAULT '[]', done_means TEXT, outcome TEXT,
                    commits TEXT NOT NULL DEFAULT '[]', branch TEXT)""")
                db.execute("CREATE UNIQUE INDEX IF NOT EXISTS episode_source ON episodes(repo_id,source,source_ref) WHERE source_ref<>''")
                db.execute("""CREATE TABLE IF NOT EXISTS episode_files(
                    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
                    path TEXT NOT NULL, symbols TEXT NOT NULL DEFAULT '[]', change TEXT NOT NULL,
                    lines_added INTEGER NOT NULL DEFAULT 0, lines_removed INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(episode_id,path))""")
                db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                    request,title,summary,decisions,open_items,done_means,paths,symbols,
                    tokenize='porter unicode61')""")
                db.execute("UPDATE task_memory_meta SET version=1")
            if version < 2:
                have = {row["name"] for row in db.execute("PRAGMA table_info(episodes)")}
                for column in ("reported_outcome", "verified_outcome"):
                    if column not in have:
                        db.execute(f"ALTER TABLE episodes ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
                db.execute("UPDATE task_memory_meta SET version=2")
            # Rows up to ``upto`` are from before 25 Dec: renew_search_words brings them up to date, as far as ``through``.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='task_memory_words'").fetchone() is None:
                db.execute("CREATE TABLE task_memory_words(through INTEGER NOT NULL, upto INTEGER NOT NULL)")
                db.execute("INSERT INTO task_memory_words SELECT 0, coalesce(max(rowid),0) FROM episodes")
        with db:
            yield db
    finally:
        db.close()


@contextmanager
def _read_database(root=None):
    """Turn-path reads never migrate or wait behind an indexing writer."""
    path = database_path(root)
    if not path.is_file():
        yield None
        return
    db = sqlite3.connect(database_address(path), uri=True, timeout=.05)
    db.row_factory = sqlite3.Row
    try:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='episodes'").fetchone()
        yield db if exists else None
    finally:
        db.close()


def _path(value):
    path = str(value or "").replace("\\", "/")
    if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
        raise ValueError("Episode file must be repo-relative")
    return strip_secrets(PurePosixPath(path).as_posix())[:1000]


def _index(db, episode_id):
    row = db.execute("SELECT rowid,* FROM episodes WHERE id=?", (episode_id,)).fetchone()
    files = db.execute("SELECT path,symbols FROM episode_files WHERE episode_id=? ORDER BY path", (episode_id,)).fetchall()
    paths = ' '.join(f['path'] for f in files)
    if any(f['path'].startswith('web/src/') for f in files):
        paths += ' frontend interface'
    db.execute("DELETE FROM episodes_fts WHERE rowid=?", (row["rowid"],))
    db.execute("INSERT INTO episodes_fts(rowid,request,title,summary,decisions,open_items,done_means,paths,symbols) VALUES(?,?,?,?,?,?,?,?,?)",
               (row["rowid"], *(indexed(row[k]) for k in ("request", "title", "summary", "decisions", "open_items", "done_means")),
                indexed(paths), " ".join(f["symbols"] for f in files)))


def renew_search_words(root=None, *, batch=200):
    """Bring the word index of older tasks up to date (``search_words.indexed``) in small steps; returns how many changed."""
    changed = 0
    while True:
        with _database(root) as db:
            through, upto = db.execute("SELECT through,upto FROM task_memory_words").fetchone()
            rows = db.execute("SELECT rowid,* FROM episodes WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?", (through, upto, batch)).fetchall()
            if not rows:
                return changed
            for row in rows:
                if any(indexed(row[k]) != (row[k] or '') for k in ("request", "title", "summary", "decisions", "open_items", "done_means")):
                    _index(db, row["id"])
                    changed += 1
            db.execute("UPDATE task_memory_words SET through=?", (rows[-1]["rowid"],))


def _files(db, episode_id, files):
    for item in list(files)[:1000]:
        change = item.get("change", "modified")
        if change not in {"added", "modified", "deleted"}:
            raise ValueError("Unknown episode file change")
        symbols = [strip_secrets(str(s))[:200] for s in list(item.get("symbols") or [])[:100]]
        db.execute("""INSERT INTO episode_files VALUES(?,?,?,?,?,?) ON CONFLICT(episode_id,path) DO UPDATE SET
            symbols=excluded.symbols,change=excluded.change,lines_added=excluded.lines_added,lines_removed=excluded.lines_removed""",
                   (episode_id, _path(item["path"]), json.dumps(symbols), change,
                    max(0, int(item.get("lines_added") or 0)), max(0, int(item.get("lines_removed") or 0))))


def record_episode(root=None, episode=None, **fields) -> str:
    """Insert/update by (source, source_ref), atomically with optional ``files``.

    Returns the stable episode id. Replaying an import/run does not create duplicates.
    Omitted fields in an update retain their previous values.
    """
    data = {**(episode or {}), **fields}
    repo_id = scope_identity(root)[0]
    with _database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        return _record_episode(db, repo_id, data)


PLACES_TABLE = "CREATE TABLE IF NOT EXISTS episode_places(episode_id TEXT PRIMARY KEY, places TEXT NOT NULL, stays_here INTEGER NOT NULL)"


def kept_here(db, company=None) -> set[str]:
    """The tasks from chats with a turn on this PC, or one that cannot be placed. No company's model reads those.
    ``company``: those of every other company's chats too, for when chats may not go from one to another."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='episode_places'").fetchone():
        return set()
    return {row[0] for row in db.execute("SELECT episode_id FROM episode_places WHERE stays_here=1 OR (?<>'' AND places<>?)",
                                         (company or "", json.dumps([company])))}


def _record_episode(db, repo_id, data):
    """Shared transactional write/redaction path, also used by distillation."""
    source = data.get("source", "note")
    if source not in _SOURCES:
        raise ValueError("Unknown task memory source")
    ref = strip_secrets(str(data.get("source_ref") or ""))[:1000]
    old = db.execute("SELECT * FROM episodes WHERE repo_id=? AND source=? AND source_ref=?", (repo_id, source, ref)).fetchone() if ref else None
    identity = old["id"] if old else strip_secrets(str(data.get("id") or uuid.uuid4().hex))[:120]
    values = dict(old) if old else {k: "" for k in _TEXT}
    values.update(id=identity, repo_id=repo_id, source=source, source_ref=ref)
    for key, cap in _TEXT.items():
        if key in data:
            values[key] = strip_secrets(str(data[key] or ""))[:cap]
    if not values.get("title"):
        values["title"] = values["request"].split("\n", 1)[0][:300]
    values["title"] = " ".join(values["title"].splitlines())
    for key in _JSON:
        if key in data or not old:
            raw = data.get(key) or []
            if not isinstance(raw, (list, tuple)):
                raise ValueError(f"{key} must be a list")
            # Bound the whole list as well as each element, retaining valid JSON.
            bounded = []
            for item in _clean(raw):
                if len(json.dumps(bounded + [item], ensure_ascii=False)) > 16000:
                    break
                bounded.append(item)
            values[key] = json.dumps(bounded, ensure_ascii=False, allow_nan=False)
    values["outcome"] = data.get("outcome", values.get("outcome") or "unknown")
    if values["outcome"] not in {"done", "partial", "failed", "unknown"}:
        raise ValueError("Unknown task outcome")
    columns = list(values)
    db.execute(f"INSERT INTO episodes({','.join(columns)}) VALUES({','.join('?' for _ in columns)}) "
               + "ON CONFLICT(id) DO UPDATE SET " + ",".join(f"{k}=excluded.{k}" for k in columns if k != "id"), list(values.values()))
    if "places" in data:  # where the chat's models ran, in chat_sharing's names
        from .chat_sharing import LOCAL, UNKNOWN
        places = sorted({str(place) for place in data["places"]} or {UNKNOWN})
        db.execute(PLACES_TABLE)
        db.execute("INSERT OR REPLACE INTO episode_places VALUES(?,?,?)",
                   (identity, json.dumps(places), int(LOCAL in places or UNKNOWN in places)))
    if "files" in data:
        db.execute("DELETE FROM episode_files WHERE episode_id=?", (identity,))
        _files(db, identity, data["files"])
    _index(db, identity)
    return identity


def follow_moved_data(root) -> None:
    """What was done and chosen before is known in the copy of Neyvia its data folder came along to
    (service_handover.settle). The earlier copy keeps its own record: it may still be in use."""
    from .service_handover import places
    from .state_recovery import sound
    root = Path(root).resolve()
    before = [row for row in places(root)["before"] if row["for"] == "data"]
    if not before or scoped_storage_root() is not None:
        return
    here, own, followed = scope_identity(root)[0], database_path(root), set()
    for row in reversed(before):  # the latest first: what an earlier place says since then is that copy's own
        names = (repository_at(row["path"]), "folder-" + _folder_identity(row["path"]))
        sources = [path for name in names if (path := storage_directory() / (name + ".sqlite3")) != own and path.is_file()]
        if row["left"] in followed or not sources:
            continue
        with _database(root) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS episode_moves(id TEXT PRIMARY KEY)")
            if not db.execute("INSERT OR IGNORE INTO episode_moves VALUES(?)", (row["left"],)).rowcount:
                continue
            for source in sources:
                sound(source, root, EPISODES_DAMAGED, fill=make_missing_tables)
                with closing(sqlite3.connect(database_address(source), uri=True, timeout=5)) as there:
                    there.row_factory = sqlite3.Row
                    followed |= _take_episodes(db, there, here)
            db.executemany("INSERT OR IGNORE INTO episode_moves VALUES(?)", [(left,) for left in followed])


def _take_episodes(db, there, here) -> set[str]:
    """Copy the episodes of another file into this one; the moves that file had already followed itself."""
    tables = {row[0] for row in there.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def take(table, row):
        return db.execute(f"INSERT OR IGNORE INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values())).rowcount
    fresh = {row["id"] for row in (there.execute("SELECT * FROM episodes").fetchall() if "episodes" in tables else ())
             if take("episodes", {**dict(row), "repo_id": here})}
    db.execute(PLACES_TABLE)
    for table in {"episode_files", "episode_places"} & tables:
        for row in there.execute(f"SELECT * FROM {table}"):
            if row["episode_id"] in fresh:
                take(table, dict(row))
    for identity in fresh:
        _index(db, identity)
    return {row[0] for row in there.execute("SELECT id FROM episode_moves")} if "episode_moves" in tables else set()


def upsert_episode_files(episode_id, files, *, root=None):
    with _database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM episodes WHERE id=?", (episode_id,)).fetchone():
            raise KeyError(episode_id)
        _files(db, episode_id, files)
        _index(db, episode_id)


def _episode(db, row):
    result = dict(row)
    # Turn-path reads never migrate, so a store older than v2 lacks the split outcomes.
    result.setdefault("reported_outcome", "")
    result.setdefault("verified_outcome", "")
    for key in _JSON:
        result[key] = json.loads(result[key])
    result["files"] = [dict(f) for f in db.execute("SELECT * FROM episode_files WHERE episode_id=? ORDER BY path", (row["id"],))]
    for item in result["files"]:
        item["symbols"] = json.loads(item["symbols"])
    return result


def get_episode(episode_id, *, root=None):
    with _read_database(root) as db:
        if db is None:
            return None
        row = db.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        return _episode(db, row) if row else None


_GENERIC = set('the a an of to and or for in on at with from by this that it its my our your is be been are was '
               'can could would should please what how where when which about have has had do does did '
               'neyvia project task work agent agents improve improving complete finish finished make build '
               'fix repair implement help use using keep recent latest remaining current roughly tenfold '
               'order magnitude ui harness product code system tool tools'.split())
_CONCEPTS = (
    {'ui', 'frontend', 'interface', 'screen', 'screens', 'surface', 'surfaces', 'layout', 'workspace'},
    {'harness', 'benchmark', 'benchmarks', 'bottleneck', 'continuation', 'coach', 'completion'},
    {'trailer', 'trailers', 'cinematic', 'film', 'render'},
    {'mod', 'mods', 'plugin', 'plugins', 'parity'},
    {'memory', 'briefing', 'distilled', 'distillation', 'retrieval'},
)


def _terms(text):
    value = str(text)
    # Cache only pure parsing, never records, rankings, grants or revocations.
    # Return an independent mutable set as before. Large inputs bypass retention.
    return set(_cached_terms(value) if len(value) <= 4096 else _parse_terms(value))


@lru_cache(maxsize=1024)
def _cached_terms(value):
    return frozenset(_parse_terms(value))


def _parse_terms(value):
    camel = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', value)
    terms = pieces(value + ' ' + camel)
    # FTS uses Porter stemming; admission must also recognize coaching/coach,
    # streaming/stream and plural forms instead of discarding valid FTS hits.
    for term in tuple(terms):
        if len(term) > 5 and term.endswith('ing'):
            terms.add(term[:-3])
        if len(term) > 5 and term.endswith('ed'):
            terms.add(term[:-2])
        if len(term) > 4 and term.endswith('s') and not term.endswith('ss'):
            terms.add(term[:-1])
        if len(term) > 4 and term.endswith('e'):
            terms.add(term[:-1])
    return terms


def _subject_weight(query, title, summary, paths):
    """Match an episode's subject, not incidental instructions or quoted asks."""
    own = title | summary
    if query & {'claude', 'parity', 'agent', 'cl'} and query & {'mods', 'mod', 'plugin', 'plugins', 'parity'}:
        core = {'claude', 'plugin', 'parity'}
        if not own & core:
            return 0
    elif 'laya' in query:
        if 'laya' not in own and 'laya' not in paths.casefold():
            return 0
        if query & {'research', 'browserless', 'citation', 'sources'}:
            core = {'research', 'browserless', 'citation', 'benchmark', 'efficiency'}
            if not own & core:
                return 0
            if query & {'reproducible', 'uncertainty', 'methods'} and not own & {'reproducible', 'benchmark', 'method', 'measurement', 'ledger', 'log', 'uncertainty', 'evaluation'}:
                return 0
        else:
            core = {'vision', 'visual', 'observation', 'perception', 'observer', 'scene', 'lens', 'sensor', 'frame', 'capture', 'screenshot'}
            focus = {'observation', 'observations', 'perception', 'observer', 'observed', 'receipt', 'receipts', 'scene', 'vision', 'lens', 'sensor'}
            if query & {'observation', 'perception'} and not title & focus:
                return 0
            if query & core and not own & core:
                return 0
    elif query & {'chat', 'conversation', 'conversations', 'codex'}:
        core = {'chat', 'conversation', 'codex'}
        if not own & core and not ('codex' in paths.casefold() and own & {'continuity', 'continuation', 'context', 'resume'}):
            return 0
        features = {'chat', 'conversation', 'continuation', 'hosting', 'restart', 'reconnect', 'session', 'streaming', 'context', 'identity'}
        if title & {'trailer', 'film', 'render', 'canon', 'game'} and not title & features:
            return 0
        focus = ({'resume', 'continuation', 'continuity', 'context', 'identity', 'restart', 'reconnect'}
                 if query & {'resumed', 'resume', 'context', 'identity'} else
                 {'stream', 'streaming', 'message', 'delivery', 'continuity', 'loading', 'reopen', 'restart'})
        if not own & focus:
            return 0
    elif query & {'release', 'sealed', 'keeper', 'keepers', 'publication'}:
        core = {'release', 'candidate', 'sealed', 'keeper', 'rollback', 'installer'}
        if not title & core and len(summary & core) < 2:
            return 0
    elif query & {'ui', 'frontend', 'interface', 'workspace', 'layout'}:
        core = {'ui', 'frontend', 'interface', 'workspace', 'layout', 'screen', 'design', 'redesign', 'usability'}
        if not title & core and len(summary & core) < 2 and not (summary & core and 'web/src/' in paths):
            return 0
        visual = {'ui', 'frontend', 'screen', 'layout', 'desktop', 'phone', 'rendered', 'screenshot', 'prototype', 'preview', 'theme', 'navigation', 'button', 'pane', 'shell', 'launcher', 'toolbar', 'dialog', 'design', 'redesign', 'usability'}
        if not own & visual:
            return 0
    elif query & {'harness', 'coach', 'continuation'}:
        core = ({'continuation', 'completion', 'coach', 'coaching', 'benchmark'}
                if query & {'continuation', 'completion', 'coach'} else
                {'harness', 'coach', 'benchmark', 'audit', 'memory', 'briefing', 'continuity'})
        if not own & core:
            return 0
    elif query & {'memory', 'distilled', 'episode', 'briefing', 'recall', 'backfill', 'retrieval'}:
        core = {'memory', 'briefing', 'episode', 'backfill', 'recall', 'retrieval'}
        if not own & core or not own & {'episode', 'briefing', 'recall', 'backfill', 'retrieval', 'cue', 'sqlite', 'store', 'remember'}:
            return 0
    else:
        return 1
    weight = 1.8 if title & core else 1
    if query & {'context', 'identity', 'resumed', 'resume'} and title & {'context', 'identity', 'continuity', 'capsule'}:
        weight *= 1.8
    return weight


def query_terms(query):
    """Match known paraphrased requests with domain synonyms and specific anchors."""
    raw = _terms(strip_secrets(query))
    generic = _terms(' '.join(_GENERIC))
    specific = raw - generic
    # A two-word task such as complete UI is valid; UI or harness alone is not.
    if not specific and len(raw - {'the', 'a', 'an'}) < 2:
        return set(), set()
    expanded = set(specific)
    for group in _CONCEPTS:
        if raw & group:
            expanded.update(_terms(' '.join(group)) - generic)
    if 'harness' in raw:
        expanded.update({'goal', 'gate', 'retry', 'mcp', 'audit', 'memory', 'backfill', 'briefing'})
    if raw & {'memory', 'distilled', 'briefing', 'recall', 'retrieval', 'backfill'}:
        expanded.update({'search', 'recall', 'episode', 'repo', 'repository', 'scope', 'retrieve', 'history', 'shared'})
    if 'laya' in raw and raw & {'visual', 'vision', 'observation', 'perception'}:
        expanded.update({'vision', 'perception', 'observation', 'scene', 'observer', 'sensor', 'lens', 'capture'})
    if raw & {'coach', 'continuation'}:
        expanded.update({'retry', 'recovery', 'recover', 'guidance'})
    if raw & {'ui', 'frontend', 'interface', 'workspace', 'layout'}:
        expanded.update({'design', 'redesign', 'usability', 'interaction', 'shell', 'pane', 'route'})
    if raw & {'chat', 'conversation', 'conversations', 'codex'}:
        expanded.update({'conversation', 'session', 'context', 'continuity', 'continuation', 'resume', 'reconnect', 'message', 'stream', 'host', 'identity', 'capsule'})
    return specific, expanded


@contextmanager
def search_budget(milliseconds):
    """Bound advisory draft search, including BM25 and term-frequency scans."""
    deadline = time.monotonic() + max(0, milliseconds) / 1000
    previous = _SEARCH_DEADLINE.get()
    token = _SEARCH_DEADLINE.set(min(deadline, previous) if previous is not None else deadline)
    try:
        yield
    finally:
        _SEARCH_DEADLINE.reset(token)


_ALWAYS_RANKED = 24  # best lexical rows ranked even when the advisory budget is spent


def _company_asking():
    """The one company whose chats' tasks the agent that asks now may read (chat_reading); "" when it is not limited."""
    from .chat_reading import one_company
    state = os.environ.get("NEYVIA_UI_STATE_ROOT")
    return one_company(state) or "" if state else ""


def search(query, limit=10, intent_kind=None, paths=None, *, root=None, here=False, company=None):
    """Retrieve task history with BM25, specific subjects, IDF and recency. What it finds is given to an agent, so the
    tasks that stay on this PC (``kept_here``) are left out unless the reader is on it too (``here``). ``company``: only
    the tasks of its chats, "" for no such limit; without it, what the chat that asks now may read."""
    specific, terms = query_terms(query)
    if not terms:
        return []
    terms = set(sorted(terms)[:40])
    match = ' OR '.join(map(quoted, sorted(terms)))
    paths = [_path(p) for p in list(paths or ())[:20]]
    subjects = _terms(query) & set().union(*_CONCEPTS)
    request_words = _terms(query)
    now = datetime.now(timezone.utc)
    with _read_database(root) as db:
        if db is None:
            return []
        # The budget bounds the Python ranking below (the costly part); the indexed reads take a few ms.
        deadline = _SEARCH_DEADLINE.get()
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        excluded, values = '', []
        if 'task_distillations' in tables:
            excluded += ' AND NOT EXISTS(SELECT 1 FROM task_distillations d WHERE d.episode_id=e.id AND d.skip=1)'
        if 'task_episode_links' in tables:
            excluded += ' AND NOT EXISTS(SELECT 1 FROM task_episode_links l WHERE l.member_id=e.id)'
        if 'episode_places' in tables and not here:
            excluded += ' AND NOT EXISTS(SELECT 1 FROM episode_places p WHERE p.episode_id=e.id AND p.stays_here=1)'
            if company := _company_asking() if company is None else company:
                excluded += ' AND NOT EXISTS(SELECT 1 FROM episode_places p WHERE p.episode_id=e.id AND p.places<>?)'
                values.append(json.dumps([company]))
        rows = db.execute('''SELECT e.*, episodes_fts.paths AS indexed_paths, episodes_fts.symbols AS indexed_symbols,
            -bm25(episodes_fts,0.1,6,4,2,1,2,1,2) AS lexical
            FROM episodes_fts JOIN episodes e ON e.rowid=episodes_fts.rowid
            WHERE episodes_fts MATCH ?''' + excluded + ' ORDER BY lexical DESC LIMIT 200', (match, *values)).fetchall()
        total = db.execute('SELECT count(*) FROM episodes').fetchone()[0]
        idf = {t: math.log(1 + total / (1 + db.execute('SELECT count(*) FROM episodes_fts WHERE episodes_fts MATCH ?',
                                                    (quoted(t),)).fetchone()[0])) for t in terms}
        ranked = []
        for examined, row in enumerate(rows):
            if deadline is not None and examined >= _ALWAYS_RANKED and time.monotonic() >= deadline:
                # 8 Dec: on a busy service the ranking ran past its budget and the whole search raised, so every
                # done-before brief read "Task history unavailable"; then the budget ran out before the first row and
                # it read nothing. Rows come best-lexical-first: the first few are always ranked (about 10 ms), then
                # the budget keeps what is ranked so far.
                break
            episode = dict(row)
            evidence = ' '.join(str(episode[k]) for k in ('title', 'summary', 'decisions', 'done_means', 'open_items'))
            anchors = _terms(evidence)
            title = _terms(episode['title'])
            summary = _terms(episode['summary'].split(' Evidence:', 1)[0])
            subject_weight = _subject_weight(request_words, title,
                                             _terms(episode['summary'].split(' Evidence:', 1)[0][:220]), episode['indexed_paths'])
            if not subject_weight:
                continue
            if subjects & {'ui', 'frontend', 'interface', 'layout', 'screen'} and 'web/src/' in episode['indexed_paths']:
                anchors.update({'frontend', 'interface'})
            hits = terms & anchors
            exact = specific & anchors
            if specific and not exact and not hits:
                exact = specific & _terms(episode['indexed_paths'] + ' ' + episode['indexed_symbols'])
            # A request quoted inside a transcript cannot qualify on its own.
            if not hits and not exact:
                continue
            if specific and not exact and len(hits) < 2:
                continue
            coverage = sum(idf[t] for t in hits) / max(1, sum(idf.values()))
            if coverage < .08 and not exact and len(hits) < 2:
                continue
            lexical = max(0, episode.pop('lexical'))
            score = sum(idf[t] * (3 if t in title else 1.7 if t in summary else .15) for t in hits) + math.log1p(lexical)
            score += sum(idf.get(t, 0) for t in exact - anchors)
            score *= .5 + .5 * coverage
            if subjects:
                score *= 1.8 if subjects & title else 1.05 if subjects & anchors else .65
            score *= subject_weight
            if request_words & {'ui', 'frontend', 'interface', 'workspace'} and request_words & {'complete', 'finish', 'full', 'all', 'remaining', 'whole'}:
                # Broad completion needs coverage, ahead of isolated feature polish.
                scope = {'workspace', 'shell', 'launcher', 'layout', 'workflow', 'redesign', 'frontend'}
                score *= 1 + .35 * len((title | summary) & scope)
            if 'prototype' in (title | summary | _terms(episode['done_means'])) and 'prototype' not in request_words:
                score *= .3
            if episode['source'] != 'git' and ('audit' in title or 'diagnosis' in title) and summary & {'found', 'missing', 'gap', 'failure', 'bottleneck'}:
                score *= 1.3
            if episode['source'] in {'codex', 'claude-code', 'neyvia-run'} and episode['outcome'] == 'unknown' and re.search(r'(?i)(?:brief.*without.*evidence|only.*request|no implementation)', episode['title'] + ' ' + episode['summary'][:150]):
                score *= .5
            try:
                stamp = datetime.fromisoformat((episode['finished_at'] or episode['started_at']).replace('Z', '+00:00'))
                age = max(0, (now - stamp.replace(tzinfo=stamp.tzinfo or timezone.utc)).total_seconds() / 86400)
            except (ValueError, TypeError):
                age = None
            score *= .6 if age is None else .1 + .9 * math.exp(-age / 14)
            score *= {'plan': 1.25, 'note': 1.1, 'codex': 1.15, 'claude-code': 1.05, 'neyvia-run': 1, 'git': .65}[episode['source']]
            score *= {'done': 1.15, 'partial': 1.05, 'failed': .95, 'unknown': .8}[episode['outcome']]
            score *= 1 + .08 * sum(episode[k] not in ('', '[]', None) for k in ('decisions', 'done_means', 'open_items'))
            # Explicit code identifiers should beat incidental prose-word matches.
            if re.fullmatch(r'[\w./:-]+', str(query).strip()) and any(c in str(query) for c in '_/.'):
                locations = _terms(episode['indexed_paths'] + ' ' + episode['indexed_symbols'])
                score += 4 * sum(idf[t] for t in specific & locations)
            score += .75 if intent_kind and episode['intent_kind'] == intent_kind else 0
            score += 2 * sum(any(f == p or f.startswith(p.rstrip('/') + '/') for f in episode['indexed_paths'].split()) for p in paths)
            if score >= .6:
                episode['score'] = score
                ranked.append(episode)
        result = []
        known_commits = {sha[:7] for row in db.execute("SELECT commits FROM episodes WHERE source='git'")
                         for sha in json.loads(row[0]) if re.fullmatch(r'[0-9a-f]{7,40}', sha)}
        for row in sorted(ranked, key=lambda r: (-r['score'], r['id']))[:max(1, min(100, int(limit)))]:
            row.pop('indexed_paths')
            row.pop('indexed_symbols')
            episode = _episode(db, row)
            commits = {}
            for sha in sorted(episode['commits'], key=len, reverse=True):
                if re.fullmatch(r'[0-9a-f]{40}', sha) or sha[:7] in known_commits:
                    commits.setdefault(sha[:7], sha)
            episode['commits'] = list(commits.values())
            if 'task_distillation_cache' in tables:
                cache = db.execute('''SELECT c.result_json FROM task_distillations d JOIN task_distillation_cache c
                    ON d.source_hash=c.source_hash WHERE d.episode_id=?''', (row['id'],)).fetchone()
                if cache:
                    observed = {f['path'] for f in episode['files']}
                    episode['key_files'] = [f for f in json.loads(cache[0]).get('files', []) if f['path'] in observed]
            result.append(episode)
        return result


def briefing(request, paths=(), budget_tokens=900, root=None):
    from .task_briefing import briefing as build
    return build(request, paths, budget_tokens, root)


def _symbol_ranges(path, text):
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return []
        found = []
        def visit(node, prefix=""):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = prefix + child.name
                    start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                    found.append((name, start, child.end_lineno or child.lineno))
                    visit(child, name + ".")
                else:
                    visit(child, prefix)
        visit(tree)
        return found
    if Path(path).suffix.lower() not in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
        return []
    pattern = re.compile(r"(?m)^[ \t]*(?:(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?(?:function\s*\*?\s+(\w+)|class\s+(\w+)|(?:const|let|var)\s+(\w+)\s*(?:\:[^=\n]+)?=\s*(?:async\s*)?(?:\([^\n]*?\)\s*(?::[^=\n]+)?=>|[\w]+\s*=>))|export\s+(?:declare\s+)?(?:const|let|var|interface|type|enum)\s+(\w+))")
    found = []
    for match in pattern.finditer(text):
        start = text.count("\n", 0, match.start()) + 1
        # A small lexical brace scan keeps changes in one function out of its neighbours.
        body = text.find("{", match.end())
        semi = text.find(";", match.end())
        end = text.find("\n", match.end())
        block = match[1] or match[2] or not text[match.end():body].strip()
        if body >= 0 and (semi < 0 or body < semi) and (block or end < 0 or body < end):
            depth = 0
            for token in re.finditer(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|//[^\n]*|/\*[\s\S]*?\*/|[{}]''', text[body:]):
                if token[0] == "{":
                    depth += 1
                elif token[0] == "}":
                    depth -= 1
                    if depth == 0:
                        end = body + token.end()
                        break
        found.append((next(g for g in match.groups() if g), start, text.count("\n", 0, end if end >= 0 else len(text)) + 1))
    return found


def file_change(path, before, after):
    """Describe changed lines and the Python/JS/TS declarations they intersect."""
    old, new = (before or "").splitlines(), (after or "").splitlines()
    removed, added, old_ranges, new_ranges = 0, 0, [], []
    for op, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op != "equal":
            removed += b - a
            added += d - c
            if b > a:
                old_ranges.append((a + 1, b))
            if d > c:
                new_ranges.append((c + 1, d))
    symbols = set()
    for text, ranges in ((before or "", old_ranges), (after or "", new_ranges)):
        symbols.update(name for name, start, end in _symbol_ranges(path, text)
                       if any(start <= hi and end >= lo for lo, hi in ranges))
    return {"path": path, "symbols": sorted(symbols), "change": "added" if before is None else "deleted" if after is None else "modified",
            "lines_added": added, "lines_removed": removed}


def _private_path(path):
    parts = path.replace("\\", "/").casefold().split("/")
    return any(p in {".agent_control", ".git", "credentials", ".ssh", ".aws"} for p in parts) or any(
        p == "auth.json" or p.startswith(".env") or p.endswith((".pem", ".key", ".pfx", ".p12")) or "credential" in p for p in parts)


def _read_file(root, path):
    candidate = root / path
    if _private_path(path) or candidate.is_symlink():
        return None
    try:
        candidate.resolve().relative_to(root)
        if candidate.stat().st_size > 2_000_000:
            return b"\0blob:" + _git(root, "hash-object", "--", path).strip()
        return candidate.read_bytes()
    except (ValueError, OSError):
        return None


def _dirty(root):
    return {os.fsdecode(p) for p in (_git(root, "diff", "--no-renames", "--name-only", "-z", "HEAD", check=False)
                                   + _git(root, "ls-files", "--others", "--exclude-standard", "-z")).split(b"\0") if p}


class RunCapture:
    """Observe one provider execution; compare against its starting dirty files.

    Git metadata and safe source files only; never inspect credential/receipt bodies.
    Concurrent writers in the same checkout cannot be attributed by git alone.
    """
    def __init__(self, root):
        self.root, self.repo_id = repo_identity(root)
        self.head = _git(self.root, "rev-parse", "--verify", "HEAD", check=False).decode().strip()
        self.before = {path: _read_file(self.root, path) for path in _dirty(self.root) if not _private_path(path)}
        self.answer_id, self.answer = None, ""
        self.receipts = []

    def observe(self, event):
        item = event.get("item") or {}
        if item.get("kind") == "assistant":
            self.answer_id = item.get("id")
            self.answer = str((item.get("data") or {}).get("text") or "")[-16000:]
        elif event.get("type") == "item.delta" and event.get("itemId") == self.answer_id:
            self.answer = (self.answer + str(event.get("textDelta") or ""))[-16000:]
        if item.get("kind") == "tool":
            data = item.get("data") or {}
            if data.get("status") in {"ok", "error", "failed"}:
                self.receipts.append({"name": "tool." + str(data.get("name") or "command"),
                                      "value": data.get("exitCode", data.get("status")), "unit": "status",
                                      "receipt": item.get("id")})
                self.receipts = self.receipts[-80:]

    def finish(self, run, edited_files=()):
        head = _git(self.root, "rev-parse", "--verify", "HEAD", check=False).decode().strip()
        commits = _git(self.root, "rev-list", "--reverse", f"{self.head}..{head}", check=False).decode().split() if self.head and head else []
        candidates = _dirty(self.root) | set(self.before)
        if self.head and head and self.head != head:
            candidates.update(os.fsdecode(p) for p in _git(self.root, "diff", "--no-renames", "--name-only", "-z", self.head, head).split(b"\0") if p)
        for raw in edited_files:
            candidate = Path(raw)
            try:
                candidates.add((candidate if candidate.is_absolute() else self.root / candidate).resolve().relative_to(self.root).as_posix())
            except (ValueError, OSError):
                continue
        files = []
        for path in sorted(candidates):
            if _private_path(path):
                continue
            before = self.before.get(path)
            if path not in self.before and self.head:
                try:
                    ref = f"{self.head}:{path}"
                    size = int(_git(self.root, "cat-file", "-s", ref))
                    before = (b"\0blob:" + _git(self.root, "rev-parse", ref).strip() if size > 2_000_000
                              else _git(self.root, "show", ref))
                except ValueError:
                    before = None
            after = _read_file(self.root, path)
            if before == after:
                continue
            decode = lambda b: None if b is None else "" if b"\0" in b else b.decode("utf-8", "replace")
            files.append(file_change(path, decode(before), decode(after)))
        from .task_loop import kind_of
        request = str(run.get("taskText") or "")
        measurements = list(self.receipts)
        for path in sorted(set(edited_files) | {f["path"] for f in files}):
            if any(word in str(path).lower() for word in ("receipt", "proof", "evidence")):
                measurements.append({"name": "artifact", "value": "written", "unit": "path", "receipt": str(path)})
        for name, receipt in (run.get("skillReceipts") or {}).items():
            measurements.append({"name": str(name), "value": "reported", "unit": "receipt", "receipt": receipt})
        state = run.get("state")
        outcome = {"completed": "done", "failed": "failed", "cancelled": "partial", "interrupted": "partial"}.get(state, "unknown")
        if state == "completed" and run.get("doneStatus") in {"partial", "failed", "blocked", "refused", "unverified"}:
            outcome = "failed" if run["doneStatus"] == "failed" else "partial"
        verified = (run.get("verifiedOutcome") or (run.get("turnCompletion") or {}).get("verifiedOutcome")
                    or ("done" if run.get("doneStatus") == "ok" else None))
        if state == "completed" and files and verified != "done":
            outcome = "failed" if verified == "failed" else "partial"
        return record_episode(self.root, source="neyvia-run", source_ref=run["runId"],
                              reported_outcome=run.get("reportedOutcome") or state or "unknown",
                              verified_outcome=verified or ("unverified" if files else "not_applicable"),
                              started_at=run.get("startedAt"), finished_at=run.get("updatedAt") or datetime.now(timezone.utc).isoformat(),
                              request=request, intent_kind=kind_of(request)[0], summary=self.answer or run.get("error") or "",
                              files=files, commits=commits, measurements=measurements, outcome=outcome,
                              branch=_git(self.root, "branch", "--show-current").decode().strip())
