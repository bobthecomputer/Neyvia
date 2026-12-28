"""Read-only historical miners and a resumable, private task-memory handoff.

No transcript text belongs in the repository. The checkpoint, search preview and
JSONL handoff live beside the shared store under ~/.neyvia/task-memory. A handoff
line is an episode dict with a ``files`` list (episode_files without episode_id).
Source/source_ref identify an upsert, including when an active session grows.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import json
import os
import re
import sqlite3
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .chat_sharing import UNKNOWN, place
from .shown_text import well_formed
from .state_recovery import database_address, sound, use_wal

MAX_LINE = 8 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_FILES = 512
MAX_ITEMS = 40
VERSION = "t2-v5"
PARSER_VERSIONS = {"claude-code": "t4b-v3", "codex": "t4b-v3", "neyvia-run": "t4b-v1"}
SOURCES = ("git", "claude-code", "codex", "neyvia-run", "plan", "note")
_SECRET = re.compile(
    r"(?i)(?:\b(?:sk|ghp|github_pat|sk-ant|hf)[-_][A-Za-z0-9_-]{6,}"
    r"|\b(?:Bearer|Basic)\s+[^\s\"'<>]+"
    r"|\b(?<!\w)(?<!\w[.-])(?=[\w.-]*(?:api[_-]?key|access[_-]?key|access[_-]?token|refresh[_-]?token|token|password|passwd|secret|authorization))[\w.-]+"
    r'''["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s"',;}<>]+)'''
    r"|https?://[^\s/:]+:[^\s/@]+@[^\s]+)"
)
_SYMBOL = re.compile(r"(?:async\s+)?(?:def|class|function)\s+([\w$]+)|(?:export\s+)?(?:const|let|var)\s+([\w$]+)\s*=")
_PATCH_PATH = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$", re.M)
_COMMIT = re.compile(r"\[[^\[\]\n]+\s([0-9a-f]{7,40})\]")


def scrub(value: Any, limit: int = 2000) -> str:
    # Redact before truncation so a boundary cannot expose part of a credential.
    text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\Z)",
                  "[REDACTED PRIVATE KEY]", str(value or ""), flags=re.S)
    text = re.sub(r"\b(?:AKIA[A-Z0-9]{16}|eyJ[\w-]+\.[\w-]+\.[\w-]+)\b", "[REDACTED]", text)
    from .task_memory import strip_secrets
    return _SECRET.sub("[REDACTED]", strip_secrets(text))[:limit].replace("\x00", "")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def git(root: Path, *args: str, timeout: int = 60, input_text: str | None = None) -> str:
    from .git_look import run
    result = run(
        root, "-c", "core.quotepath=false", *args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
        input=input_text.encode("utf-8") if input_text is not None else None,
    )
    if result.returncode:
        raise RuntimeError("git history read failed (exit %s)" % result.returncode)
    return result.stdout.decode("utf-8", "replace")


def repository(root: Path) -> tuple[str, list[Path]]:
    common = Path(git(root, "rev-parse", "--git-common-dir").strip())
    if not common.is_absolute():
        common = root / common
    common = common.resolve()
    roots = [Path(line[9:]).resolve() for line in git(root, "worktree", "list", "--porcelain").splitlines()
             if line.startswith("worktree ")]
    return digest(str(common)), roots


def timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value) / (1000 if value > 1e12 else 1)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0.0


def iso(value: Any) -> str:
    stamp = timestamp(value)
    try:
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp else ""
    except (ValueError, OverflowError, OSError):
        return ""


def content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(item.get("text", "")) for item in value if isinstance(item, dict)
                         and item.get("type") in ("text", "input_text", "output_text"))
    return ""


def request_text(value: Any) -> str:
    text = content(value).strip()
    text = re.sub(r"\A<neyvia-memory>.*?</neyvia-memory>\s*", "", text, flags=re.S)
    text = re.sub(r"<(system-reminder|ide_opened_file|ide_selection|neyvia-turn)>.*?</\1>", "", text, flags=re.S).strip()
    if re.match(r'(?is)^(?:stop hook feedback|<stop_hook|#?\s*MEMORY\.md\b|checklist of (?:asks|requests))', text):
        return ""
    marker = text.rfind("[Original user request")
    if marker >= 0:
        text = text[marker:]
    # Startup packets and tool results are not human requests.
    if text.startswith(("# AGENTS.md instructions", "<environment_context>", "<permissions instructions>",
                        "<turn_aborted>", "<task-notification>",
                        "This session is being continued from a previous conversation")):
        return ""
    text = scrub(text, max(4000, len(text))).strip()
    return text if len(text) <= 4000 else text[:2000] + "\n…\n" + text[-1990:]


def relative_path(value: Any, roots: list[Path], cwd: str = "") -> str:
    text = str(value or "").strip().strip('"\'').replace("\\", "/")
    if not text or any(marker in text for marker in ("$", "{", "}")):
        return ""
    # Do not even record credential paths or external paths as task files.
    if re.search(r"(?i)(?:auth\.json|credential|\.env(?:\.|$)|nas_access|vibe-coding-platform/\.agent_control)", text):
        return ""
    p = Path(text)
    if not p.is_absolute():
        if cwd:
            p = Path(cwd) / p
        elif ".." not in p.parts:
            return scrub(p.as_posix(), 500)
        else:
            return ""
    for root in sorted(roots, key=lambda p: len(str(p)), reverse=True):
        try:
            return scrub(p.resolve().relative_to(root).as_posix(), 500)
        except (ValueError, OSError):
            continue
    return ""


def in_repo(cwd: str, roots: list[Path]) -> bool:
    if not cwd:
        return False
    p = Path(cwd).resolve()
    return any(p == root or root in p.parents for root in roots)


def claude_folder(folder: Path) -> str:
    """The name Claude Code gives the folder it keeps a project's chats and notes in."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def file_row(path: str, change: str = "modified", symbols=(), added=0, removed=0) -> dict:
    return {"path": path, "change": change, "symbols": sorted(set(symbols))[:100],
            "lines_added": int(added), "lines_removed": int(removed)}


