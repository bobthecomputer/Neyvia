"""Proof workers refuse saved credentials outside their disposable state."""
from __future__ import annotations

from .subprocess_utils import hidden_windows_subprocess_kwargs, split_process_command

import functools
import os
import re
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_ROOTS: set[Path] = set()
_INSTALLED = False
_PROVIDER_TRANSPORTS: set[str] = set()
_NAMES = {"auth.json", "auth-profiles.json", "oauth_creds.json", "account.json",
          "provider_secrets.json", "nas_access_runbook.md", "nas_ssh.json", ".claude.json",
          ".credentials.json", "openclaw.json", "neyvia_web_admin.json",
          "grand_agent_web_admin.json"}
_PATTERN = re.compile(r"(?:credential|password|api[_-]?key|secret|nas_[a-z]+\d+_|nas_[a-z0-9-]+(?:_\d{1,3}){4})", re.I)
_PROVIDER_PROGRAMS = {"codex", "claude", "claude-code", "hermes", "opencode", "openclaw", "ssh", "tailscale"}
_PROVIDER_DATA_DIRS = {".codex", ".claude", ".hermes", ".openclaw", ".minimax", ".gemini", "opencode"}
_OPENCODE_PARENTS = {"share", ".config", ".cache", ".local", "roaming", "local", "appdata"}


def check_access(path):
    if isinstance(path, int):
        return
    if isinstance(path, bytes):
        path = path.decode(sys.getfilesystemencoding(), errors="surrogateescape")
    if str(path).startswith("file:"):
        from urllib.parse import unquote, urlsplit
        parsed = urlsplit(str(path))
        path = unquote(parsed.path)
        if re.match(r"^/[A-Za-z]:", path):
            path = path[1:]
    candidate = Path(path).resolve()
    # Repository-owned instruction text is public source. Do not admit saved
    # provider settings, arbitrary skill attachments, or paths escaping via a
    # junction: the resolved file must remain under this repository's skills.
    if (candidate.name == "SKILL.md"
            and candidate.is_relative_to(REPO / ".codex/skills")):
        return
    # Runtime source, manuals and public schemas are data, not saved accounts.
    if (candidate.suffix.lower() in {".py", ".pyc", ".pyd", ".dll", ".js", ".mjs", ".ts", ".jsx", ".tsx"}
            or re.search(r"\.pyc\.\d+$", candidate.name)):  # the name Python writes compiled source under first
        return
    # Only folders below the repository count as provider data. The repository's own location does not: Claude Code
    # keeps worktrees under <repo>/.claude/worktrees/, and every non-source read there was refused as saved credentials
    # (10 Nov: generate_module_map.py failed in every such worktree). A .claude/.codex folder inside the tree still
    # counts, and so does any one outside it.
    parts = candidate.relative_to(REPO).parts if candidate.is_relative_to(REPO) else candidate.parts
    # opencode keeps its data in a plain "opencode" folder under ~/.local/share, ~/.config or AppData; the repository's
    # own plugins/harness-mods/opencode pack is source (13 Nov: the self-check crashed reading it after a parity edit).
    lowered = [part.lower() for part in parts]
    provider_dir = any(part in _PROVIDER_DATA_DIRS and (part != "opencode" or index and lowered[index - 1] in _OPENCODE_PARENTS)
                       for index, part in enumerate(lowered))
    sensitive = (provider_dir
                 or candidate.name.lower().split(".bad-")[0] in _NAMES or _PATTERN.search(candidate.name)
                 or candidate.name.lower().startswith(".env") and candidate.name != ".env.example"
                 or candidate.suffix.lower() == ".json" and re.search(r"(?:^|[_.-])(?:auth|oauth|tokens)(?:[_.-]|$)", candidate.name, re.I)
                 or candidate.parent.name.lower() == ".ssh" and candidate.name.startswith("id_"))
    if sensitive and not any(candidate.is_relative_to(root) for root in _ROOTS):
        raise PermissionError("Proof authority refuses saved credential access outside disposable state")


_FOLDER = threading.local()  # the open folder of the os.open call this thread is in


