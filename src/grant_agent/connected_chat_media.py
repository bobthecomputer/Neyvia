"""Authenticated media referenced by an existing public chat message.

No arbitrary path endpoint, remote URL fetches, or source-store modifications.
"""
from __future__ import annotations
import base64
import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Iterator
from urllib.parse import quote, unquote

MAX_MEDIA_BYTES = 24 * 1024 * 1024
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml", ".pdf": "application/pdf",
         ".txt": "text/plain", ".md": "text/plain", ".html": "text/html",
         ".csv": "text/csv", ".zip": "application/zip",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
# An SVG opened on its own is a page of this service's address. Without this its script would run there, signed in.
PICTURE_POLICY = "sandbox; default-src 'none'; style-src 'unsafe-inline'"


def media_refs(content, text: str) -> list[str]:
    refs = []
    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if value.get("type") in {"image", "input_image", "image_url"}:
                source = value.get("source") or {}
                url = value.get("image_url") or value.get("url")
                if isinstance(url, dict):
                    url = url.get("url")
                if isinstance(url, str):
                    refs.append(url)
                if isinstance(source, dict) and source.get("type") == "base64" and source.get("media_type") in set(TYPES.values()):
                    refs.append(f"data:{source['media_type']};base64,{source.get('data', '')}")
    visit(content)
    refs.extend(match[0] or match[1] for match in re.findall(r'!?\[[^\[\]\n]*\]\((?:<([^>]+)>|([^\s)]+))(?:\s+"[^"]*")?\)', text))
    refs.extend(re.findall(r'<image\b[^>]*\bpath="([^"]+)"', text))
    return list(dict.fromkeys(ref for ref in refs if ref and not ref.startswith(("http:", "https:"))))[:30]


def local_files(ref: str, project=None) -> Iterator[Path]:
    """The files on this PC a picture link in a chat can mean, the likeliest first.

    A link holds its path as typed or percent-encoded. One that names another server is left out before anything is
    looked up: on Windows, only asking for it signs in there with the person's Windows account."""
    from .caller_paths import on_other_server
    raw = _address_path(ref)
    texts = (raw, unquote(raw)) if raw == ref else (unquote(raw), raw)
    if raw != ref and (server := re.match(r"[^/\\:%~]+(?=/)", raw)) and server[0] not in (".", ".."):
        # file://server/share/x.png. Agents also write file://Users/me/x.png with a slash too few, or a relative path.
        texts = (("//" if os.name == "nt" else "/") + unquote(raw), *texts)
    for text in dict.fromkeys(texts):
        path = Path(_without_slash(text))
        if not path.is_absolute():
            if not project:
                continue
            path = Path(project) / path
        if not any(on_other_server(value, lambda: [project] if project else []) for value in (text, path)):
            yield path


def _address_path(ref: str) -> str:
    if ref[:7].lower() != "file://":
        return ref
    return ref[16:] if ref[7:17].lower() == "localhost/" else ref[7:]


def _without_slash(text: str) -> str:
    return text[1:] if re.match(r"^/[A-Za-z]:[\\/]", text) else text


def plain_path(ref: str) -> str:
    """The path a reference spells, by its text alone: a file:// address (Codex records the pictures it opens as one)
    is decoded, anything else stays as it is, because a real file name may hold a percent sign."""
    raw = _address_path(ref)
    return ref if raw == ref else _without_slash(unquote(raw))