def symbols(text: str) -> list[str]:
    return sorted({a or b for a, b in _SYMBOL.findall(text)})[:100]


def episode(source: str, ref: str, request: str, summary: str = "", **extra) -> dict:
    from .task_loop import kind_of
    row = dict(source=source, source_ref=scrub(ref, 1000), request=scrub(request, 4000),
               title=scrub(request.splitlines()[0] if request else "", 180), summary=scrub(summary),
               started_at="", finished_at="", intent_kind=kind_of(request)[0], decisions=[], measurements=[],
               open_items=[], done_means="", outcome="unknown", commits=[], branch="", files=[])
    row.update(extra)
    return row


def sanitize(value: Any) -> Any:
    if isinstance(value, str):
        return scrub(well_formed(value), 4000)
    if isinstance(value, list):
        return [sanitize(v) for v in value[:MAX_FILES]]
    if isinstance(value, dict):
        return {k: "[REDACTED]" if re.search(r"(?i)password|passwd|secret|token|api[_-]?key|authorization", k)
                else sanitize(v) for k, v in value.items()}
    return value


def json_lines(path: Path, stats: Counter) -> Iterator[dict]:
    with path.open("rb") as stream:
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                return
            if len(line) > MAX_LINE:
                stats["oversize_lines"] += 1
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_LINE + 1)
                continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                stats["malformed_lines"] += 1
                continue
            if isinstance(row, dict):
                yield row


def diff_files(patch: str, roots: list[Path]) -> list[dict]:
    rows = []
    for block in re.split(r"(?m)^diff --git ", patch)[1:]:
        path_match = re.search(r"(?m)^\+\+\+ (?:b/)?(.+)$", block)
        if not path_match or path_match[1] == "/dev/null":
            path_match = re.search(r"(?m)^--- (?:a/)?(.+)$", block)
        if not path_match:
            # Binary diffs still have a path in their diff header.
            path_match = re.match(r"a/.+? b/(.+)\n", block)
        path = relative_path(path_match[1] if path_match else "", roots)
        if not path:
            continue
        change = "deleted" if "+++ /dev/null" in block else "added" if "--- /dev/null" in block else "modified"
        rows.append(file_row(path, change, symbols(block),
                             sum(line.startswith("+") and not line.startswith("+++") for line in block.splitlines()),
                             sum(line.startswith("-") and not line.startswith("---") for line in block.splitlines())))
    return rows[:MAX_FILES]