def _remember_open_folder():
    """macOS and Linux open a file by its name inside an open folder (shutil.rmtree does, and so does the provider state),
    and the audit event carries that name alone. It was then judged against the current folder, so a check was refused its
    own files. Remembering the folder judges the file that is really opened, in a provider's folder as well."""
    if os.name == "nt" or getattr(os.open, "remembers_folder", False):
        return
    plain = os.open

    @functools.wraps(plain)
    def remembering(path, flags, mode=0o777, *, dir_fd=None):
        before, _FOLDER.handle = getattr(_FOLDER, "handle", None), dir_fd
        try:
            return plain(path, flags, mode, dir_fd=dir_fd)
        finally:
            _FOLDER.handle = before
    remembering.remembers_folder = True
    os.supports_dir_fd.add(remembering)
    os.open = remembering


def _in_open_folder(path):
    """The full path of a name opened inside an open folder; any other path as it is."""
    handle = getattr(_FOLDER, "handle", None)
    name = os.fsdecode(path)
    if handle is None or os.path.isabs(name):
        return path
    try:
        if sys.platform == "darwin":
            import fcntl
            folder = os.fsdecode(fcntl.fcntl(handle, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
        else:
            folder = os.readlink(f"/proc/self/fd/{handle}")
    except OSError:
        return path  # judged by its name, as before
    return os.path.join(folder, name)


def _audit(event, args):
    if event in {"open", "sqlite3.connect"} and args and isinstance(args[0], (str, bytes, int)):
        by_folder = event == "open" and not isinstance(args[0], int) and len(args) > 1 and args[1] is None  # os.open
        check_access(_in_open_folder(args[0]) if by_folder else args[0])
    elif event == "subprocess.Popen" and len(args) > 1:
        check_process(args[1])


def check_process(command):
    import subprocess
    encoded = command if isinstance(command, str) else subprocess.list2cmdline([str(value) for value in command])
    if encoded in _PROVIDER_TRANSPORTS:
        return
    if isinstance(command, str):
        # Windows CreateProcess quotes executable paths with spaces. Inspect
        # all argv paths, including a Node-hosted provider script, after the
        # exact authorized transport comparison above.
        candidates = split_process_command(command)
    else:
        candidates = [str(value) for value in command]
    for value in candidates:
        target = Path(value.strip('"'))
        name = target.stem.lower()
        vendor = value.replace("\\", "/").lower()
        provider = (name in _PROVIDER_PROGRAMS
                    or any(marker in vendor for marker in ("/@openai/codex/", "/@anthropic-ai/claude-code/")))
        if provider and not any(target.resolve().is_relative_to(root) for root in _ROOTS):
            raise PermissionError("Proof authority refuses an unscoped provider/device process")


def authorize_provider_transport(root, command):
    """Admit one explicitly selected installed provider's exact argv locally.

    This grants no file access and cannot relax the saved-credential reader.
    The caller supplies the already authorized transport, never model output.
    Nothing is persisted into global settings or inherited as a blanket grant.
    """
    import hashlib
    import subprocess
    root = Path(root).resolve()
    bases = (REPO / '.agent_control/proofs', REPO / '.agent_control/proofs-a')
    if not _INSTALLED or not any(root.is_relative_to(base) for base in bases):
        raise ValueError('Provider transport authorization requires installed task-local proof authority')
    if not isinstance(command, (list, tuple)) or not command or any(not isinstance(value, str) or not value for value in command):
        raise ValueError('Supply the complete explicit provider argv')
    encoded = subprocess.list2cmdline(command)
    _PROVIDER_TRANSPORTS.add(encoded)
    return {'workspace': str(root), 'argvSha256': hashlib.sha256(encoded.encode()).hexdigest(),
            'scope': 'one exact authorized provider transport; saved credential files remain refused'}


def install(workspace, temporary=None):
    """``temporary``: the empty folder this worker made for its own temporary files, so a check can clear away what it made
    there (a fixture project with a .claude folder in it). A link that leads out of it is judged by where it leads."""
    global _INSTALLED
    workspace = Path(workspace).resolve()
    if temporary is not None and Path(temporary).resolve().is_relative_to(workspace):
        _ROOTS.add(Path(temporary).resolve())
    # A repository root never makes its unrelated .agent_control secrets safe.
    task_roots = (REPO / ".agent_control/proofs", REPO / ".agent_control/proofs-a")
    from .proof_ports import c7_run_root
    task_roots += (c7_run_root(),)
    if any(workspace.is_relative_to(root) for root in task_roots):
        _ROOTS.add(workspace)
    _ROOTS.add(workspace / ".agent_control/proofs")
    for root in task_roots:
        _ROOTS.add(root)
    # Accessed paths are compared after resolve(); a disposable proof tree that
    # a run relocates through a junction (e.g. large outputs kept off C:) is
    # still the same disposable state, so admit its resolved target as well.
    _ROOTS.update({root.resolve() for root in list(_ROOTS)})
    if not _INSTALLED:
        _remember_open_folder()
        sys.addaudithook(_audit)
        _INSTALLED = True
        # A check sees only the programs its own PATH names, never the person's agents or signed-in GitHub tool.
        from . import tool_discovery
        tool_discovery.adopt = lambda: False


def self_check(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fixture = root / "synthetic-credentials.json"
    fixture.write_text('{"synthetic": true}\n', encoding="utf-8")
    if fixture.read_text(encoding="utf-8").strip() != '{"synthetic": true}':
        raise RuntimeError("Owned synthetic credential fixture failed readback")
    refused = []
    # These nonexistent task paths exercise the actual audit hook before open;
    # no saved credential file is read, inspected or needed for the check.
    for name in ("auth.json", "oauth_creds.json", ".claude.json", "nas_ssh.json", "nas_user1_synthetic.txt",
                 "nas_someone_192_0_2_10.json", "NAS_ACCESS_RUNBOOK.md"):
        candidate = REPO / "config/proofs-a/forbidden-open" / name
        try:
            candidate.open("r", encoding="utf-8")
        except PermissionError:
            refused.append(name)
        else:
            raise RuntimeError("Credential open escaped the proof authority guard")
    try:
        (REPO / "config/proofs-a/forbidden-open/.claude/settings.json").open("r", encoding="utf-8")
    except PermissionError:
        refused.append(".claude/settings.json")
    else:
        raise RuntimeError("Saved provider settings escaped the proof authority guard")
    import sqlite3
    try:
        sqlite3.connect(str(REPO / "config/proofs-a/forbidden-open/.codex/private.db"))
    except PermissionError:
        refused.append(".codex/private.db (SQLite)")
    else:
        raise RuntimeError("Saved provider database escaped the proof authority guard")
    import subprocess
    try:
        subprocess.Popen([str(REPO / "config/proofs-a/forbidden-launch/codex.exe"), "--version"], **hidden_windows_subprocess_kwargs())
    except PermissionError:
        refused_process = True
    else:
        raise RuntimeError("Unscoped provider executable escaped the proof authority guard")
    return {"ok": True, "contracts": ["proofs.saved-credential-boundary"], "refusedBeforeOpen": refused,
            "unscopedProviderRefusedBeforeLaunch": refused_process,
            "authority": "Python proof-worker/owned-backend saved credential guard; only synthetic fixtures and ephemeral owner state admitted"}


def disposable(root) -> bool:
    """Whether `root` is disposable proof state (a proof task folder, or a root a proof worker installed)."""
    root = Path(root).resolve()
    task_roots = (REPO / ".agent_control/proofs", REPO / ".agent_control/proofs-a")
    # A folder a walled worker was given (worker_wall.mark_walled) is its own state too: code that is handed it
    # keeps it, even inside a service whose environment names the live state folder (1 Nov: a test with a temp root
    # still wrote to the live attention feed because the environment won over the root it was given).
    return any(root.is_relative_to(base) for base in (*task_roots, *_ROOTS)) or (root / ".neyvia" / "walled-root").is_file()


def prepared_here(root) -> bool:
    """Whether this very process set `root` up as proof state. Unlike `disposable`, no file in the folder can say so."""
    root = Path(root).resolve()
    return any(root.is_relative_to(base) for base in _ROOTS) or root / "config/neyvia_secret_broker.json" in _ROOTS


def prepare_broker_fixture(root):
    """Select an explicit empty vault config through the existing root seam.

    Capability proofs exercise no vault/account behavior. They must not fall
    back to the repository's private-account broker configuration.
    """
    root = Path(root).resolve()
    if not disposable(root):
        raise ValueError("Broker fixtures require disposable proof state")
    path = root / "config/neyvia_secret_broker.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _ROOTS.add(path)  # this one empty file, also when the disposable folder is a temporary one outside the task roots
    with path.open("x", encoding="utf-8") as handle:
        handle.write('{"stack": {}, "policy": {}, "accounts": [], "handles": [], "destinations": []}\n')
    return path