def _agent_folders(project) -> list[str]:
    """Where agents put what they make: the chat's own project, the temporary folder and the agents' own folders."""
    from .caller_paths import _holds_home
    home = Path.home()
    folders = [tempfile.gettempdir(), *(["/tmp"] if os.name != "nt" else []), os.environ.get("CODEX_HOME") or home / ".codex",
               os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude", home / ".neyvia"]
    if os.environ.get("NEYVIA_UI_STATE_ROOT"):
        folders.append(Path(os.environ["NEYVIA_UI_STATE_ROOT"]) / ".agent_control")  # pictures made with Neyvia's own tools
    if project and Path(project).is_absolute():
        own = Path(project)
        parts = own.parts
        if ".claude" in parts and parts[parts.index(".claude"):][1:2] == ("worktrees",):
            own = Path(*parts[:parts.index(".claude")])  # a worktree of the project
        if not _holds_home(own):
            folders.append(own)
    return [os.path.normcase(os.path.realpath(folder)) for folder in folders]


def agent_places(project=None) -> tuple[str, ...]:
    """The folders for in_agent_place, for a caller that asks about many files at once."""
    return tuple(os.path.join(folder, "") for folder in _agent_folders(project))


def in_agent_place(path, project=None, folders: tuple[str, ...] | None = None) -> bool:
    """Whether this very file lies where agents work. A link counts as the file it points to."""
    folders = agent_places(project) if folders is None else folders
    try:
        return os.path.normcase(os.path.realpath(path)).startswith(folders)
    except (OSError, ValueError):  # not a name this disk can hold
        return False


def shows_by_itself(ref: str, project=None) -> bool:
    """Whether a picture that an agent's own words point at may load without the person asking for it.

    A web page or a document can make an agent write any address, so its words are no reason to open a private photo.
    Pictures from the places agents work in show at once; any other stays a file the person can open. One address can be
    read in two ways ("%2e%2e"), so this judges the file it really opens, and a reader checks in_agent_place again."""
    path = named_file(ref, project)
    return path is not None and in_agent_place(path, project)


def named_file(ref: str, project=None) -> str | None:
    """The full path of the file a reference means, for a control that opens it."""
    paths = list(local_files(ref, project))
    for path in paths:
        try:
            if path.is_file():
                return str(path)
        except (OSError, ValueError):  # not a name this disk can hold
            continue
    return str(paths[0]) if paths else None


def descriptors(identity: str, refs: list[str]) -> list[dict]:
    result = []
    for ref in refs:
        data_image = re.match(r"^data:image/(png|jpeg|webp|gif);base64,", ref)
        suffix = Path(ref).suffix.lower()
        if not data_image and suffix not in TYPES:
            continue
        token = hashlib.sha256(ref.encode()).hexdigest()
        result.append({"id": token, "label": "Attached image" if data_image else Path(unquote(ref).replace('\\', '/')).name,
                       "kind": "image" if data_image or TYPES.get(suffix, "").startswith("image/") else "file",
                       "url": f"/api/connected-chat-media?chat={quote(identity, safe='')}&media={token}"})
    return result


def read_media(identity: str, media_id: str, root=None) -> tuple[bytes, str, str]:
    from .external_chat_inventory import resolve_external_chat, _codex_messages, _claude_messages
    if not re.fullmatch(r"[0-9a-f]{64}", media_id):
        raise ValueError("Invalid chat media identity")
    row = resolve_external_chat(identity, root)
    reader = {"codex": _codex_messages, "claude-code": _claude_messages}.get(row["app"])
    if not reader:
        raise FileNotFoundError("Media is not available for this source")
    for message in reader(Path(row["_sourcePath"])):
        for ref in message.get("_mediaRefs", []):
            if hashlib.sha256(ref.encode()).hexdigest() != media_id:
                continue
            if ref.startswith("data:"):
                match = re.fullmatch(r"data:(image/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\s]+)", ref)
                if not match or len(match[2]) > MAX_MEDIA_BYTES * 4 // 3 + 16:
                    raise ValueError("Unsupported or oversized inline image")
                return base64.b64decode(re.sub(r"\s+", "", match[2]), validate=True), match[1], "image"
            project = str(row.get("project") or "")
            project = project if Path(project).is_absolute() else None
            for path in local_files(ref, project):
                content_type = TYPES.get(path.suffix.lower())
                # A picture loads with the chat, any other file only when the person presses it.
                if message.get("role") == "assistant" and (content_type or "").startswith("image/") and not in_agent_place(path, project):
                    continue
                if content_type and path.is_file() and path.stat().st_size <= MAX_MEDIA_BYTES:
                    return path.read_bytes(), content_type, path.name
            raise FileNotFoundError("Referenced media is missing or too large")
    raise FileNotFoundError("Media is not referenced by this chat")