def git_episodes(root: Path, roots: list[Path], since: str = "") -> Iterator[tuple[str, str, Any]]:
    args = ["log", "--all", "--raw", "--no-abbrev", "--no-renames", "--root", "--diff-merges=first-parent",
            "-z", "--format=%x1e%H%x00%ct%x00%D%x00%B%x00", "--date-order"]
    if since:
        args.append("--since=" + since)
    commits = []
    blobs = set()
    # Raw metadata does not open historic credential contents. Path policy below
    # excludes protected names before any blob size or patch request.
    for block in git(root, *args).split("\x1e"):
        fields = block.strip().split("\0", 4)
        if len(fields) != 5:
            continue
        sha, at, branch, message, raw = fields
        tokens = raw.lstrip("\0\r\n").split("\0")
        files, candidates = [], []
        for index in range(0, len(tokens) - 1, 2):
            meta, path = tokens[index].strip().split(), relative_path(tokens[index + 1], roots)
            if len(meta) != 5 or not path:
                continue
            change = {"A": "added", "D": "deleted"}.get(meta[4], "modified")
            if len(files) < MAX_FILES:
                files.append(file_row(path, change))
                if Path(path).suffix.lower() in (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".cl"):
                    candidates.append((path, meta[2], meta[3]))
                    blobs.update(b for b in (meta[2], meta[3]) if set(b) != {"0"})
        commits.append((sha, at, branch, message, files, candidates))
    sizes = {}
    if blobs:
        for line in git(root, "cat-file", "--batch-check", input_text="\n".join(sorted(blobs)) + "\n").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] == "blob":
                sizes[parts[0]] = int(parts[2])
    for sha, at, branch, message, files, candidates in commits:
        def load(sha=sha, at=at, branch=branch, message=message, files=files, candidates=candidates):
            selected = [path for path, before, after in candidates if max(sizes.get(before, 0), sizes.get(after, 0)) <= 512 * 1024]
            observed = {}
            if selected:
                patch = git(root, "show", "--root", "--diff-merges=first-parent", "--format=", "--no-ext-diff",
                            "--no-renames", "--unified=3", sha, "--", *selected)
                observed = {r["path"]: r for r in diff_files(patch, roots)}
            files = [observed.get(row["path"], row) for row in files]
            # Non-source and oversized blobs retain metadata without reading their
            # contents. Record coverage explicitly: zero counts there are unobserved.
            measurements = [dict(name="diff_files_observed", value=len(observed), unit="files", receipt=sha),
                            dict(name="metadata_files", value=len(files), unit="files", receipt=sha)]
            return episode("git", sha, message.strip(), message.strip(), started_at=iso(int(at)),
                           finished_at=iso(int(at)), branch=scrub(branch, 300), commits=[sha], files=files,
                           measurements=measurements)
        yield sha, sha, load


def edited_from_tool(name: str, args: Any, roots: list[Path], cwd: str) -> list[dict]:
    if not isinstance(args, dict):
        return []
    rows = []
    if name.lower().split(".")[-1] in ("edit", "write", "multiedit", "notebookedit"):
        path = relative_path(args.get("file_path") or args.get("path") or args.get("notebook_path"), roots, cwd)
        if path:
            rows.append(file_row(path, "modified", symbols(str(args.get("new_string") or args.get("content") or ""))))
    command = str(args.get("cmd") or args.get("command") or args.get("input") or "")
    for change, path in _PATCH_PATH.findall(command):
        rel = relative_path(path, roots, cwd)
        if rel:
            rows.append(file_row(rel, {"Add": "added", "Delete": "deleted"}.get(change, "modified"), symbols(command)))
    # Save paths, never command bodies (which frequently contain private text).
    patterns = (
        r"(?:write_text|write_bytes|open)\(\s*['\"]([^'\"\n]+)['\"]\s*,\s*['\"](?:w|a|wb|ab)",
        r"(?:Path\(\s*['\"]([^'\"\n]+)['\"]\s*\)\.(?:write_text|write_bytes))",
        r"(?:Set-Content|Add-Content|Out-File)\s+(?:-LiteralPath\s+|-Path\s+)?['\"]?([^\s'\";|]+)",
        r"(?:^|\s)(?<![>\d])>{1,2}\s*['\"]?([^\s'\";|]+)",
    )
    for pattern in patterns:
        for path in re.findall(pattern, command, re.I):
            rel = relative_path(path, roots, str(args.get("workdir") or args.get("cwd") or cwd))
            if rel and rel not in ("NUL", "/dev/null"):
                rows.append(file_row(rel))
    return rows


def merge_files(rows: list[dict]) -> list[dict]:
    merged = {}
    for row in rows:
        path = row.get("path")
        if not path:
            continue
        if path in merged:
            row["symbols"] = sorted(set(row.get("symbols", [])) | set(merged[path].get("symbols", [])))[:100]
        merged[path] = row
        if len(merged) >= MAX_FILES:
            break
    return list(merged.values())


def _request_topics(text):
    terms = set(re.findall(r'[^\W_]+', text.casefold()[:1500]))
    groups = ({'harness', 'coach', 'benchmark', 'continuation'},
              {'ui', 'frontend', 'layout', 'interface'}, {'memory', 'briefing'},
              {'chat', 'conversation', 'streaming'}, {'trailer', 'cinematic', 'film'},
              {'laya', 'vision'}, {'release', 'sealed'}, {'mod', 'mods', 'plugin'})
    return {i for i, group in enumerate(groups) if terms & group}


