"""Line-anchored edits, adapted from oh-my-pi's hashline mode (can1357/oh-my-pi, crates/pi-edit).

``workspace.read`` with ``numbered: true`` returns ``[path#TAG]`` and ``N:text`` rows. ``TAG`` is a 4-hex snapshot
tag of the whole file (trailing whitespace ignored). ``workspace.edit`` takes that tag and edits by the original
line numbers, never hunk-shifted, so the model never counts characters or reproduces old text exactly:
replace N..M, insert before/after N, delete N..M. A stale tag is recovered when every anchored line still
exists once in the file (``anchorText``) and is otherwise rejected with the current lines around each anchor.
Lines the tagged read never displayed are rejected once with their actual content, then count as seen.

The 4-hex tag is a handle the model copies, not the precondition. Every numbered read and every edit reply
records the full SHA-256 of the content it displayed (and the content itself) under ``.agent_control/edit_snapshots``;
an edit applies only when the file's current full hash is the one that was observed under that tag. Two contents
whose 16-bit tags collide (``value = 212`` and ``value = 570`` both tag 1D46) therefore never pass as "unchanged":
the edit takes the stale path, remapped from the recorded snapshot or refused.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from .plain_names import loses, mark

TAG_PATTERN = r"^[0-9A-Fa-f]{4}$"
OPS = ("replace", "insert_after", "insert_before", "delete")
CONTEXT = 2
REVEAL_CAP = 40


def _content_digest(text: str) -> bytes:
    digest = hashlib.sha256()
    for line in text.replace("\r\n", "\n").split("\n"):
        digest.update(line.rstrip(" \t\r").encode("utf-8") + b"\n")
    return digest.digest()


def file_tag(text: str) -> str:
    """The 4-hex handle shown in [path#TAG]; a convenience for the model, never the write precondition."""
    return f"{int.from_bytes(_content_digest(text)[:2], 'big'):04X}"


def content_hash(text: str) -> str:
    """The full snapshot hash the edit precondition binds to (same normalisation as the tag)."""
    return _content_digest(text).hex()


def decoded(raw: bytes) -> tuple[str, str]:
    """(text, newline to write it back with), read in the format the file is stored in, which the writer keeps. Only a file whose every line ends in CRLF is worked on as LF. With mixed
    endings each line keeps its own: one stray CRLF line used to turn a whole shell script into CRLF, and it no longer ran."""
    from .text_encoding import read
    text = read(raw)[0]
    if 0 < text.count("\r\n") == text.count("\n"):
        return text.replace("\r\n", "\n"), "\r\n"
    return text, "\n"


SNAPSHOT_TEXT_CAP = 1024 * 1024


def split_lines(text: str) -> list[str]:
    return text.split("\n")


def numbered_view(text: str, start: int = 1, end: int | None = None) -> str:
    lines = split_lines(text)
    end = len(lines) if end is None else min(end, len(lines))
    return "\n".join(f"{index}:{lines[index - 1]}" for index in range(max(1, start), end + 1))


def _letters(relative: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", relative)[-80:]


def _slug(relative: str) -> str:
    """Two files with the same content whose names differ only in letters that are not plain have a record each."""
    return mark(relative) + "-" + _letters(relative) if loses(relative) else _letters(relative)


def _seen_path(root: Path, relative: str, tag: str, sha256: str = "") -> Path:
    # One record per (tag, full hash): contents whose 4-hex tags collide never share a record.
    key = f"{tag.upper()}-{sha256[:16]}" if sha256 else tag.upper()
    return Path(root) / ".agent_control" / "edit_snapshots" / f"{key}-{_slug(relative)}.json"


def record_seen(root: Path, relative: str, tag: str, start: int, end: int, text: str | None = None) -> None:
    """Record that lines start..end of ``text`` (tag ``tag``) were displayed; the record binds the full content hash."""
    sha256 = content_hash(text) if text is not None else ""
    from .project_privacy import clear_way, read_plain
    path = clear_way(_seen_path(root, relative, tag, sha256))  # its name follows from the file, so a project can bring a link
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(read_plain(path, 64_000_000))
        ranges = [tuple(r) for r in data.get("seen", [])]
        snapshot = data.get("snapshot")
    except (OSError, ValueError):
        ranges, snapshot = [], None
    ranges.append((int(start), int(end)))
    if text is not None and len(text) <= SNAPSHOT_TEXT_CAP:
        snapshot = text.replace("\r\n", "\n")
    path.write_text(json.dumps({"path": relative, "tag": tag.upper(), "sha256": sha256, "seen": sorted(set(ranges)),
                                "snapshot": snapshot}), encoding="utf-8")


def observed_records(root: Path, relative: str, tag: str) -> list[dict]:
    """Every record of a read or edit reply that showed this file under ``tag`` (several when tags collided)."""
    folder = Path(root) / ".agent_control" / "edit_snapshots"
    found = []
    from .project_privacy import read_plain
    for path in sorted(folder.glob(f"{tag.upper()}-*{_letters(relative)}.json")) if folder.is_dir() else []:
        try:
            data = json.loads(read_plain(path, 64_000_000))
        except (OSError, ValueError):
            continue
        if data.get("path") == relative and str(data.get("tag", "")).upper() == tag.upper():
            found.append(data)
    return found


def seen_ranges(root: Path, relative: str, tag: str, sha256: str = ""):
    """Displayed ranges recorded for exactly this (tag, content) pair, or None when nothing proves it was shown."""
    for data in observed_records(root, relative, tag):
        if str(data.get("sha256") or "") == sha256:
            return [tuple(r) for r in data.get("seen", [])]
    if not sha256:
        return None
    legacy = Path(root) / ".agent_control" / "edit_snapshots" / f"{tag.upper()}-{_letters(relative)}.json"  # a record from before the hash binding carries no sha256
    try:
        data = json.loads(legacy.read_text(encoding="utf-8"))
        return [tuple(r) for r in data.get("seen", [])] if not data.get("sha256") else None
    except (OSError, ValueError):
        return None


def _context(lines, numbers):
    rows, shown = [], set()
    for number in sorted(numbers):
        for index in range(max(1, number - CONTEXT), min(len(lines), number + CONTEXT) + 1):
            if index not in shown:
                shown.add(index)
                rows.append(f"{index}:{lines[index - 1]}")
    return rows


def validate_ops(ops, line_count):
    if not isinstance(ops, list) or not 1 <= len(ops) <= 100:
        raise ValueError("Supply 1–100 edits.")
    spans = []
    for op in ops:
        kind = op.get("op")
        if kind not in OPS:
            raise ValueError(f"Unknown op {kind!r}: use replace, insert_after, insert_before or delete.")
        line = op.get("line")
        end = op.get("end", line)
        if type(line) is not int or type(end) is not int:
            raise ValueError("line and end are integers from the numbered read.")
        if kind in {"insert_after", "insert_before"}:
            end = line
            lowest = 0 if kind == "insert_after" else 1
            if not lowest <= line <= line_count:
                raise ValueError(f"Insert anchor {line} is outside the file ({lowest}-{line_count}; insert_after 0 = file start).")
            if not isinstance(op.get("text"), str):
                raise ValueError("Inserts need text.")
        else:
            if not 1 <= line <= end <= line_count:
                raise ValueError(f"Lines {line}-{end} are outside the file (1-{line_count}).")
            if kind == "replace" and not isinstance(op.get("text"), str):
                raise ValueError("replace needs text (use delete to remove lines).")
        spans.append((line, end, kind))
    ranges = [(lo, hi, kind) for lo, hi, kind in spans if kind in {"replace", "delete"}]
    ordered = sorted(ranges)
    for (a_lo, a_hi, _), (b_lo, b_hi, _) in zip(ordered, ordered[1:]):
        if b_lo <= a_hi:
            raise ValueError(f"Edits overlap at lines {b_lo}-{min(a_hi, b_hi)}; merge them into one replace.")
    anchors = set()
    for lo, _, kind in spans:
        if (lo, kind) in anchors:
            raise ValueError(f"Two {kind} edits anchor the same line {lo}; merge them.")
        anchors.add((lo, kind))
    for lo, _, kind in spans:
        if kind not in {"insert_after", "insert_before"}:
            continue
        # An insert anchored on a line that a replace/delete removes would vanish (or survive next to the removed
        # text) whatever the order of the ops: refuse it in both directions.
        for r_lo, r_hi, _ in ranges:
            inside = (r_lo <= lo < r_hi) if kind == "insert_after" else (r_lo < lo <= r_hi)
            if inside:
                raise ValueError(f"Insert at line {lo} falls inside a replaced range {r_lo}-{r_hi}; put the text in that replace.")
    return spans


def apply_ops(text: str, ops) -> tuple[str, list[dict]]:
    """Apply edits bottom-up so original line numbers stay valid; return the new text and a change list."""
    lines = split_lines(text)
    trailing_newline = bool(lines) and lines[-1] == ""
    if trailing_newline:
        lines.pop()  # the final newline is not a line
    validate_ops(ops, len(lines))
    carriage = [row.endswith("\r") for row in lines]
    order = {"insert_before": 0, "replace": 1, "delete": 1, "insert_after": 2}
    changes = []
    for op in sorted(ops, key=lambda o: (-o["line"], -order[o["op"]])):
        kind, line = op["op"], op["line"]
        # text holds the new lines joined by "\n"; one trailing newline is optional ("" = no lines, "\n" = one blank line).
        text_value = "" if kind == "delete" else str(op.get("text") or "").replace("\r\n", "\n")  # the file's newline is restored on write
        body = split_lines(text_value[:-1] if text_value.endswith("\n") else text_value) if text_value else []
        if carriage and carriage[max(line, 1) - 1]:  # a file with mixed endings: as the line it replaces or joins has it
            body = [row + "\r" for row in body]
        if kind == "replace":
            end = op.get("end", line)
            lines[line - 1:end] = body
            changes.append({"op": kind, "lines": [line, end], "newLines": len(body)})
        elif kind == "delete":
            end = op.get("end", line)
            del lines[line - 1:end]
            changes.append({"op": kind, "lines": [line, end], "newLines": 0})
        elif kind == "insert_after":
            lines[line:line] = body
            changes.append({"op": kind, "lines": [line, line], "newLines": len(body)})
        else:
            lines[line - 1:line - 1] = body
            changes.append({"op": kind, "lines": [line, line], "newLines": len(body)})
    if trailing_newline:
        lines.append("")
    elif lines and carriage and not carriage[-1]:
        lines[-1] = lines[-1].removesuffix("\r")  # the file ends without a newline, so its new last line has no half of one
    return "\n".join(lines), list(reversed(changes))


def _remap(ops, old_lines, new_lines):
    """Recover a stale tag: each anchored line must still exist exactly once in the current file."""
    remapped = []
    for op in ops:
        anchor = op.get("anchorText")
        if anchor is None:
            if not 1 <= op["line"] <= len(old_lines):
                return None
            anchor = old_lines[op["line"] - 1]
        matches = [i + 1 for i, text in enumerate(new_lines) if text.rstrip() == anchor.rstrip()]
        if len(matches) != 1 or len(anchor.strip()) < 4:
            return None
        shift = matches[0] - op["line"]
        row = {**op, "line": matches[0]}
        if "end" in op:
            row["end"] = op["end"] + shift
            if not 1 <= row["end"] <= len(new_lines):
                return None
            if not old_lines and op["end"] > op["line"]:
                return None  # anchorText names one line; a stale multi-line range cannot be verified without the snapshot
            if op["end"] <= len(old_lines):
                # Every line of the range must be unchanged, not only its ends: an edited interior line would be
                # overwritten silently otherwise.
                old_range = [text.rstrip() for text in old_lines[op["line"] - 1:op["end"]]]
                new_range = [text.rstrip() for text in new_lines[matches[0] - 1:row["end"]]]
                if old_range != new_range:
                    return None
        remapped.append(row)
    return remapped


def edit(registry, args):
    from .file_links import own_spelling
    requested = str(own_spelling(registry.root, args["path"])).strip()
    candidate = Path(requested).expanduser()
    candidate = candidate if candidate.is_absolute() else registry.root / candidate
    resolved = candidate.resolve()
    relative = resolved.relative_to(registry.root).as_posix()
    if not resolved.is_file():
        raise FileNotFoundError(f"File not found: {relative}. Use workspace.write to create new files.")
    raw = resolved.read_bytes()
    if len(raw) > 1024 * 1024:
        raise ValueError("Edits accept text files up to 1 MiB.")
    text, newline = decoded(raw)
    if "\0" in text:
        raise ValueError("Edits accept text files only, and this is not one.")
    lines = split_lines(text.replace("\r\n", "\n"))
    tag = str(args["tag"]).upper()
    current = file_tag(text)
    current_sha = content_hash(text)
    ops = args["edits"]
    warnings = []
    observed = observed_records(registry.root, relative, tag)
    # The precondition is the observed content, not the 4-hex handle: when the tag was recorded for other content
    # than the file holds now, the tag match is a 16-bit collision and the edit is stale.
    collided = tag == current and bool(observed) and not any(str(row.get("sha256") or "") in {current_sha, ""} for row in observed)
    if tag != current or collided:
        remapped = _remap(ops, [], lines) if all("anchorText" in op for op in ops) else None
        snapshots = []
        if hasattr(registry, "_edit_snapshots"):
            snapshots.extend(registry._edit_snapshots.get((relative, tag), []))
        snapshots.extend(row["snapshot"] for row in observed if isinstance(row.get("snapshot"), str)
                         and str(row.get("sha256") or "") != current_sha)
        if remapped is None:
            # Several snapshots exist only when tags collided; a recovery must not depend on which one is meant.
            candidates = {json.dumps(mapped, sort_keys=True): mapped for snapshot in dict.fromkeys(snapshots)
                          for mapped in [_remap(ops, split_lines(snapshot), lines)] if mapped is not None}
            remapped = next(iter(candidates.values())) if len(candidates) == 1 else None
        if remapped is None:
            numbers = {n for op in ops for n in range(op["line"], op.get("end", op["line"]) + 1)}
            why = (f"#{tag} is also the current file's tag, but the content you read (sha256 {str(observed[0].get('sha256', ''))[:12]}...) "
                   f"is not the content on disk now (sha256 {current_sha[:12]}...): 4-hex tags can collide, the full hash does not"
                   if collided else f"The edit is bound to #{tag}, but the current file hashes to #{current}")
            raise ValueError(
                f"Edit rejected for {relative}: file changed between read and edit. {why}. Copy the [path#tag] header from "
                f"the latest read or edit reply, or read the file again with numbered: true. Current lines around your anchors:\n"
                + "\n".join(_context(lines, numbers)))
        ops = remapped
        warnings.append("Recovered by remapping stale line anchors to their unchanged current lines (file changed since the tagged read). Verify the diff matches your intent.")
    else:
        seen = seen_ranges(registry.root, relative, tag, current_sha)
        if seen is not None:
            unseen = sorted({n for op in ops for n in range(op["line"], op.get("end", op["line"]) + 1)
                             if 1 <= n <= len(lines) and not any(a <= n <= b for a, b in seen)})
            if unseen:
                for n in unseen[:REVEAL_CAP]:
                    record_seen(registry.root, relative, tag, n, n)
                raise ValueError(
                    f"This edit anchors to lines {unseen[0]}-{unseen[-1]} of {relative} that [{relative}#{tag}] never displayed "
                    f"(the read showed a partial range). Actual file content at those lines:\n"
                    + "\n".join(f"{n}:{lines[n - 1]}" for n in unseen[:REVEAL_CAP])
                    + "\nVerify this is what you intend to touch, then re-issue the edit with the same tag: a straight retry now succeeds.")
    updated, changes = apply_ops(text, ops)
    if updated == text:
        return {"ok": True, "status": "noop", "path": relative, "tag": current, "header": f"[{relative}#{current}]",
                "message": "Edits parsed and applied cleanly but produced no change. Do not widen the payload; verify the anchor first.",
                "sha256": hashlib.sha256(raw).hexdigest(), "changes": changes, "warnings": warnings}
    result = registry._workspace_write({"path": relative, "content": updated.replace("\n", newline),
                                        "expectedSha256": hashlib.sha256(raw).hexdigest()})
    new_tag = file_tag(updated)
    new_lines = split_lines(updated.replace("\r\n", "\n"))
    if new_lines and new_lines[-1] == "":
        new_lines.pop()
    # Show every changed region in the new numbering so the next edit can chain without a re-read.
    shift, shown = 0, []
    for change in changes:
        start = change["lines"][0] + shift + (1 if change["op"] == "insert_after" else 0)
        count = change["newLines"]
        region = [max(1, start - 1), min(len(new_lines), start + max(count, 1))]
        shown.append(f"@@ {change['op']} {change['lines'][0]}-{change['lines'][1]} -> {start}+{count}")
        shown.extend(f"{n}:{new_lines[n - 1]}" for n in range(region[0], region[1] + 1))
        for n in range(region[0], region[1] + 1):
            record_seen(registry.root, relative, new_tag, n, n, updated)
        shift += count - (0 if change["op"].startswith("insert") else change["lines"][1] - change["lines"][0] + 1)
    if not shown:
        record_seen(registry.root, relative, new_tag, 0, 0, updated)  # the new content is bound to its tag even with nothing shown
    if not hasattr(registry, "_edit_snapshots"):
        registry._edit_snapshots = {}
    for key, snapshot in (((relative, new_tag), updated), ((relative, current), text)):
        kept = registry._edit_snapshots.setdefault(key, [])
        if snapshot not in kept:
            kept.append(snapshot)
    return {**result, "status": "edited", "beforeTag": current, "tag": new_tag, "header": f"[{relative}#{new_tag}]",
            "sha256After": content_hash(updated), "changes": changes, "diff": "\n".join(shown)[:8000], "lineCount": len(new_lines),
            "warnings": warnings}


def tool_spec(spec_type):
    return spec_type(
        name="workspace.edit", category="files", mutability_class="file_write", risk_level="medium",
        requires_approval=True, parallel_safe=False, capabilities=("workspace.write", "file.hash"),
        aliases=("edit lines", "hashline edit", "anchored edit", "replace lines", "insert lines"),
        description=("Edit a file by the line numbers of its latest numbered read (workspace.read with numbered: true). "
                     "`tag` is the 4-hex [path#TAG] snapshot tag from that read or from the previous edit reply. Edits use "
                     "ORIGINAL line numbers (never shifted by earlier edits in the same call): replace N..M, delete N..M, "
                     "insert_before N, insert_after N (0 = file start). Text is verbatim including indentation. A stale tag "
                     "is remapped when every anchored line still exists once, otherwise rejected with the current lines; "
                     "the reply carries the new tag and a numbered diff so edits chain without a re-read."),
        input_schema={"type": "object", "additionalProperties": False,
                      "properties": {"path": {"type": "string", "minLength": 1},
                                     "tag": {"type": "string", "pattern": TAG_PATTERN},
                                     "edits": {"type": "array", "minItems": 1, "maxItems": 100,
                                               "items": {"type": "object", "additionalProperties": False,
                                                         "properties": {"op": {"type": "string", "enum": list(OPS)},
                                                                        "line": {"type": "integer", "minimum": 0},
                                                                        "end": {"type": "integer", "minimum": 1},
                                                                        "text": {"type": "string"},
                                                                        "anchorText": {"type": "string", "description": "The original text of `line`; lets a stale tag be remapped safely."}},
                                                         "required": ["op", "line"]}}},
                      "required": ["path", "tag", "edits"]})