def session_episode(path: Path, source: str, roots: list[Path], stats: Counter, *, split=False):
    requests, files, commits = [], [], set()
    parts, topics = [], set()
    summary = fallback_summary = cwd = branch = started = finished = ""
    # The folder a chat began in says whose project it is. A Claude Code file that lost those lines keeps its folder's name.
    relevant = source == "claude-code" and path.parent.name in {claude_folder(root) for root in roots}
    placed = False
    provider, places = "", set()  # where each turn's model ran (chat_sharing's names)
    seen_requests = set()

    def finish():
        substantive = [r for r in requests if len(r) >= 80]
        primary = (substantive or requests)[-1]
        main = primary if len(primary) <= 3000 else primary[:1500] + "\n…\n" + primary[-1490:]
        earlier = [r for r in requests if r != primary]
        request = main
        if earlier:
            allowance = max(1, (3990 - len(main)) // len(earlier))
            request += "\n" + "\n".join(r[:allowance] for r in earlier)
        ref = str(path.resolve()) + ('#topic-' + digest(requests[0])[:16] if parts else '')
        return episode(source, ref, request, summary or fallback_summary,
                       started_at=started, finished_at=finished, branch=scrub(branch, 300),
                       title=scrub(primary.splitlines()[0], 180), files=merge_files(files), commits=sorted(commits)[:100],
                       measurements=[dict(name="requests_seen", value=len(requests) if split else len(seen_requests),
                                          unit="requests", receipt=str(path.resolve()))])

    def add_request(body):
        nonlocal requests, files, commits, summary, fallback_summary, topics, started
        request = request_text(body)
        identity = digest(request)
        if request and identity not in seen_requests:
            new_topics = _request_topics(request)
            transition = len(request) >= 80 or re.match(r'(?i)^(?:now|next|switch|instead)\b', request)
            if split and requests and summary and transition and new_topics and topics and not new_topics & topics:
                parts.append(finish())
                requests, files, commits = [], [], set()
                summary = fallback_summary = ''
                started = finished
                topics = set()
            topics.update(new_topics)
            seen_requests.add(identity)
            requests.append(request)
            if len(requests) > MAX_ITEMS:
                del requests[1]  # retain the opening ask and recent work, not only the first forty turns
    for row in json_lines(path, stats):
        kind = row.get("type")
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if kind in ("session_meta", "turn_context"):
            cwd = str(payload.get("cwd") or cwd)
            if kind == "session_meta":
                relevant = in_repo(cwd, roots)
                if not relevant:
                    return None
            branch = str((payload.get("git") or {}).get("branch") or branch)
            provider = str(payload.get("model_provider") or provider)
            if kind == "turn_context" and payload.get("model"):
                places.add(place(payload["model"], source, provider))
        cwd = str(row.get("cwd") or cwd)
        if source == "claude-code" and cwd and not placed:
            placed, relevant = True, in_repo(cwd, roots)
            if not relevant:
                return None
        branch = str(row.get("gitBranch") or branch)
        at = row.get("timestamp")
        if at:
            started = started or iso(at)
            finished = iso(at)
        message = row.get("message") if isinstance(row.get("message"), dict) else {}
        role = message.get("role") if source == "claude-code" else payload.get("role")
        body = message.get("content") if source == "claude-code" else payload.get("content")
        if (kind == "user" and source == "claude-code") or (kind == "response_item" and role == "user"):
            add_request(body)
        if role == "assistant":
            model = str(message.get("model") or "")
            if model and not model.startswith("<"):  # "<synthetic>" is Claude Code's own note, nobody's answer
                places.add(place(model, source))
            text = content(body).strip()
            if text:
                fallback_summary = scrub(text)
                if source == "claude-code" or payload.get("phase") == "final_answer":
                    summary = fallback_summary
        if kind == "event_msg":
            if payload.get("type") == "user_message":
                add_request(payload.get("message"))
            elif payload.get("type") == "agent_message" and payload.get("phase") == "final_answer":
                summary = scrub(payload.get("message"))
            elif payload.get("type") == "task_complete":
                summary = scrub(payload.get("last_agent_message") or summary)
        for part in body if isinstance(body, list) else []:
            if isinstance(part, dict) and part.get("type") == "tool_use":
                files.extend(edited_from_tool(str(part.get("name", "")), part.get("input"), roots, cwd))
            elif isinstance(part, dict) and part.get("type") == "tool_result":
                commits.update(_COMMIT.findall(content(part.get("content"))))
        if kind == "response_item" and payload.get("type") in ("function_call", "custom_tool_call"):
            args = payload.get("arguments") or payload.get("input") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"input": args}
            files.extend(edited_from_tool(str(payload.get("name", "")), args, roots, cwd))
            # Codex's tools may be called inside a JavaScript orchestration cell.
            if isinstance(args, dict):
                script = str(args.get("input", ""))
                for embedded in re.findall(r'''["']?(?:cmd|command)["']?\s*:\s*("(?:\\.|[^"\\])*")''', script):
                    try:
                        files.extend(edited_from_tool("exec_command", {"cmd": json.loads(embedded)}, roots, cwd))
                    except ValueError:
                        pass
                for embedded in re.findall(r'''(?:tools\.)?apply_patch\(\s*("(?:\\.|[^"\\])*")''', script):
                    try:
                        files.extend(edited_from_tool("apply_patch", {"input": json.loads(embedded)}, roots, cwd))
                    except ValueError:
                        pass
        if kind == "response_item" and payload.get("type") in ("function_call_output", "custom_tool_call_output"):
            commits.update(_COMMIT.findall(str(payload.get("output", ""))))
        # Bounded accumulation even for a multi-day transcript.
        if len(files) > MAX_FILES * 2:
            files = merge_files(files)
    if not requests or not relevant:
        return None
    parts.append(finish())
    for part in parts:  # one turn on this PC keeps the whole chat here
        part["places"] = sorted(places or {place("", source, provider) if provider else UNKNOWN})
    return parts if split else parts[-1]


def read_json(path: Path) -> dict:
    if path.stat().st_size > MAX_FILE:
        raise ValueError("oversized JSON")
    value = json.loads(path.read_bytes())
    return value if isinstance(value, dict) else {}


def connected_episode(data: dict, ref: str, roots: list[Path]) -> dict | None:
    request = request_text(data.get("taskText") or data.get("message") or data.get("request"))
    compartment = data.get("compartment") if isinstance(data.get("compartment"), dict) else {}
    history = compartment.get("history") if isinstance(compartment.get("history"), dict) else {}
    if not request:
        messages = history.get("messagesDelta") or compartment.get("messages") or history.get("appendedMessages") or []
        if isinstance(messages, list):
            request = next((request_text(m.get("content") or m.get("text")) for m in reversed(messages)
                            if isinstance(m, dict) and m.get("role") == "user"), "")
    if not request:
        return None
    result = data.get("result") if isinstance(data.get("result"), dict) else data
    receipt = compartment.get("turnReceipt") or {}
    summary = result.get("reply") or result.get("output") or receipt.get("finalMessage") or receipt.get("assistantMessage") or ""
    files = []
    for item in data.get("filesChanged") or receipt.get("changedFiles") or []:
        path = relative_path(item.get("path") if isinstance(item, dict) else item, roots,
                             str(data.get("workspaceRoot") or compartment.get("cwd") or ""))
        if path:
            files.append(file_row(path))
    state = str(data.get("state") or data.get("status") or "")
    outcome = {"completed": "done", "done": "done", "failed": "failed", "error": "failed",
               "cancelled": "partial", "interrupted": "partial"}.get(state, "unknown")
    measures = []
    if result.get("elapsedMs") is not None:
        measures.append(dict(name="elapsed", value=result["elapsedMs"], unit="ms", receipt=scrub(ref, 1000)))
    ran = {"places": [place(data.get("model"), str(data["app"]), data.get("modelProvider"))]} if data.get("app") else {}
    return episode("neyvia-run", ref, request, str(summary), files=merge_files(files), outcome=outcome, **ran,
                   started_at=iso(data.get("startedAt")), finished_at=iso(data.get("completedAt") or data.get("updatedAt")),
                   measurements=measures)


def conversation_requests(live: Path) -> dict[str, str]:
    """Resolve compact chat-result references, without opening the writable store API."""
    database = live / ".agent_control" / "crashproof.sqlite3"
    if not database.exists():
        return {}
    requests, pending = {}, {}
    with closing(sqlite3.connect(database_address(database), uri=True, timeout=10)) as db:
        db.execute("PRAGMA query_only=ON")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_turns'").fetchone():
            return {}
        for turn, conversation, role, text in db.execute(
                "SELECT turn_id,conversation_id,role,content FROM conversation_turns ORDER BY conversation_id,created_at,rowid"):
            if role == "user":
                pending[conversation] = request_text(text)
            if pending.get(conversation):
                requests[turn] = pending[conversation]
    return requests


def result_episode(path: Path, roots: list[Path], requests: dict[str, str]) -> dict | None:
    data = read_json(path)
    compartment = data.get("compartment") or {}
    ref = compartment.get("windowRef") or data.get("conversationPersistence") or compartment.get("history") or {}
    if isinstance(ref, dict) and requests.get(ref.get("turnId")):
        data["taskText"] = requests[ref["turnId"]]
    return connected_episode(data, "chat-result:" + path.stem, roots)


def markdown_episode(path: Path, source: str) -> dict:
    with path.open("rb") as stream:
        text = stream.read(MAX_FILE).decode("utf-8-sig", "replace")
    title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.strip()), path.stem)
    decisions, open_items, done = [], [], []
    for heading, body in re.findall(r"(?m)^#{1,6}\s+([^\n]+)\n([\s\S]*?)(?=^#{1,6}\s|\Z)", text):
        section = scrub(heading + ": " + " ".join(body.split()), 800)
        (open_items if re.search(r"(?i)todo|open|next|remaining|pending|block|T[1-5]\b", heading) else decisions).append(section)
    for line in text.splitlines():
        if re.search(r"(?i)done when|acceptance|done means", line):
            done.append(scrub(line, 500))
        if re.match(r"\s*[-*]\s+\[ \]", line):
            open_items.append(scrub(line, 500))
    return episode(source, str(path.resolve()), title, scrub(text),
                   started_at=iso(path.stat().st_mtime), finished_at=iso(path.stat().st_mtime),
                   decisions=decisions[:MAX_ITEMS], open_items=open_items[:MAX_ITEMS], done_means="\n".join(done)[:2000],
                   files=[file_row(p) for p in dict.fromkeys(re.findall(
                       r'(?:src|web|scripts|manuals)/[\w./-]+\.(?:py|tsx?|jsx?|cl)\b', text))][:100])


class Backfill:
    """Checkpoints are committed only after a sanitized episode is durably staged."""

    def __init__(self, root: Path, *, home: Path | None = None, dry_run=False, since="", use_store=True):
        self.root = root.resolve()
        self.home = home or Path.home()
        self.repo_id, self.roots = repository(self.root)
        from .task_memory import storage_directory
        self.directory = storage_directory(home=home)
        self.archive = self.directory / ("backfill-" + self.repo_id + ".jsonl")
        self.dry_run, self.since = dry_run, since
        self.since_at = timestamp(since) if since else 0
        self.stats = {s: Counter() for s in SOURCES}
        self.store = None
        if use_store:
            try:
                self.store = importlib.import_module("grant_agent.task_memory")
            except ModuleNotFoundError as exc:
                if exc.name != "grant_agent.task_memory":
                    raise
        if not dry_run:
            self.directory.mkdir(parents=True, exist_ok=True)
        checkpoint = self.directory / ("backfill-" + self.repo_id + ".sqlite3")
        if not dry_run:
            sound(checkpoint, self.directory)  # how far it was: it reads the history again
        self.db = sqlite3.connect(":memory:" if dry_run else checkpoint)
        use_wal(self.db)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS checkpoints(source TEXT, ref TEXT, fingerprint TEXT, PRIMARY KEY(source,ref));
            CREATE TABLE IF NOT EXISTS staged(id TEXT PRIMARY KEY, source TEXT, ref TEXT, payload TEXT, delivered TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS preview_fts USING fts5(id UNINDEXED, title, request, summary, details);
        """)
        # Reapply current redaction rules to older checkpoints as they evolve.
        # A changed payload is redelivered; the source miners need not be rerun.
        for identity, payload in self.db.execute("SELECT id,payload FROM staged").fetchall():
            row = sanitize(json.loads(payload))
            clean = json.dumps(row, ensure_ascii=False, sort_keys=True)
            if clean != payload:
                self.db.execute("UPDATE staged SET payload=?,delivered=NULL WHERE id=?", (clean, identity))
                self.db.execute("DELETE FROM preview_fts WHERE id=?", (identity,))
                self.db.execute("INSERT INTO preview_fts VALUES(?,?,?,?,?)", (identity, row["title"], row["request"], row["summary"],
                                json.dumps([row["decisions"], row["open_items"], row["files"]], ensure_ascii=False)))
        self.db.commit()

    def read_by_these_parsers(self, done=False) -> bool:
        """Whether every chat was read since the way of reading them last changed; ``done`` records that they were. Until
        then older files count too, however long ago the last import ran."""
        now = json.dumps(PARSER_VERSIONS, sort_keys=True)
        if done:
            self.db.execute("INSERT OR REPLACE INTO checkpoints VALUES('parsers','',?)", (now,))
            self.db.commit()
        return self.db.execute("SELECT 1 FROM checkpoints WHERE source='parsers' AND fingerprint=?", (now,)).fetchone() is not None

    def close(self):
        self.db.close()

    def accept(self, source: str, ref: str, fingerprint: str, load):
        stats = self.stats[source]
        stats["seen"] += 1
        old = self.db.execute("SELECT fingerprint FROM checkpoints WHERE source=? AND ref=?", (source, ref)).fetchone()
        versioned = PARSER_VERSIONS.get(source, VERSION) + fingerprint
        if old and old[0] == versioned:
            stats["unchanged"] += 1
            return
        try:
            row = load()
        except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired):
            # Do not print exception text: parsers can include private input in it.
            stats["errors"] += 1
            return
        rows = row if isinstance(row, list) else [row] if row else []
        if rows and self.since_at and all(timestamp(r.get("finished_at") or r.get("started_at")) < self.since_at for r in rows):
            stats["before_since"] += 1
            return
        for row in rows:
            part_ref = row.get('source_ref') or ref
            row["repo_id"] = self.repo_id
            # Scrub ALL fields, including paths, refs, symbols, decisions and receipts.
            row = sanitize(row)
            identity = digest(source + "\0" + part_ref)
            encoded = json.dumps(row, ensure_ascii=False, sort_keys=True)
            self.db.execute("INSERT INTO staged VALUES(?,?,?,?,NULL) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,delivered=NULL",
                            (identity, source, part_ref, encoded))
            self.db.execute("DELETE FROM preview_fts WHERE id=?", (identity,))
            self.db.execute("INSERT INTO preview_fts VALUES(?,?,?,?,?)", (identity, row["title"], row["request"], row["summary"],
                            json.dumps([row["decisions"], row["open_items"], row["files"]], ensure_ascii=False)))
            stats["staged"] += 1
        if not rows:
            stats["no_request_or_unrelated"] += 1
        self.db.execute("INSERT OR REPLACE INTO checkpoints VALUES(?,?,?)", (source, ref, versioned))
        self.db.commit()

    def accept_file(self, source: str, path: Path, load):
        try:
            stat = path.stat()
            if self.since_at and stat.st_mtime < self.since_at:
                self.stats[source]["before_since"] += 1
                return
            self.accept(source, str(path.resolve()), f"{stat.st_size}:{stat.st_mtime_ns}", load)
        except OSError:
            self.stats[source]["errors"] += 1

    def mine(self, plans: Path | None = None):
        jobs = list(git_episodes(self.root, self.roots, self.since))
        # Read independent commit diffs concurrently, in bounded batches. Database
        # checkpoint writes stay on this thread; unchanged commits do no diff work.
        with ThreadPoolExecutor(max_workers=4) as pool:
            for offset in range(0, len(jobs), 4):
                batch = []
                for ref, fingerprint, load in jobs[offset:offset + 4]:
                    old = self.db.execute("SELECT fingerprint FROM checkpoints WHERE source='git' AND ref=?", (ref,)).fetchone()
                    future = None if old and old[0] == VERSION + fingerprint else pool.submit(load)
                    batch.append((ref, fingerprint, future))
                for ref, fingerprint, future in batch:
                    self.accept("git", ref, fingerprint, future.result if future else lambda: None)
                    if self.stats["git"]["seen"] % 100 == 0:
                        print(json.dumps({"progress": "git", "counts": self.stats["git"]}), flush=True)
        print(json.dumps({"progress": "git", "counts": self.stats["git"]}), flush=True)
        self.mine_sessions()
        live = self.roots[0]
        database = live / ".agent_control" / "connected_chats.sqlite3"
        if database.exists():
            with closing(sqlite3.connect(database_address(database), uri=True, timeout=10)) as db:
                db.execute("PRAGMA query_only=ON")
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ("connected_session_runs", "runs"):
                    if table not in tables:
                        continue
                    for (raw,) in db.execute("SELECT data FROM " + table):
                        try:
                            data = json.loads(raw)
                        except ValueError:
                            self.stats["neyvia-run"]["malformed_rows"] += 1
                            continue
                        ref = table + ":" + str(data.get("runId") or data.get("id") or digest(raw))
                        self.accept("neyvia-run", ref, digest(raw), lambda d=data, r=ref: connected_episode(d, r, self.roots))
        results = live / ".agent_control" / "chat_runs" / "results"
        requests = conversation_requests(live)
        for path in sorted(results.glob("*.json")):
            self.accept_file("neyvia-run", path, lambda p=path: result_episode(p, self.roots, requests))
        for path in sorted((plans or self.root.parent / "plans").glob("*.md")):
            self.accept_file("plan", path, lambda p=path: markdown_episode(p, "plan"))
        for root in self.roots:
            for path in sorted((self.home / ".claude" / "projects" / claude_folder(root) / "memory").glob("*.md")):
                self.accept_file("note", path, lambda p=path: markdown_episode(p, "note"))

    def mine_sessions(self):
        """Incremental local transcripts only; no live-tree or credential reads."""
        for path in sorted((self.home / ".claude" / "projects").glob("*/*.jsonl")):
            self.accept_file("claude-code", path, lambda p=path: session_episode(p, "claude-code", self.roots, self.stats["claude-code"], split=True))
            if self.stats["claude-code"]["seen"] and self.stats["claude-code"]["seen"] % 50 == 0:
                print(json.dumps({"progress": "claude-code", "counts": self.stats["claude-code"]}), flush=True)
        print(json.dumps({"progress": "claude-code", "counts": self.stats["claude-code"]}), flush=True)
        for path in sorted((self.home / ".codex" / "sessions").rglob("*.jsonl")):
            self.accept_file("codex", path, lambda p=path: session_episode(p, "codex", self.roots, self.stats["codex"], split=True))
        print(json.dumps({"progress": "codex", "counts": self.stats["codex"]}), flush=True)

    def export(self):
        if self.dry_run:
            return
        # Atomic replacement recovers from a crash during export, with one line per
        # source/ref. SQLite remains the authoritative resumable checkpoint.
        temporary = self.archive.with_suffix(".jsonl.tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for (payload,) in self.db.execute("SELECT payload FROM staged ORDER BY source,ref"):
                stream.write(payload + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.archive)

    def deliver(self):
        if self.dry_run or self.store is None:
            return
        record = self.store.record_episode
        parameters = inspect.signature(record).parameters
        def write(payload):
            row = json.loads(payload)
            files = row.pop("files")
            kwargs = dict(row)
            for name in ("root", "repo_root", "project_root"):
                if name in parameters:
                    kwargs[name] = self.root
            if "episode" in parameters:
                kwargs = {k: v for k, v in kwargs.items() if k in ("root", "repo_root", "project_root")}
                kwargs["episode"] = {**row, "files": files}
            elif not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
                kwargs = {k: v for k, v in kwargs.items() if k in parameters}
            if "files" in parameters:
                kwargs["files"] = files
            result = record(**kwargs)
            if "files" not in parameters and "episode" not in parameters:
                episode_id = result.get("id") if isinstance(result, dict) else result
                upsert = self.store.upsert_episode_files
                file_kwargs = {"episode_id": episode_id, "files": files}
                for name in ("root", "repo_root", "project_root"):
                    if name in inspect.signature(upsert).parameters:
                        file_kwargs[name] = self.root
                upsert(**file_kwargs)
            return row["source"]

        # Each episode is an independent upsert. Four readers overlap git identity
        # checks in T1; SQLite still serializes its short transactions. Only this
        # thread touches the checkpoint connection.
        retry = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            pending = {pool.submit(write, payload): (identity, digest(payload), json.loads(payload)["source"])
                       for identity, payload, delivered in self.db.execute("SELECT id,payload,delivered FROM staged").fetchall()
                       if delivered != digest(payload)}
            for future in as_completed(pending):
                identity, checksum, source = pending[future]
                try:
                    future.result()
                except Exception:  # concurrent SQLite writers can lose a lock upgrade
                    retry.append((identity, source))
                    continue
                self.db.execute("UPDATE staged SET delivered=? WHERE id=?", (checksum, identity))
                self.db.commit()
                self.stats[source]["delivered"] += 1
                completed = sum(s["delivered"] for s in self.stats.values())
                if completed % 100 == 0:
                    print(json.dumps({"progress": "delivery", "episodes": completed}), flush=True)
        # Retry after the competing writers finish. This also leaves permanent
        # failures undelivered for a future resume, with an explicit error count.
        for identity, source in retry:
            self.stats[source]["retries"] += 1
            payload = self.db.execute("SELECT payload FROM staged WHERE id=?", (identity,)).fetchone()[0]
            try:
                write(payload)
            except Exception as exc:
                self.stats[source]["errors"] += 1
                self.stats[source]["error_" + type(exc).__name__] += 1
                continue
            self.db.execute("UPDATE staged SET delivered=? WHERE id=?", (digest(payload), identity))
            self.db.commit()
            self.stats[source]["delivered"] += 1

    def search(self, query: str, limit: int = 5) -> list[dict]:
        """FTS5 preview of the private handoff; T1 owns the production search API."""
        words = re.findall(r"[\w]+", query.lower())[:30]
        words = [w for w in words if w not in {"the", "a", "an", "of", "to", "and"}]
        if not words:
            return []
        match = " OR ".join('"' + w + '"' for w in words)
        rows = self.db.execute("SELECT s.payload FROM preview_fts f JOIN staged s ON s.id=f.id "
                               "WHERE preview_fts MATCH ? ORDER BY bm25(preview_fts,0,5,3,1,0.5) LIMIT ?", (match, limit))
        return [json.loads(r[0]) for r in rows]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--since", default="", help="ISO date/time (git and episodes); exclusive older history is skipped")
    parser.add_argument("--dry-run", action="store_true", help="parse and count without writing any output or checkpoints")
    parser.add_argument("--plans", type=Path)
    parser.add_argument("--query", action="append", default=[], help="show up to five private handoff search hits")
    args = parser.parse_args(argv)
    if args.since and not timestamp(args.since):
        parser.error("--since must be an ISO date or timestamp")
    started = time.monotonic()
    backfill = Backfill(args.repo, dry_run=args.dry_run, since=args.since)
    try:
        backfill.mine(args.plans)
        backfill.export()
        backfill.deliver()
        print(json.dumps({"mode": "dry-run" if args.dry_run else "store" if backfill.store else "jsonl-handoff",
                          "seconds": round(time.monotonic() - started, 3), "counts": backfill.stats,
                          "episodes": backfill.db.execute("SELECT count(*) FROM staged").fetchone()[0],
                          "handoff": str(backfill.archive) if not args.dry_run else None}, sort_keys=True))
        for query in args.query:
            print(json.dumps({"query": query, "search": "handoff-preview", "top5": [
                {k: row[k] for k in ("source", "source_ref", "title")} for row in backfill.search(query)]}, ensure_ascii=True))
        return 1 if any(s["errors"] for s in backfill.stats.values()) else 0
    finally:
        backfill.close()


if __name__ == "__main__":
    raise SystemExit(main())
