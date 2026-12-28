"""ArtCraft "Craft" apps (storytold: FilmCraft, PhotoCraft, WordCraft, PdfCraft, ...) for agents and workflows.

One pattern for all thirteen apps. Neyvia never bundles or downloads a Craft app: the user links the copy
they installed or downloaded (its folder, its -cli.exe or the portable .zip, which is extracted into a new
empty folder). Every call runs that app's own headless CLI with no window, in a scratch working folder and
under a timeout; every file it writes is observed independently of the app (ffprobe for media, readers for
PSD, OOXML, PDF, SVG, DXF and images) before a result is reported; a crash comes back with the app's exact
error text. The apps are early alpha, so nothing is called good from an exit code.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import time
import uuid
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from .native_access import is_own_folder
from .program_links import allowed, ask
from .proofs_craft_apps import checked
from .state_recovery import read_quietly, read_saved

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TICKS = 254016000000  # FilmCraft time base: ticks per second

# id -> (name, what it does, the CLI's writable formats, the tested version)
APPS = {
    "filmcraft": ("FilmCraft", "a Premiere-style video editor", (".mp4", ".mov", ".mxf", ".gif", ".wav", ".fcproj", ".png"), "0.8.0"),
    "photocraft": ("PhotoCraft", "a Photoshop-style image editor", (".psd", ".pcraft", ".png", ".jpg", ".tif", ".webp", ".exr"), "0.9.0"),
    "wordcraft": ("WordCraft", "a Word-style word processor", (".docx", ".pdf", ".odt", ".rtf", ".html", ".md", ".txt", ".png"), "0.7.0"),
    "pdfcraft": ("PdfCraft", "an Acrobat-style PDF editor", (".pdf", ".png", ".jpg"), "0.8.0"),
    "vectorcraft": ("VectorCraft", "an Illustrator-style vector editor", (".svg", ".pdf", ".ai", ".png", ".eps", ".dxf", ".psd", ".vectorcraft"), "0.11.0"),
    "lightcraft": ("LightCraft", "a Lightroom-style photo developer", (".jpg", ".png", ".tif", ".webp", ".avif", ".psd", ".dng"), "0.8.0"),
    "designcraft": ("DesignCraft", "an InDesign-style page layout app", (".pdf", ".png", ".idml", ".designcraft"), "0.8.0"),
    "effectcraft": ("EffectCraft", "an After Effects-style compositor", (".mp4", ".mov", ".webm", ".gif", ".png", ".ecproj"), "0.10.0"),
    "gridcraft": ("GridCraft", "an Excel-style spreadsheet", (".xlsx", ".csv", ".tsv", ".json", ".html"), "0.7.0"),
    "cadcraft": ("CadCraft", "an AutoCAD-style 2D CAD app", (".dxf", ".dwg", ".svg", ".png", ".pdf"), "0.7.0"),
    "deckcraft": ("DeckCraft", "a PowerPoint-style slide editor", (".pptx", ".pdf", ".png"), "0.7.0"),
    "soundcraft": ("SoundCraft", "an Audition-style audio editor", (".wav", ".aiff", ".flac", ".scraft"), "0.7.0"),
    "figcraft": ("FigCraft", "a Figma-style interface design app", (".figcraft", ".png", ".jpg", ".svg", ".webp", ".pdf", ".fig"), "0.6.0"),
}
REPOSITORY = "https://github.com/storytold/{app}"
CREDIT = "{name} by the ArtCraft team (storytold), MIT OR Apache-2.0, " + REPOSITORY + ". Adapted, not forked: Neyvia runs the user's own unmodified copy."


class CraftError(RuntimeError):
    """A Craft app refused, failed or crashed; the message carries its own words."""


# ---------------------------------------------------------------- the user's own copy

def _links_files(root):
    rows = [Path.home() / ".neyvia" / "craft" / "links.json"]
    # The contracts gate isolates HOME but keeps the real one as NEYVIA_GATE_RESOURCE_HOME for installed tooling; a
    # link is only where the person's own app sits, never account state, so gate runs find the same copies.
    resource_home = os.environ.get("NEYVIA_GATE_RESOURCE_HOME")
    if resource_home and Path(resource_home) != Path.home():
        rows.append(Path(resource_home) / ".neyvia" / "craft" / "links.json")
    if root and is_own_folder(root):  # a link names a program, so an opened project's own link file is not read
        rows.insert(0, Path(root) / ".agent_control" / "craft" / "links.json")
    return rows


_LINKS_DAMAGED = "The list of Craft apps that you linked could not be read, so it starts empty. Link them again."


def _read_links(root):
    merged = {}
    for path in reversed(_links_files(root)):  # the workspace's own link wins over the user-level one
        merged.update(read_quietly(path, root, _LINKS_DAMAGED) or {})
    return merged


def _write_link(root, app, row):
    for path in _links_files(root):
        path.parent.mkdir(parents=True, exist_ok=True)
        data = read_saved(path, root, _LINKS_DAMAGED) or {}
        data[app] = row
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(temp, path)


def linked_programs(root):
    """Every program the saved links name, with the app window beside a linked command line."""
    found = {}
    for path in _links_files(root):
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for app, row in rows.items() if isinstance(rows, dict) else ():
            named = str((row.get("cli") or row.get("exe") or "") if isinstance(row, dict) else "")
            if named and Path(named).is_file():
                found.update(dict.fromkeys(map(str, _with_window(app, named))))
    return list(found)


def _with_window(app, cli):
    window = Path(cli).parent / f"{app}.exe"
    return [Path(cli), window] if window.is_file() and window != Path(cli) else [Path(cli)]


def _known(app):
    if app not in APPS:
        raise ValueError("Unknown Craft app: " + str(app) + " (one of " + ", ".join(APPS) + ")")
    return APPS[app]


def _exe_in(folder, app):
    """The app's CLI inside a folder the user named: the folder itself, one level down (a portable zip's
    top folder) or the default per-app subfolder of a Craft home."""
    folder = Path(folder)
    for candidate in (folder / f"{app}-cli.exe", *sorted(folder.glob(f"*/{app}-cli.exe")), *sorted(folder.glob(f"{app}/*/{app}-cli.exe")),
                      folder / f"{app}-cli", *sorted(folder.glob(f"*/{app}-cli"))):
        if candidate.is_file():
            return candidate
    return None


def locate(app, root=None):
    """The user's own copy, in this order: NEYVIA_<APP>_CLI, a linked copy, NEYVIA_CRAFT_HOME, the default
    install folders. Never a download."""
    name = _known(app)[0]
    env = os.environ.get(f"NEYVIA_{app.upper()}_CLI")
    if env and Path(env).is_file():
        return Path(env), "env:NEYVIA_" + app.upper() + "_CLI"
    link = _read_links(root).get(app)
    if link and Path(link.get("cli", "")).is_file() and allowed(root, link, link["cli"]):
        return Path(link["cli"]), "linked"
    home = os.environ.get("NEYVIA_CRAFT_HOME")
    if home and (found := _exe_in(home, app)):
        return found, "env:NEYVIA_CRAFT_HOME"
    for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA") and str(Path(os.environ["LOCALAPPDATA"]) / "Programs")):
        if base and (Path(base) / name / f"{app}-cli.exe").is_file():
            return Path(base) / name / f"{app}-cli.exe", "installed"
    return None, None


def _waiting(app, root):
    """Why a saved link does not count, or an empty text when there is none."""
    link = _read_links(root).get(app) or {}
    named = link.get("cli") or link.get("exe") or ""
    if not named or not Path(named).is_file():
        return ""
    return (f"The linked program {named} has no yes from the person, or its file changed since, so Neyvia does not start it. "
            "Link it again: that asks the person.")


def window_program(app, root=None):
    """<app>.exe beside the linked command line. A linked one is covered by the same yes."""
    cli, source = locate(app, root)
    if cli is None:
        return binary(app, root)  # its refusal says how to link
    gui = cli.parent / f"{app}.exe"
    if gui.is_file() and source == "linked" and not allowed(root, _read_links(root).get(app) or {}, gui):
        raise CraftError(f"{gui.name} was not there or was another file when {app} was linked. Link it again: that asks the person.")
    return gui


def binary(app, root=None):
    path, _ = locate(app, root)
    if path is None:
        name = _known(app)[0]
        raise CraftError(_waiting(app, root) or f"{name} is not linked. Link your own copy with neyvia.mod.{app}.link (its folder, {app}-cli.exe or the "
                         f"portable .zip from {REPOSITORY.format(app=app)}/releases); Neyvia never downloads or bundles it.")
    return path


def _version(app, cli):
    proc = subprocess.run([str(cli), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=60, creationflags=NO_WINDOW, cwd=str(Path(cli).parent))
    text = (proc.stdout or proc.stderr).strip().splitlines()
    line = text[0] if text else ""
    if proc.returncode != 0 or app.removesuffix("craft") not in line.lower():
        raise CraftError(f"{cli} is not {_known(app)[0]}'s CLI (--version said {line!r}, exit {proc.returncode})")
    match = re.search(r"(?<!\d)(\d+\.\d+\.\d+)", line)
    return match.group(1) if match else line


def _extract(zip_path, app):
    """A portable zip goes into a new empty folder; members that would land outside it are refused."""
    target = Path.home() / ".neyvia" / "craft" / "apps" / (Path(zip_path).stem + "-" + hashlib.sha256(Path(zip_path).read_bytes()).hexdigest()[:10])
    if target.exists():
        found = _exe_in(target, app)
        if found:
            return found
        raise CraftError(f"{target} exists but holds no {app}-cli.exe; remove it or link another copy")
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            destination = (target / member.filename).resolve()
            if not destination.is_relative_to(target.resolve()):
                raise CraftError("The zip has a member outside its folder: " + member.filename)
        target.mkdir(parents=True)
        archive.extractall(target)
    found = _exe_in(target, app)
    if not found:
        raise CraftError(f"{zip_path} holds no {app}-cli.exe")
    return found


def link(app, path, root=None):
    """Install from the user's own copy: point Neyvia at a folder, the CLI or the portable zip."""
    cli = _copy(app, path)
    approved, refused = ask(root, _with_window(app, cli))
    return {**refused, "app": app} if refused else _save_link(app, cli, path, root, approved)


def _copy(app, path):
    """The app's CLI in what the user named, with links followed: what is asked about is what runs and what is saved.
    Nothing of it runs here."""
    _known(app)
    source = Path(str(path)).expanduser()
    if not source.exists():
        raise CraftError(f"{source} does not exist")
    if source.is_file() and source.suffix.lower() == ".zip":
        return _extract(source, app).resolve()
    if source.is_file():
        return source.resolve()
    cli = _exe_in(source, app)
    if cli is None:
        raise CraftError(f"No {app}-cli.exe in {source} or the folder below it")
    return cli.resolve()


def _save_link(app, cli, path, root, approved):
    row = {"cli": str(cli), "version": _version(app, cli), "from": str(Path(str(path)).expanduser()), "linkedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _write_link(root, app, {**row, "approved": approved} if approved else row)
    return {"ok": True, "app": app, **row, "tested": _known(app)[3], "outputs": []}


def status(app, root=None):
    name, purpose, formats, tested = _known(app)
    path, source = locate(app, root)
    row = {"app": app, "name": name, "purpose": purpose, "writes": list(formats), "tested": tested,
           "repository": REPOSITORY.format(app=app), "linked": path is not None, "source": source, "cli": str(path) if path else None}
    if path is not None:
        try:
            row["version"] = _version(app, path)
            row["ok"] = True
        except (CraftError, OSError, subprocess.TimeoutExpired) as exc:
            row.update(ok=False, error=str(exc))
    else:
        row.update(ok=False, error=_waiting(app, root) or f"not linked; neyvia.mod.{app}.link takes your folder, {app}-cli.exe or the portable zip")
    return row


# ---------------------------------------------------------------- the headless runner

def scratch(root, app):
    base = Path(root or Path.home() / ".neyvia") / ".agent_control" / "craft" / "runs" / app / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    base.mkdir(parents=True, exist_ok=True)
    return base


def _crash_text(code):
    if code is None:
        return None
    unsigned = code & 0xFFFFFFFF
    if unsigned >= 0xC0000000:
        return f"crashed (exception 0x{unsigned:08X})"
    if code not in (0, 1, 2):
        return f"exited with {code}"
    return None


def cli(app, args, *, root=None, cwd=None, timeout=900, allow_fail=False):
    """Run the app's CLI headless: no window, its own scratch working folder, a hard timeout."""
    exe = binary(app, root)
    folder = Path(cwd) if cwd else scratch(root, app)
    command = [str(exe), *map(str, args)]
    started = time.perf_counter()
    try:
        proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              creationflags=NO_WINDOW, cwd=str(folder), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise CraftError(f"{_known(app)[0]} did not finish within {timeout}s: {' '.join(command[1:])[:300]}") from exc
    run = {"code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "seconds": round(time.perf_counter() - started, 3),
           "args": [str(a) for a in args], "cwd": str(folder)}
    crash = _crash_text(proc.returncode)
    if crash or (proc.returncode != 0 and not allow_fail):
        said = (proc.stderr.strip() or proc.stdout.strip())[-1500:]
        if not crash:
            note_gap(app, run["args"], said, root)
        raise CraftError(f"{_known(app)[0]} {crash or 'failed (exit ' + str(proc.returncode) + ')'} on `{' '.join(run['args'])[:300]}`: {said}")
    return run


_GAP = re.compile(r"no parameter|bad parameters|unknown command|not supported|unsupported|not implemented|no such command|is not a control", re.I)


def note_gap(app, args, said, root):
    """An engine that refuses a command or a parameter is a Craft gap, not a bad run: it becomes a suggestion (source
    craft) that the self-improvement loop reads as a weakness, with the exact command and the app's own words. A retried
    identical gap is the same suggestion. Never raises."""
    if not root or not _GAP.search(said or ""):
        return None
    try:
        from .neyvia_suggest import propose
        name, version = _known(app)[0], status(app, root).get("version")
        sent = [a.split("=", 1)[0] for a in args if "." in a and "=" in a and not a.startswith("-")]
        named = [w for w in re.findall(r"\b[a-z][a-z_]*\.[a-zA-Z_.]*[a-zA-Z_]", said or "") if w in sent]  # the command the app names
        command = (named or sent or [" ".join(args[:2])])[0]
        reason = re.sub(r"\s+", " ", _GAP.search(said).string)[-300:]
        return propose(root, {"title": f"Craft gap: {name} {command}"[:120],
                              "brief": f"{name} {version or ''} refused `{command}` headless: {reason}. Build a Neyvia verb that reaches the same result another way "
                                       f"(other engine commands, a second Craft app, or Neyvia's own media tools) and judge it with mod.{app}.judge.",
                              "why": f"An agent asked {name} for something its engine does not do yet; the gap repeats until a verb covers it."}, source="craft")["suggestion"]
    except Exception:  # noqa: BLE001 - a gap note never hides the app's own error
        return None


def json_lines(text):
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith(("{", "[")):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def json_document(text):
    """A CLI that prints one indented JSON document (info, inspect)."""
    text = (text or "").strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        return None
    try:
        return json.loads(text[start:])
    except ValueError:
        rows = json_lines(text)
        return rows[-1] if rows else None


# ---------------------------------------------------------------- independent observers

def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def media_tools():
    ffmpeg = os.environ.get("NEYVIA_FFMPEG") or shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            from .laya_video import tools
            ffmpeg = tools()["ffmpeg"]
        except Exception:  # noqa: BLE001 - no ffmpeg anywhere: media observation reports it plainly
            ffmpeg = None
    probe = os.environ.get("NEYVIA_FFPROBE") or (ffmpeg and str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)))
    return ffmpeg, probe if probe and Path(probe).is_file() else shutil.which("ffprobe")


def ffmpeg_tool():
    """ffmpeg, for work that cannot be done without it."""
    ffmpeg, _ = media_tools()
    if not ffmpeg:
        raise CraftError("This needs ffmpeg, which is not on this computer. Install ffmpeg, or set NEYVIA_FFMPEG to where it is.")
    return ffmpeg


def probe_media(path):
    ffmpeg, ffprobe = media_tools()
    if not ffprobe:
        return {"error": "ffprobe not found (set NEYVIA_FFPROBE)"}
    proc = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", "-count_packets", str(path)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        return {"error": "ffprobe: " + proc.stderr.strip()[-400:]}
    data = json.loads(proc.stdout)
    streams = []
    for s in data.get("streams", []):
        row = {"type": s.get("codec_type"), "codec": s.get("codec_name")}
        if s.get("codec_type") == "video":
            num, _, den = (s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1").partition("/")
            row.update(width=s.get("width"), height=s.get("height"), fps=round(float(num) / float(den or 1), 3) if float(den or 1) else None,
                       frames=int(s.get("nb_read_packets") or s.get("nb_frames") or 0))
        elif s.get("codec_type") == "audio":
            row.update(sampleRate=int(s.get("sample_rate") or 0), channels=s.get("channels"))
        streams.append(row)
    duration = float((data.get("format") or {}).get("duration") or 0)
    return {"durationS": round(duration, 3), "streams": streams, "hasVideo": any(s["type"] == "video" for s in streams),
            "hasAudio": any(s["type"] == "audio" for s in streams), "container": (data.get("format") or {}).get("format_name")}


def audio_peak_db(path):
    ffmpeg = ffmpeg_tool()
    proc = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=NO_WINDOW)
    match = re.search(r"max_volume:\s*(-?[\d.]+) dB", proc.stderr)
    return float(match.group(1)) if match else None


def psd_layers(path):
    """Read a PSD's header and layer records without any imaging library: size, depth, mode, and each layer's
    name, bounds, visibility and kind (pixel, type, adjustment, group)."""
    data = Path(path).read_bytes()
    if data[:4] != b"8BPS":
        return {"error": "not a PSD (no 8BPS signature)"}
    version, channels, height, width, depth, mode = struct.unpack(">H6xHIIHH", data[4:26])
    big = version == 2
    offset = 26
    for _ in range(2):  # colour mode data, image resources
        (length,) = struct.unpack(">I", data[offset:offset + 4])
        offset += 4 + length
    size_fmt, size_len = (">Q", 8) if big else (">I", 4)
    (section,) = struct.unpack(size_fmt, data[offset:offset + size_len])
    offset += size_len
    layers = []
    if section:
        (info_len,) = struct.unpack(size_fmt, data[offset:offset + size_len])
        offset += size_len
        if info_len:
            (count,) = struct.unpack(">h", data[offset:offset + 2])
            offset += 2
            adjustments = {b"brit", b"levl", b"curv", b"expA", b"vibA", b"hue ", b"hue2", b"blnc", b"blwh", b"phfl", b"mixr", b"nvrt", b"post", b"thrs", b"grdm", b"selc", b"clrL"}
            for _ in range(abs(count)):
                top, left, bottom, right = struct.unpack(">iiii", data[offset:offset + 16])
                offset += 16
                (nch,) = struct.unpack(">H", data[offset:offset + 2])
                offset += 2 + nch * (6 if not big else 10)
                blend = data[offset + 4:offset + 8].decode("latin-1")
                opacity, _clip, flags = data[offset + 8], data[offset + 9], data[offset + 10]
                offset += 12
                (extra,) = struct.unpack(">I", data[offset:offset + 4])
                extra_start = offset + 4
                cursor = extra_start
                for _block in range(2):  # mask data, blending ranges
                    (length,) = struct.unpack(">I", data[cursor:cursor + 4])
                    cursor += 4 + length
                name_len = data[cursor]
                name = data[cursor + 1:cursor + 1 + name_len].decode("latin-1")
                cursor += ((1 + name_len + 3) // 4) * 4
                keys = []
                while cursor + 12 <= extra_start + extra:
                    sig, key = data[cursor:cursor + 4], data[cursor + 4:cursor + 8]
                    if sig not in (b"8BIM", b"8B64"):
                        break
                    (length,) = struct.unpack(">I", data[cursor + 8:cursor + 12])
                    if key == b"luni":
                        (chars,) = struct.unpack(">I", data[cursor + 12:cursor + 16])
                        name = data[cursor + 16:cursor + 16 + chars * 2].decode("utf-16-be", "replace")
                    keys.append(key)
                    cursor += 12 + length + (length % 2)
                kind = ("type" if b"TySh" in keys else "adjustment" if adjustments & set(keys) else
                        "group" if b"lsct" in keys or b"lsdk" in keys else "pixel")
                layers.append({"name": name, "kind": kind, "bounds": [left, top, right, bottom], "visible": not flags & 2,
                               "opacity": opacity, "blend": blend})
                offset = extra_start + extra
    return {"format": "psb" if big else "psd", "width": width, "height": height, "channels": channels, "depth": depth, "mode": mode,
            "layers": layers[::-1]}  # PSD stores bottom-up; report top-down like the apps


def image_size(path):
    try:
        from PIL import Image
        with Image.open(path) as image:
            return {"width": image.width, "height": image.height, "mode": image.mode}
    except ImportError:
        data = Path(path).read_bytes()[:32]
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            width, height = struct.unpack(">II", data[16:24])
            return {"width": width, "height": height}
        return {}
    except Exception as exc:  # noqa: BLE001 - an unreadable image is an observation, not a crash
        return {"error": "unreadable image: " + str(exc)[:200]}


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _xml_texts(raw, tag):
    return [node.text or "" for node in ElementTree.fromstring(raw).iter() if node.tag.endswith("}" + tag)]


def _heading_level(style_id, names):
    """A paragraph style's heading level from the document's own styles.xml (name 'heading 2', 'Title'), else its id."""
    label = (names.get(style_id) or style_id or "").lower().replace(" ", "")
    if label == "title":
        return 0
    match = re.fullmatch(r"heading([1-9])", label)
    return int(match.group(1)) if match else None


def _blocks(node):
    """The paragraphs and tables of a Word body in order, also those inside a content control (a form field, a cover page, a
    table of contents) or a custom XML mark."""
    for child in node:
        if child.tag in {_W + "p", _W + "tbl"}:
            yield child
        elif child.tag in {_W + "sdt", _W + "sdtContent", _W + "customXml"}:
            yield from _blocks(child)


def _docx(archive, names, main):
    links, styles = _rels(archive, main), {}
    if part := _linked(main, links, "styles", names):
        for style in ElementTree.fromstring(archive.read(part)).iter(_W + "style"):
            name = style.find(_W + "name")
            styles[style.get(_W + "styleId")] = name.get(_W + "val") if name is not None else ""
    root = ElementTree.fromstring(archive.read(main))
    body = root.find(_W + "body")
    if body is None:  # not a file without words: its text is not where it should be
        raise CraftError("Neyvia does not find the text of this Word file. Open it in Word and save it again as a Word document (.docx)")
    paragraphs, headings, used, tables = [], [], {}, []

    def text_of(node):
        return "".join(t.text or "" for t in node.iter(_W + "t"))

    def paragraph(p, in_table):
        style = p.find(f"{_W}pPr/{_W}pStyle")
        style_id = style.get(_W + "val") if style is not None else "Normal"
        text = text_of(p)
        paragraphs.append(text)
        used[style_id] = used.get(style_id, 0) + 1
        level = _heading_level(style_id, styles)
        if level is not None and not in_table:
            headings.append({"level": level, "text": text.strip()[:300], "style": styles.get(style_id) or style_id})
        listed = p.find(f"{_W}pPr/{_W}numPr") is not None
        return listed

    bullets = 0
    for node in _blocks(body):
        if node.tag == _W + "p":
            bullets += paragraph(node, False)
        else:
            rows = []
            for tr in node.iter(_W + "tr"):
                rows.append([" ".join(text_of(p) for p in tc.iter(_W + "p")).strip() for tc in tr.iter(_W + "tc")])
                for p in tr.iter(_W + "p"):
                    paragraph(p, True)
            cols = max((len(r) for r in rows), default=0)
            cells = sum(len(r) for r in rows)
            tables.append({"rows": len(rows), "cols": cols, "header": rows[0] if rows else [], "cells": [r[:12] for r in rows[:20]],
                           "emptyCells": sum(1 for r in rows for c in r if not c), "cellCount": cells})
    inserted = [("".join(t.text or "" for t in node.iter(_W + "t")), node.get(_W + "author")) for node in root.iter(_W + "ins")]
    deleted = [("".join(t.text or "" for t in node.iter(_W + "delText")), node.get(_W + "author")) for node in root.iter(_W + "del")]
    part = _linked(main, links, "settings", names)
    settings = archive.read(part).decode("utf-8", "replace") if part else ""
    part = _linked(main, links, "comments", names)
    comments = len(list(ElementTree.fromstring(archive.read(part)).iter(_W + "comment"))) if part else 0
    text = "\n".join(p for p in paragraphs if p)
    return {"kind": "docx", "paragraphs": len(paragraphs), "text": text, "words": len(text.split()),
            "headings": headings, "title": next((h["text"] for h in headings if h["level"] in (0, 1)), None),
            "styles": {styles.get(k) or k: v for k, v in sorted(used.items())}, "listParagraphs": bullets, "tables": tables,
            "revisions": {"insertions": len(inserted), "deletions": len(deleted), "insertedText": [t for t, _ in inserted if t][:40],
                          "deletedText": [t for t, _ in deleted if t][:40], "authors": sorted({a for _, a in inserted + deleted if a}),
                          "tracking": "trackRevisions" in settings},
            "comments": comments}


def _rels(archive, part):
    """The links of a part, {id: (kind, target)}; those of the whole package when it is named ""."""
    folder, slash, name = part.rpartition("/")
    rels = f"{folder}{slash}_rels/{name}.rels"
    if rels not in archive.namelist():
        return {}
    out = {}
    for rel in ElementTree.fromstring(archive.read(rels)):
        target = rel.get("Target", "")
        out[rel.get("Id")] = (rel.get("Type", "").rsplit("/", 1)[-1], target)
    return out


def _resolve(part, target):
    if target.startswith("/"):
        return target.lstrip("/")
    parts = part.split("/")[:-1]
    for piece in target.split("/"):
        if piece == "..":
            parts.pop()
        elif piece and piece != ".":
            parts.append(piece)
    return "/".join(parts)


def _linked(main, links, kind, names):
    """The part of this kind that the main part links to, else the one with the usual name; None without either."""
    usual = f"{main.rpartition('/')[0]}/{kind}.xml"
    return next((part for part in [*(_resolve(main, target) for link, target in links.values() if link == kind), usual] if part in names), None)


def _main_part(archive):
    """The part an Office file starts from. Its name is free (Word for the web writes word/document2.xml): the file's own
    link says which one it is."""
    links = [_resolve("", target) for kind, target in _rels(archive, "").values() if kind == "officeDocument"]
    names = set(archive.namelist())
    return next((name for name in [*links, "word/document.xml", "xl/workbook.xml", "ppt/presentation.xml"] if name in names), None)


def _shape_text(shape):
    return [("".join(t.text or "" for t in p.iter(_A + "t"))).strip() for p in shape.iter(_A + "p")]


def _pptx(archive, names, main):
    presentation = ElementTree.fromstring(archive.read(main))
    if presentation.tag != _P + "presentation":
        raise CraftError("Neyvia does not find the slides of this file. Open it in PowerPoint and save it again as a presentation (.pptx)")
    pres_rels = _rels(archive, main)
    order = [_resolve(main, pres_rels[s.get(_R + "id")][1]) for s in presentation.iter(_P + "sldId") if s.get(_R + "id") in pres_rels]
    size = presentation.find(_P + "sldSz")
    slides, texts = [], []
    for index, part in enumerate(order, 1):
        root = ElementTree.fromstring(archive.read(part))
        rels = _rels(archive, part)
        layout_name = layout_type = None
        for kind, target in rels.values():
            if kind == "slideLayout":
                layout_part = _resolve(part, target)
                if layout_part in names:
                    layout = ElementTree.fromstring(archive.read(layout_part))
                    layout_type = layout.get("type")
                    csld = layout.find(_P + "cSld")
                    layout_name = csld.get("name") if csld is not None else None
        title, body, placeholders = None, [], []
        for shape in root.iter(_P + "sp"):
            ph = shape.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
            lines = [line for line in _shape_text(shape) if line]
            kind = ph.get("type", "body") if ph is not None else None
            if kind:
                placeholders.append(kind)
            if kind in {"title", "ctrTitle"} and title is None:
                title = " ".join(lines)
            else:
                body += lines
        notes = ""
        for kind, target in rels.values():
            if kind == "notesSlide" and _resolve(part, target) in names:
                notes_root = ElementTree.fromstring(archive.read(_resolve(part, target)))
                notes = " ".join(" ".join(_shape_text(sp)) for sp in notes_root.iter(_P + "sp")
                                 if (ph := sp.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")) is not None and ph.get("type") == "body").strip()
        words = len(" ".join([title or "", *body]).split())
        slides.append({"index": index, "title": title, "titlePlaceholder": title is not None, "layout": layout_name, "layoutType": layout_type,
                       "body": body, "bullets": len(body), "words": words, "placeholders": placeholders, "notes": notes,
                       "pictures": len(list(root.iter(_P + "pic")))})
        texts.append(" ".join(t for t in [title or "", *body] if t))
    return {"kind": "pptx", "slides": len(slides), "texts": texts, "titles": [s["title"] for s in slides],
            "slide": slides, "size": [int(size.get("cx")) // 12700, int(size.get("cy")) // 12700] if size is not None else None}


# What a cell shows when its formula has no answer. Any other text that starts with # is text: a column headed "#", a colour.
_SHEET_ERRORS = {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA", "#SPILL!", "#CALC!", "#FIELD!",
                 "#BLOCKED!", "#CONNECT!", "#BUSY!", "#UNKNOWN!"}


def _each(raw, tag):
    """The elements of this name one after another, each let go once it was used: a sheet parsed whole takes several times
    the memory of its cells."""
    for _, node in ElementTree.iterparse(io.BytesIO(raw)):
        if node.tag.endswith("}" + tag):
            yield node
            node.clear()


def _string(node):
    """A cell's text, without the reading aid (rPh) that Japanese files keep beside it."""
    return "".join(t.text or "" for part in node if not part.tag.endswith("}rPh") for t in part.iter() if t.tag.endswith("}t"))


def _cells(raw, shared):
    """One sheet's cells: the stored value and the formula. A formula without a stored result is "uncalculated"; one that was
    filled down is stored once, and "formulaOf" names the cell that holds its text."""
    cells, filled = {}, {}
    for cell in (cell for row in _each(raw, "row") for cell in row if cell.tag.endswith("}c")):
        ref, kind, value, formula = cell.get("r"), cell.get("t"), None, None
        if not ref:
            raise CraftError("the cells of this workbook do not say where they stand. Open it in a spreadsheet program and save it again")
        for child in cell:
            if child.tag.endswith("}v"):
                value = child.text or ("" if kind == "str" else None)  # a formula may answer with an empty text
            elif child.tag.endswith("}f"):
                formula = child
            elif child.tag.endswith("}is"):
                value = _string(child)
        if kind == "s" and value is not None:
            value = shared[int(value)]
        row = cells[ref] = {"value": value}
        if formula is not None:
            text = formula.text or ""
            if text:
                row["formula"] = "=" + text
                filled.setdefault(formula.get("si"), ref)
            elif formula.get("t") == "shared":
                row["formulaOf"] = filled.get(formula.get("si"))
            if value is None:
                row["uncalculated"] = True
        # A formula that points to a deleted cell has no answer, whether or not a program has tried to work it out.
        lost = value is None and formula is not None and "#REF!" in re.sub(r'"[^"]*"', "", text)
        if kind == "e" or value in _SHEET_ERRORS or lost:
            row["error"] = True
    return cells


_RANGE = re.compile(r"'?(.+?)'?!\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?")
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _draws(chart, sheet_cells):
    """Whether a chart has a number to draw, looked up in the cells it names: the copy that a chart keeps may be old or
    missing. A range that is not understood and a formula that was not calculated may hold one."""
    def column(letters):  # A is 1, AA is 27
        return sum((ord(letter) - 64) * 26 ** place for place, letter in enumerate(reversed(letters)))

    for values in chart.iter():
        if not values.tag.endswith(("}val", "}yVal")):  # the values of one series
            continue
        texts = {end: [node.text for node in values.iter() if node.tag.endswith(end) and node.text] for end in ("}f", "}v")}
        named = _RANGE.fullmatch("".join(texts["}f"]))
        cells = sheet_cells.get(named[1].replace("''", "'")) if named else None
        if cells is None:
            if texts["}f"] or texts["}v"]:
                return True
            continue
        columns, rows = range(column(named[2]), column(named[4] or named[2]) + 1), range(int(named[3]), int(named[5] or named[3]) + 1)
        for ref, cell in cells.items():
            letters = ref.rstrip("0123456789")
            if int(ref[len(letters):]) in rows and column(letters) in columns and (cell.get("uncalculated") or _NUMBER.fullmatch(cell["value"] or "")):
                return True
    return False


def _xlsx(archive, names, book):
    links = _rels(archive, book)
    part = _linked(book, links, "sharedStrings", names)
    shared = [_string(si) for si in _each(archive.read(part), "si")] if part else []
    # The number in a part's name is the order the sheets were made in, not the order of the tabs, and a chart on a tab of
    # its own is no worksheet: only the workbook's own links say which part a tab shows.
    tabs, sheet_cells = [], {}
    for tab in ElementTree.fromstring(archive.read(book)).iter():
        if not tab.tag.endswith("}sheet"):
            continue
        name = tab.get("name")
        kind, target = links.get(next((v for k, v in tab.attrib.items() if k.endswith("}id")), None), ("", ""))
        part = _resolve(book, target)
        if part not in names:
            raise CraftError(f"this workbook does not lead to its sheet {name!r} (the link or the sheet itself is missing), so a spreadsheet program cannot open it")
        tabs.append(name)
        if kind == "worksheet":
            sheet_cells[name] = _cells(archive.read(part), shared)
    charts = [n for n in names if re.fullmatch(r"xl/charts/chart\d+\.xml", n)]
    newer = [n for n in names if re.fullmatch(r"xl/charts/chartEx\d+\.xml", n)]  # waterfall, treemap, funnel...: their cells are not looked up

    def marked(mark):  # A1 is a cell of the first sheet, Costs!A1 of another
        return sorted(ref if at == 0 else f"{name}!{ref}" for at, (name, cells) in enumerate(sheet_cells.items()) for ref, c in cells.items() if c.get(mark))
    return {"kind": "xlsx", "sheets": len(sheet_cells), "sheetNames": tabs, "cells": next(iter(sheet_cells.values()), {}),
            "sheetCells": sheet_cells if len(tabs) > 1 else None, "charts": len(charts) + len(newer),
            "emptyCharts": sum(not _draws(ElementTree.fromstring(archive.read(chart)), sheet_cells) for chart in charts),
            "errors": marked("error"), "uncalculated": marked("uncalculated")}


class _Unpacked(zipfile.ZipFile):
    """A document's zip that gives out only so much: parsed XML takes some thirty times its size in memory, and a file of
    a few KB can hold gigabytes of it. Pictures and films inside are never read here, so they do not count.
    An Office file saved as "Strict Open XML" names its elements with other addresses: they come out as the usual ones."""
    PART, ALL = 32 * 1024 * 1024, 64 * 1024 * 1024
    STRICT = re.compile(rb"""(=\s*["'])http://purl\.oclc\.org/ooxml/(\w+)/""")
    given = 0

    def read(self, name, pwd=None):
        size = self.getinfo(name).file_size  # zipfile never gives out more than this
        self.given += size
        if size > self.PART or self.given > self.ALL:
            raise CraftError("the text inside this file unpacks to more than Neyvia checks at once "
                             f"({self.PART // 1024 ** 2} MB in one part, {self.ALL // 1024 ** 2} MB in all)")
        raw = super().read(name, pwd)
        return self.STRICT.sub(rb"\1http://schemas.openxmlformats.org/\2/2006/", raw) if b"http://purl.oclc.org/ooxml/" in raw else raw


def ooxml(path):
    with _Unpacked(path) as archive:
        names = set(archive.namelist())
        if main := _main_part(archive):
            with archive.open(main) as raw:  # its first element says what it is; its name need not
                found = re.search(rb"<(?:[\w.-]+:)?(document|workbook|presentation)\b", raw.read(4096).replace(b"\0", b""))
            if found:
                return {b"document": _docx, b"workbook": _xlsx, b"presentation": _pptx}[found[1]](archive, names, main)
    return {"kind": "zip", "parts": len(names)}


def pdf_facts(path, whole=False):
    data = Path(path).read_bytes()
    if not data.startswith(b"%PDF-"):
        return {"error": "not a PDF"}
    counts = [int(n) for n in re.findall(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", data)] + [int(n) for n in re.findall(rb"/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", data)]
    pages = max(counts) if counts else len(re.findall(rb"/Type\s*/Page(?![s\w])", data)) or None
    row = {"version": data[5:8].decode("latin-1"), "pages": pages, "complete": data.rstrip().endswith(b"%%EOF")}
    try:  # page texts, size and info through Neyvia's own PDF reader (pypdf), never the app that wrote it
        from .pdf_document import read_pdf
        seen = read_pdf(path, "pages", **({} if whole else {"first": 40}))
        texts = [page["text"].strip() for page in seen["texts"]]
        row["pages"], row["pageTexts"] = seen["pages"], texts if whole else [text[:1500] for text in texts]
        if len(texts) < seen["pages"] or seen["truncated"] or row["pageTexts"] != texts:  # the reader has limits of its own, too
            row["cut"] = ["pageTexts"]
        row["pageSize"], row["rotations"], row["info"] = seen["pageSize"], seen["rotations"], seen["info"]
    except Exception as exc:  # noqa: BLE001 - the byte-level facts above still stand
        row["readerError"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


_NUM = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


_PATH_VALUES = {"M": 2, "L": 2, "T": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "A": 7, "Z": 0}
# One comma may follow a number, even the last one before a letter; anywhere else it is a mistake.
_PATH_COMMAND = re.compile(r"\s*([MmLlHhVvCcSsQqTtAaZz])\s*", re.ASCII)
_PATH_NUMBER, _PATH_FLAG = (re.compile(rf"({one})\s*,?\s*", re.ASCII) for one in (_NUM.pattern, "[01]"))


def _path_commands(d):
    """Each step of an SVG path's data: its letter and its numbers. An arc's two flags are one digit each and need no space
    after them (a8 8 0 100-16). What follows a mistake is not drawn, as in a browser, and nothing is when no move comes first."""
    command, position = None, 0
    while True:
        if found := _PATH_COMMAND.match(d, position):
            if not command and found[1] not in "Mm":
                return
            command, position = found[1], found.end()
        elif command in {None, "Z", "z"}:
            return
        values = []
        for index in range(_PATH_VALUES[command.upper()]):
            found = (_PATH_FLAG if command in "Aa" and index in (3, 4) else _PATH_NUMBER).match(d, position)
            if not found:
                return
            values.append(float(found[1]))
            position = found.end()
        yield command, values
        command = {"M": "L", "m": "l"}.get(command, command)


def _elliptic(x, y, values, to_x, to_y):
    """An SVG path's arc from (x, y) as a piece of an outline (see _reach): its ellipse and the part of it that is drawn."""
    rx, ry, tilt, large, clockwise = abs(values[0]), abs(values[1]), math.radians(values[2]), values[3], values[4]
    cos, sin = math.cos(tilt), math.sin(tilt)
    if not rx or not ry:
        return [(x, y), (to_x, to_y)], None
    # Measured in its own radii the ellipse is a circle of radius 1, and (u, v) is half the way back from the end.
    dx, dy = (x - to_x) / 2, (y - to_y) / 2
    u, v = (cos * dx + sin * dy) / rx, (cos * dy - sin * dx) / ry
    half = math.hypot(u, v)
    if half < 1e-8 and not large or not half:  # so flat that no digit of its centre would be right
        return [(x, y), (to_x, to_y)], None
    if half > 1:  # radii too small to get there are made larger
        rx, ry, u, v, half = rx * half, ry * half, u / half, v / half, 1
    off = math.sqrt((1 - half) * (1 + half)) / half * (1 if large != clockwise else -1)
    a, b = off * v, -off * u
    start = math.atan2(v - b, u - a)
    sweep = (math.atan2(-v - b, -u - a) - start) % (2 * math.pi)
    centre = ((x + to_x) / 2 + cos * rx * a - sin * ry * b, (y + to_y) / 2 + sin * rx * a + cos * ry * b)
    axes = [(centre[0] + cos * rx, centre[1] + sin * rx), (centre[0] - sin * ry, centre[1] + cos * ry)]
    return [centre, *axes], (start, sweep if clockwise else sweep - 2 * math.pi)


def _path_pieces(d):
    """The lines, curves and arcs of an SVG path's data as pieces of an outline (see _reach). A move alone draws nothing."""
    pieces, x, y, start, handle, last = [], 0.0, 0.0, (0.0, 0.0), (0.0, 0.0), ""
    for command, values in _path_commands(d or ""):
        upper, relative = command.upper(), command.islower()
        left, top = (x, y) if relative else (0, 0)
        if upper == "H":
            ends = [(values[0] + left, y)]
        elif upper == "V":
            ends = [(x, values[0] + top)]
        elif upper == "Z":
            ends = [start]
        else:
            values, numbers = values[-2:] if upper == "A" else values, values
            ends = [(values[i] + left, values[i + 1] + top) for i in range(0, len(values), 2)]
        if upper in "ST":  # a smooth curve leaves in the direction in which the one before it arrived
            ends.insert(0, (2 * x - handle[0], 2 * y - handle[1]) if last in ("CS" if upper == "S" else "QT") else (x, y))
        if upper == "A":
            pieces.append(_elliptic(x, y, numbers, *ends[-1]))
        elif upper not in "MZ":
            pieces.append(([(x, y), *ends], None))
        if upper == "M":
            start = ends[-1]
        handle, last = ends[-2] if len(ends) > 1 else (x, y), upper
        x, y = ends[-1]
    return pieces


def _reach(points, turn):
    """The ends of one piece of an outline and the points where it reaches furthest left, right, up and down. It is a line or
    a Bezier curve given by its 2 to 4 control points or, with turn (start and sweep, in radians), a part of the ellipse given
    by its centre and the ends of two half axes."""
    if turn:
        centre, *ends = points
        axes = [[end[i] - centre[i] for end in ends] for i in (0, 1)]
        low, high = sorted((turn[0], sum(turn)))
        spots = [low, high]
        for u, v in axes:
            furthest = math.atan2(v, u)
            spots += [furthest + n * math.pi for n in range(math.ceil((low - furthest) / math.pi), math.floor((high - furthest) / math.pi) + 1)]
        return [tuple(centre[i] + axes[i][0] * math.cos(t) + axes[i][1] * math.sin(t) for i in (0, 1)) for t in spots]
    if len(points) < 3:
        return points
    if len(points) == 3:  # the same curve with four control points
        (x0, y0), (x1, y1), (x2, y2) = points
        points = [points[0], ((x0 + 2 * x1) / 3, (y0 + 2 * y1) / 3), ((x2 + 2 * x1) / 3, (y2 + 2 * y1) / 3), points[2]]
    spots = []
    for p, q, r, s in zip(*points):  # where a t^2 + 2 b t + c, the direction of the curve, is 0
        a, b, c = s - p + 3 * (q - r), p - 2 * q + r, q - p
        root = b * b - a * c
        if root >= 0:
            far = -b - math.copysign(math.sqrt(root), b)
            spots += [top / under for top, under in ((far, a), (c, far)) if under]
    at = lambda t: tuple((1 - t) ** 3 * p + 3 * t * (1 - t) ** 2 * q + 3 * t * t * (1 - t) * r + t ** 3 * s for p, q, r, s in zip(*points))
    return [points[0], points[3], *(at(t) for t in spots if 0 < t < 1)]


_SVG_UNITS = {"": 1, "px": 1, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4, "pt": 96 / 72, "pc": 16}
_SVG_PLACE = ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2")


def _length(node, key, page=None):
    """One size or place of an SVG element in the drawing's own units, a percentage as a part of the page (its width and
    height); None when it depends on something else (em, auto, a page of no known size)."""
    found = re.fullmatch(rf"\s*({_NUM.pattern})\s*([a-zA-Z%]*)\s*", node.get(key, "0"))
    unit = _SVG_UNITS.get(found[2].lower()) if found else None
    if found and found[2] == "%" and page:
        unit = (math.hypot(*page) / math.sqrt(2) if key == "r" else page["y" in key or key == "height"]) / 100
    return None if unit is None else float(found[1]) * unit


def _style(node):
    return dict(part.split(":", 1) for part in "".join((node.get("style") or "").split()).split(";") if ":" in part)


_SVG_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_PLAIN_SELECTOR = re.compile(r"\*|[.#]?[A-Za-z_][\w-]*")


def _svg_rules(root):
    """The colours a drawing's style sheets give, as (weight, selector, colours) with the strongest last, and whether every rule
    about colours is one this reader follows: a tag, a class or an id alone, as drawing programs write them."""
    rules, followed = [], True
    for sheet in (node for node in root.iter() if str(node.tag).split("}")[-1] == "style"):
        text = re.sub(r"/\*.*?\*/|<!--|-->", "", "".join(sheet.itertext()), flags=re.S)
        for selectors, body in _SVG_RULE.findall(text):
            look = {key: value for key, value in _style({"style": body}).items() if key in {"fill", "stroke"}}
            for selector in map(str.strip, selectors.split(",")) if look else ():
                plain = bool(_PLAIN_SELECTOR.fullmatch(selector)) and "!" not in "".join(look.values())
                followed = followed and plain
                if plain:
                    rules.append((("*", ".", "#").index(selector[0]) + 1 if selector[0] in "*.#" else 1.5, selector, look))
        followed = followed and "@" not in text
    return sorted(rules, key=lambda rule: rule[0]), followed


def _ruled(node, name, rules):
    """The colours the style sheets give this element."""
    own = {"*", name, "#" + (node.get("id") or ""), *("." + word for word in (node.get("class") or "").split())}
    return {key: value for _, selector, look in rules if selector in own for key, value in look.items()}


def _element_pieces(node, name, page=None):
    """The outline of an SVG element, in pieces (see _reach)."""
    get = lambda key: _length(node, key, page) or 0.0
    ellipse = lambda x, y, rx, ry, *turn: ([(x, y), (x + rx, y), (x, y + ry)], turn)
    if name in {"rect", "image"}:
        x, y, width, height = map(get, ("x", "y", "width", "height"))
        rx, ry = (min(get(key if node.get(key) else other), side / 2) for key, other, side in (("rx", "ry", width), ("ry", "rx", height)))
        return [ellipse(x + rx, y + ry, -rx, -ry, 0, math.pi / 2), ellipse(x + width - rx, y + ry, rx, -ry, 0, math.pi / 2),
                ellipse(x + rx, y + height - ry, -rx, ry, 0, math.pi / 2), ellipse(x + width - rx, y + height - ry, rx, ry, 0, math.pi / 2)]
    if name in {"circle", "ellipse"}:
        return [ellipse(get("cx"), get("cy"), *map(get, ("r", "r") if name == "circle" else ("rx", "ry")), 0, 2 * math.pi)]
    if name == "line":
        return [([(get("x1"), get("y1")), (get("x2"), get("y2"))], None)]
    if name in {"polygon", "polyline"}:
        values = [float(v) for v in _NUM.findall(node.get("points", ""))]
        corners = list(zip(values[0::2], values[1::2]))
        return [(corners[i:i + 2], None) for i in range(0, len(corners), 2)]
    return _path_pieces(node.get("d")) if name == "path" else []


def _matrix(transforms):
    """The six numbers of a list of SVG transforms, the outermost first; None when one of them has another form."""
    a, b, c, d, e, f = 1, 0, 0, 1, 0, 0
    for kind, args in re.findall(r"(?<!\w)(\w+)\s*\(([^)]*)\)", " ".join(transforms)):
        v = [float(n) for n in _NUM.findall(args)]
        if kind == "translate" and v:
            step = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif kind == "scale" and v:
            step = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif kind == "matrix" and len(v) == 6:
            step = v
        elif kind == "rotate" and v:
            cos, sin = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = v[1:] if len(v) == 3 else (0, 0)
            step = (cos, sin, -sin, cos, x - x * cos + y * sin, y - x * sin - y * cos)
        else:
            return None
        a, b, c, d, e, f = (a * step[0] + c * step[1], b * step[0] + d * step[1], a * step[2] + c * step[3], b * step[2] + d * step[3],
                            a * step[4] + c * step[5] + e, b * step[4] + d * step[5] + f)
    return a, b, c, d, e, f


def _box(pieces, matrix):
    """The smallest upright box around the pieces of an outline once the matrix has moved them."""
    a, b, c, d, e, f = matrix
    reach = [spot for points, turn in pieces for spot in _reach([(a * x + c * y + e, b * x + d * y + f) for x, y in points], turn)]
    xs, ys = [x for x, _ in reach], [y for _, y in reach]
    return (min(xs), min(ys), max(xs), max(ys)) if reach else None


def svg_facts(path):
    """An SVG's shapes, words, colours and bounds. "visible" counts the shapes that can show at all (painted, not hidden, on the
    artboard; a colour may still be that of the page behind it), "external" names the pictures that are not in the file. A shape
    whose place is not followed may show, and is not in the bounds, which are then not exact."""
    root = ElementTree.parse(path).getroot()
    drawn = {"rect", "circle", "ellipse", "path", "polygon", "polyline", "line", "text", "image"}
    shapes, boxes, fills, strokes, exact, shown, external = [], [], set(), set(), True, [], []
    # A style sheet, a script or an animation is not read, so with one of them any shape may show.
    unread = any(re.fullmatch(r"style|script|set|animate\w*", str(node.tag).split("}")[-1]) for node in root.iter())
    rules, followed = _svg_rules(root)

    def walk(node, transforms, look):
        nonlocal exact
        name = node.tag.split("}")[-1]
        if name in {"defs", "clipPath", "mask", "symbol", "metadata", "title", "desc"}:
            return
        transforms = transforms + ([node.get("transform")] if node.get("transform") else [])
        style = _style(node)
        given = {**{key: node.get(key) for key in ("display", "opacity", "visibility", "fill", "stroke") if node.get(key)}, **_ruled(node, name, rules), **style}
        gone = look["gone"] or given.get("display") == "none" or bool(re.fullmatch(r"0*\.?0+%?", given.get("opacity", "1")))
        look = {**look, **{key: given[key] for key in ("visibility", "fill", "stroke") if given.get(key, "inherit") != "inherit"}, "gone": gone,
                # A drawing inside the drawing has a scale of its own, and a style may move a shape, too. A size in the style of
                # the page or of a group moves nothing.
                "placed": look["placed"] and (name != "svg" or node is root) and not style.keys() & {
                    "transform", "translate", "rotate", "scale", *(("d", *_SVG_PLACE) if name in drawn else ())}}
        if name in {"use", "foreignObject"} and not gone:  # a copy of something else in the file, or a piece of a web page: not followed
            shown.append(None)
        if name in drawn:
            shapes.append(name)
            matrix = _matrix(transforms)
            placed = look["placed"] and matrix is not None and (name == "text" or all(_length(node, key, page) is not None for key in _SVG_PLACE))
            box = _box(_element_pieces(node, name, page), matrix) if placed else None
            exact = exact and placed
            if box and placed:
                boxes.append(box)
            painted = name == "image" or any(look[key] not in {"none", "transparent"} for key in ("fill", "stroke"))
            # The parts of a text may have a colour of their own.
            parts = name == "text" and any(part.attrib.keys() & {"fill", "stroke", "visibility", "style"} for part in node.iter() if part is not node)
            drawn_at_all = box or name == "text" or not placed  # a path without a single line draws nothing
            if unread or not gone and drawn_at_all and (parts or painted and look["visibility"] == "visible"):
                shown.append(box if placed and not unread else None)
            link = next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == "href"), "") if name == "image" else ""
            if link and not link.startswith("data:"):
                external.append(link[:300])
        if name in drawn - {"image"} or name in {"tspan", "textPath"}:
            for used, colour in ((fills, look["fill"]), (strokes, look["stroke"])):
                if colour and colour not in {"none", "transparent"}:  # "" is the black nobody chose
                    used.add(colour.lower())
        for child in node:
            walk(child, transforms, look)

    view = [float(v) for v in _NUM.findall(root.get("viewBox", ""))]

    def sized(source):
        size = [_length(source, key) for key in ("width", "height") if source.get(key)]
        return size if len(size) == 2 and None not in size else []

    # A size in the style goes before one in an attribute.
    own, size = sized(root), sized({**root.attrib, **_style(root)})
    artboard = view[2:4] if len(view) == 4 else [float(_NUM.search(root.get(key)).group(0)) for key in ("width", "height")] if own else size or None
    # The page in the drawing's own units: a size in inches without a viewBox is one in pixels.
    left, top, *page = view if len(view) == 4 else [0, 0, *(size or own)]
    walk(root, [], {"gone": False, "placed": True, "visibility": "visible", "fill": "", "stroke": "none"})
    texts = [("".join(node.itertext())).strip() for node in root.iter() if node.tag.endswith("text")]
    bounds = [round(min(b[0] for b in boxes), 2), round(min(b[1] for b in boxes), 2), round(max(b[2] for b in boxes), 2), round(max(b[3] for b in boxes), 2)] if boxes else None
    # A frame that is wider or taller than its viewBox shows what lies beside it as well.
    whole = page and not (size and abs(size[0] * page[1] - size[1] * page[0]) > 0.01 * size[0] * page[1])
    away = lambda b: whole and b and (b[2] < left or b[3] < top or b[0] > left + page[0] or b[1] > top + page[1])
    outside = sum(1 for b in boxes if page and (b[0] < left - 0.5 or b[1] < top - 0.5 or b[2] > left + page[0] + 0.5 or b[3] > top + page[1] + 0.5))
    return {"elements": len(shapes), "kinds": {k: shapes.count(k) for k in sorted(set(shapes))}, "paths": shapes.count("path"), "texts": [t for t in texts if t],
            "width": root.get("width"), "height": root.get("height"), "artboard": artboard, "bounds": bounds, "boundsExact": exact,
            "outsideArtboard": outside, "fills": sorted(fills), "strokes": sorted(strokes), "colours": len(fills | strokes), "coloursFollowed": followed,
            "visible": sum(not away(box) for box in shown), "external": external}


def loudness(path):
    """EBU R128 with ffmpeg (ebur128, true peak): integrated LUFS, loudness range, true peak dBTP, the silence at the
    head and tail and the longest one between (silencedetect at -50 dB), and the channels that hold no sound (None: not known)."""
    ffmpeg, _ = media_tools()
    if not ffmpeg:
        return {"error": "ffmpeg not found (set NEYVIA_FFMPEG)"}
    proc = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW)
    summary = proc.stderr[proc.stderr.rfind("Summary:"):] if "Summary:" in proc.stderr else ""
    grab = lambda pattern: (float(m.group(1)) if (m := re.search(pattern, summary, re.S)) and m.group(1) not in {"-inf", "inf"} else None)
    row = {"integratedLufs": grab(r"I:\s*(-?[\d.]+|-inf) LUFS"), "lraLu": grab(r"LRA:\s*(-?[\d.]+) LU"),
           "truePeakDbtp": grab(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf) dBFS")}
    silence = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-af", "silencedetect=noise=-50dB:d=0.25,astats", "-f", "null", "-"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW).stderr
    starts = [float(v) for v in re.findall(r"silence_start: (-?[\d.]+)", silence)]
    ends = [float(v) for v in re.findall(r"silence_end: (-?[\d.]+)", silence)]
    duration = probe_media(path).get("durationS") or 0
    row["leadingSilenceS"] = round(ends[0], 3) if starts and starts[0] <= 0.01 and ends else 0.0
    row["trailingSilenceS"] = round(duration - starts[-1], 3) if starts and (len(ends) < len(starts) or ends[-1] >= duration - 0.05) else 0.0
    row["longestGapS"] = round(max((end - start for start, end in zip(starts, ends) if start > 0.01 and end < duration - 0.05), default=0.0), 3)
    peaks = re.findall(r"Channel: (\d+).*?Peak level dB: (\S+)", silence, re.S)
    row["silentChannels"] = [int(channel) for channel, peak in peaks if float(peak) <= -90] if peaks else None
    return row


def _arc(centre, radius, start, sweep):
    """An arc's two ends and, between them, the points where it reaches furthest; degrees, counter-clockwise."""
    turns = [start, *(90 * n for n in range(math.floor(start / 90) + 1, math.ceil((start + sweep) / 90))), start + sweep]
    return [(centre[0] + radius * math.cos(math.radians(a)), centre[1] + radius * math.sin(math.radians(a))) for a in turns]


def _outline(corners, closed):
    """The points a polyline goes through: its corners (x, y, bulge) and how far each rounded side reaches."""
    points = []
    for (x, y, bulge), (to_x, to_y, _) in zip(corners, corners[1:] + corners[:1] * closed):
        points.append((x, y))
        # The tangent of a quarter of the arc's angle, below zero when it runs clockwise. Programs leave 1e-16 on a straight
        # side; its centre lies so far away that no digit of the arc would be right.
        if abs(bulge) > 1e-8:
            lift = (1 / bulge - bulge) / 4
            centre = ((x + to_x) / 2 - lift * (to_y - y), (y + to_y) / 2 + lift * (to_x - x))
            first = (x, y) if bulge > 0 else (to_x, to_y)
            start = math.degrees(math.atan2(first[1] - centre[1], first[0] - centre[0]))
            points += _arc(centre, math.dist(centre, first), start, math.degrees(4 * math.atan(abs(bulge))))[1:-1]
    return points + [corner[:2] for corner in corners[-1:] if not closed]


def _undirected(corners, heights=()):
    """The corners (x, y, bulge) of an open outline and their heights, the same whichever end it was drawn from."""
    corners = [(round(x, 6), round(y, 6), round(bulge, 6), round(z, 6)) for (x, y, bulge), z in zip(corners, heights or [0] * len(corners))]
    back = [(x, y, -bulge, z) for (x, y, _, z), (_, _, bulge, _) in zip(corners[::-1], [*corners[-2::-1], (0, 0, 0, 0)])]
    return tuple(min(corners, back))


def _in_world(normal):
    """Where a point of a plane that stands or leans lies. DXF gives it in axes of the plane's own, which follow from the
    plane's normal (codes 210, 220 and 230): in a wall, x runs along the wall and y is its height above the ground."""
    n = [part / math.hypot(*normal) for part in normal]
    along = (-n[1], n[0], 0) if max(abs(n[0]), abs(n[1])) >= 1 / 64 else (n[2], 0, -n[0])
    along = [part / math.hypot(*along) for part in along]
    up = [n[i - 2] * along[i - 1] - n[i - 1] * along[i - 2] for i in range(3)]
    return lambda x, y, z: tuple(round(x * along[i] + y * up[i] + z * n[i], 6) for i in range(3))


def _open_outlines(pieces):
    """How many outlines do not close. A piece is the corners (x, y, bulge, z) of a line, an arc or an open polyline; pieces
    that meet end to end are one outline. It is open when no loop is in it, and one or two loose lines are no outline."""
    joints, parent, seen, cornered = {}, [], set(), []
    near = (0, -1, 1)
    steps = [(i, j, k) for i in near for j in near for k in (near if any(corner[3] for piece in pieces for corner in piece) else (0,))]

    def chain(index):
        while parent[index] != index:
            parent[index] = index = parent[parent[index]]
        return index

    def joint(x, y, z):
        x, y, z = round(x * 1000), round(y * 1000), round(z * 1000)  # ends within a thousandth of a unit meet
        return next((at for i, j, k in steps if (at := (x + i, y + j, z + k)) in joints), (x, y, z))

    for piece in pieces:
        index, ends = len(parent), []
        parent.append(index)
        for x, y, _, z in (piece[0], piece[-1]):
            ends.append(joint(x, y, z))
            parent[chain(index)] = chain(joints.setdefault(ends[-1], index))
        # A piece that lies on another one closes nothing.
        corners = [(*ends[0][:2], piece[0][2]), *(corner[:3] for corner in piece[1:-1]), (*ends[1][:2], 0)]
        shape = _undirected(corners, [ends[0][2], *(corner[3] for corner in piece[1:-1]), ends[1][2]])
        if shape not in seen:
            seen.add(shape)
            cornered.append((index, len(piece) > 2))
    sizes, corners = Counter(chain(index) for index, _ in cornered), Counter(map(chain, joints.values()))
    own = {chain(index) for index, more in cornered if more}
    return sum(corners[at] > size and (size > 2 or at in own) for at, size in sizes.items())


DXF_UNITS = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}


def dxf_facts(path):
    """A DXF's entities with their geometry (no CAD library): kinds, texts, circles with centre and diameter, polylines with
    vertices, dimension values, layers, the unit, the header extents and the bounds of the drawn geometry with the kinds that
    are not in them, the outlines that do not close, and how many entities lie exactly on another one."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    pairs = [(c.strip(), v.strip()) for c, v in zip(lines[0::2], lines[1::2])]
    section, entities, header, current, polyline = None, [], {}, None, None
    for index, (code, value) in enumerate(pairs):
        if code == "0" and value == "SECTION" and index + 1 < len(pairs):
            section = pairs[index + 1][1]
        elif code == "0" and value == "ENDSEC":
            section = None
        elif section == "HEADER" and code == "9":
            header[value] = []
            current = value
        elif section == "HEADER" and header and (code in {"10", "20"} or current == "$INSUNITS"):
            header[current].append(float(value))
        elif section == "ENTITIES" and code == "0":
            entities.append({"kind": value, "codes": []})
        elif section == "ENTITIES" and entities:
            entities[-1]["codes"].append((code, value))
    for entity in entities:  # an old polyline is followed by its corners, each an entity of its own
        if entity["kind"] == "POLYLINE":
            polyline = entity["corners"] = []
        elif entity["kind"] == "VERTEX" and polyline is not None and not int(dict(entity["codes"]).get("70", 0)) & 16:  # 16: a helper point of a curve
            polyline += entity["codes"]
    counts, texts, circles, polylines, dimensions, layers = {}, [], [], [], [], set()
    reach, unmeasured, pieces, drawn, upright = [], set(), [], [], False
    for entity in entities:
        kind, codes = entity["kind"], entity["codes"]
        counts[kind] = counts.get(kind, 0) + 1
        first = {c: v for c, v in reversed(codes)}
        layer = first.get("8", "0")
        layers.add(layer)
        num = lambda c, default=0.0: float(first.get(c, default))
        points, piece, shape, closed = [], [], None, bool(int(num("70")) & 1)
        plane = tuple(round(num(c), 6) for c in ("210", "220", "230"))
        plane = plane if kind != "LINE" and any(plane[:2]) else None  # one that stands or leans
        side = -1 if num("230", 1) < 0 and not plane else 1  # drawn from behind, as mirroring may leave it: x runs the other way
        height = side * (num("38") or num("30"))
        heights = [height, height]
        place = _in_world([num(c) for c in ("210", "220", "230")]) if plane else lambda x, y, z: (x, y, z)
        if kind in {"TEXT", "MTEXT"}:
            texts.append(first.get("1", ""))
        elif kind in {"CIRCLE", "ARC"}:
            start, end = (num("50"), num("51")) if kind == "ARC" else (0, 360)
            points = [(side * x, y) for x, y in _arc((num("10"), num("20")), num("40"), start, (end - start) % 360 or 360)]
            if kind == "CIRCLE":
                circles.append({"center": [*place(side * num("10"), num("20"), height)[:2]], "diameter": round(2 * num("40"), 6), "layer": layer})
                shape = tuple(round(v, 6) for v in (side * num("10"), num("20"), num("40"), height))
            else:
                bulge = side * math.tan(math.radians((end - start) % 360 or 360) / 4)
                piece = [(*points[0], bulge), (*points[-1], 0)]
                shape = _undirected(piece, heights)
        elif kind == "LINE":
            points = [(num("10"), num("20")), (num("11"), num("21"))]
            piece, heights = [(*point, 0) for point in points], [num("30"), num("31")]
            shape = _undirected(piece, heights)
        elif kind == "LWPOLYLINE" or kind == "POLYLINE" and not int(num("70")) & 80:  # 16 and 64: a mesh
            corners, heights = [], []
            for c, v in entity.get("corners", codes):
                if c == "10":
                    corners.append([float(v), 0.0, 0.0])
                    heights.append(height)
                elif corners and c == "30" and float(v):  # a corner of an old polyline may have a height of its own
                    heights[-1] = side * float(v)
                elif corners and c in {"20", "42"}:
                    corners[-1][1 if c == "20" else 2] = float(v)
            corners = [[side * x, y, side * bulge] for x, y, bulge in corners]
            polylines.append({"vertices": [[*place(x, y, z)[:2]] for (x, y, _), z in zip(corners, heights)], "closed": closed, "layer": layer})
            points = _outline(corners, closed)
            piece = [] if closed else corners
            shape = ("closed", *(tuple(round(v, 6) for v in (*corner, z)) for corner, z in zip(corners, heights))) if closed else _undirected(corners, heights)
        elif kind == "DIMENSION":
            dimensions.append(round(num("42"), 6))
        elif kind not in {"VERTEX", "SEQEND", "LEADER", "POINT", "VIEWPORT"}:  # these add nothing to a part's size
            unmeasured.add(kind)
        if points:
            drawn.append((layer, plane, shape))
        if piece:
            upright = upright or bool(plane)
            pieces.append([(*(at := place(x, y, z))[:2], bulge, at[2]) for (x, y, bulge), z in zip(piece, heights)])
        if plane and plane[2] and points:  # what leans reaches furthest at other points than these
            unmeasured.add(kind)
        else:
            reach += [place(x, y, heights[0])[:2] for x, y in points]
    if unmeasured & {"SPLINE", "ELLIPSE"}:  # a curve whose ends are not read may close what looks open
        pieces = [piece for piece in pieces if len(piece) > 2]
    if not upright:  # in a flat drawing a height that was left behind parts no lines that meet
        pieces = [[(x, y, bulge, 0) for x, y, bulge, _ in piece] for piece in pieces]
    xs, ys = [x for x, _ in reach], [y for _, y in reach]
    extmin, extmax = header.get("$EXTMIN") or [], header.get("$EXTMAX") or []
    return {"entities": sum(counts.values()), "kinds": counts, "texts": texts, "circles": circles, "polylines": polylines,
            "dimensions": dimensions, "layers": sorted(layers), "extents": [*extmin[:2], *extmax[:2]] if len(extmin) >= 2 and len(extmax) >= 2 else None,
            "geometryBounds": [round(min(xs), 6), round(min(ys), 6), round(max(xs), 6), round(max(ys), 6)] if xs else None,
            "unmeasured": sorted(unmeasured), "units": DXF_UNITS.get(int((header.get("$INSUNITS") or [0])[0])),
            "openOutlines": _open_outlines(pieces), "duplicates": len(drawn) - len(set(drawn))}


def figcraft_facts(path):
    """A .figcraft file (a zip holding document.json) read without FigCraft: every node with its type, name,
    parent and absolute bounds (child transforms composed), components and the instances made from them."""
    with _Unpacked(path) as archive:
        doc = json.loads(archive.read("document.json"))
    nodes = {int(k): v for k, v in doc["nodes"].items()}

    def multiply(p, c):
        a, b, cc, d, e, f = p
        A, B, C, D, E, F = c
        return [a * A + cc * B, b * A + d * B, a * C + cc * D, b * C + d * D, a * E + cc * F + e, b * E + d * F + f]

    rows = []

    def walk(nid, matrix, depth):
        node = nodes.get(nid)
        if node is None or depth > 64:
            return
        m = [1, 0, 0, 1, 0, 0] if node["type"] == "page" else multiply(matrix, node.get("transform") or [1, 0, 0, 1, 0, 0])
        if node["type"] != "page":
            w, h = node.get("width", 0), node.get("height", 0)
            points = [(m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]) for x, y in ((0, 0), (w, 0), (0, h), (w, h))]
            px, py = [p[0] for p in points], [p[1] for p in points]
            rows.append({"id": nid, "type": node["type"], "name": node.get("name"), "parent": node.get("parent"), "depth": depth,
                         "bounds": [round(min(px), 2), round(min(py), 2), round(max(px) - min(px), 2), round(max(py) - min(py), 2)],
                         **({"component": node["component"]} if "component" in node else {}),
                         **({"characters": node["characters"]} if "characters" in node else {}),
                         **({"layout": node["layout"].get("mode")} if isinstance(node.get("layout"), dict) else {})})
        for child in node.get("children", []):
            walk(child, m, depth + 1)

    for page in doc.get("pages", []):
        walk(page, [1, 0, 0, 1, 0, 0], 0)
    names = {r["id"]: r["name"] for r in rows}
    types = [r["type"] for r in rows]
    return {"kind": "figcraft", "nodes": len(rows), "types": {t: types.count(t) for t in sorted(set(types))},
            "components": [r["name"] for r in rows if r["type"] == "component"],
            "instances": [{"name": r["name"], "component": names.get(r.get("component"), r.get("component")), "bounds": r["bounds"]} for r in rows if r["type"] == "instance"],
            "frames": [{"name": r["name"], "bounds": r["bounds"], "layout": r.get("layout")} for r in rows if r["type"] in {"frame", "component"} and r["depth"] == 1],
            "texts": [r["characters"] for r in rows if r.get("characters")], "tree": rows}


# How much of a long file one receipt shows.
SHOWN = {".docx": {"text": 4000, "headings": 200, "tables": 20}, ".pptx": {"body": 30, "notes": 600}, ".dxf": {"circles": 200, "polylines": 100},
         ".figcraft": {"texts": 200, "tree": 400}}


def observe(path, whole=False):
    """Observe a file without the app that wrote it. A receipt shows the beginning of a long file and names in "cut" what
    goes on: what is not in it may still be in the file. whole=True gives everything, for a check that must see the end."""
    path = Path(path)
    if not path.is_file():
        return {"path": str(path), "exists": False}
    row = {"path": str(path), "exists": True, "bytes": path.stat().st_size, "sha256": _sha(path), "format": path.suffix.lower().lstrip(".")}
    ext = path.suffix.lower()
    try:
        if ext in {".mp4", ".mov", ".mkv", ".webm", ".mxf", ".gif", ".wav", ".aiff", ".aif", ".flac", ".mp3", ".aac", ".m4a"}:
            row.update(probe_media(path))
            if ext in {".wav", ".aiff", ".aif", ".flac", ".mp3", ".aac", ".m4a"} or (row.get("hasAudio") and not row.get("hasVideo")):
                row["peakDb"] = audio_peak_db(path)
                row.update(loudness(path))
        elif ext in {".psd", ".psb"}:
            row.update(psd_layers(path))
        elif ext in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}:
            row.update(image_size(path))
        elif ext in {".docx", ".xlsx", ".pptx"}:
            row.update(ooxml(path))
            if row["kind"] != ext[1:]:
                holds = {"docx": "a Word document", "xlsx": "a workbook", "pptx": "slides"}.get(row["kind"], "no Office document")
                raise CraftError(f"the file is named {ext} but holds {holds}")
        elif ext == ".pdf":
            row.update(pdf_facts(path, whole))
        elif ext == ".svg":
            row.update(svg_facts(path))
        elif ext == ".dxf":
            row.update(dxf_facts(path))
        elif ext == ".figcraft":
            row.update(figcraft_facts(path))
        for facts in [] if whole else [row, *row.get("slide", [])]:
            cut = [key for key, most in SHOWN.get(ext, {}).items() if len(facts.get(key) or "") > most]
            facts.update({key: facts[key][:SHOWN[ext][key]] for key in cut}, **({"cut": cut} if cut else {}))
    except Exception as exc:  # noqa: BLE001 - a malformed output is reported, never trusted
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]
    return row


def frames(video, at, out_dir):
    """Extract up to 200 full-size PNGs and a bounded four-column contact sheet."""
    from PIL import Image, ImageDraw, ImageOps
    at = list(at)
    if not 1 <= len(at) <= 200 or any(isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or t < 0 for t in at):
        raise CraftError("at requires 1-200 finite, non-negative seconds")
    ffmpeg = ffmpeg_tool()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, second in enumerate(at):
        target = out_dir / f"frame-{index + 1:02d}-{float(second):06.2f}s.png"
        subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", str(second), "-i", str(video), "-frames:v", "1", str(target)],
                       capture_output=True, timeout=300, creationflags=NO_WINDOW, check=True)
        paths.append(target)
    sheet = out_dir / "contact-sheet.png"
    columns = min(4, len(paths))
    with Image.open(paths[0]) as first:
        tile_h = min(360, max(1, round(first.height * 640 / first.width)))
    grid = Image.new("RGB", (columns * 640, math.ceil(len(paths) / columns) * (tile_h + 24)), "#111314")
    draw = ImageDraw.Draw(grid)
    for index, path in enumerate(paths):
        x, y = index % columns * 640, index // columns * (tile_h + 24)
        with Image.open(path) as source:
            thumb = ImageOps.contain(source.convert("RGB"), (640, tile_h))
            grid.paste(thumb, (x + (640 - thumb.width) // 2, y + (tile_h - thumb.height) // 2))
        draw.text((x + 6, y + tile_h + 4), f"{index + 1}: {at[index]:.3f}s", fill="white")
    grid.save(sheet)
    return [observe(p) for p in paths], observe(sheet)


# ---------------------------------------------------------------- one headless run per app

def _cmd_pairs(flag, steps, joiner="="):
    out = []
    for step in steps:
        params = step.get("params") or {}
        out += [flag, step["id"] + joiner + json.dumps(params)]
    return out


def _run_args(app, inp, steps, outs, work):
    """Each app's own headless batch form: open (or start new), run the commands in order, save/export."""
    outs = [str(o) for o in outs]
    if app == "filmcraft":
        script = work / "steps.jsonl"
        script.write_text("\n".join(json.dumps({"id": s["id"], "params": s.get("params", {})}) for s in steps), encoding="utf-8")
        save = [o for o in outs if o.lower().endswith(".fcproj")]
        return [*(["--project", inp] if inp else []), "--data-dir", str(work / "data"), "--compact", *(["--save-as", save[0]] if save else ["--save"] if inp else []),
                "run", str(script)], [o for o in outs if not o.lower().endswith(".fcproj")]
    if app == "photocraft":
        args = ["run", inp] if inp else ["run", "--new", json.dumps({"width": 1920, "height": 1080, "name": "Untitled"})]
        for s in steps:
            args += ["--cmd", s["id"], "--params", json.dumps(s.get("params") or {})]
        return args + ["--out", outs[0]], outs[1:]
    if app in {"wordcraft", "gridcraft", "deckcraft", "designcraft", "soundcraft"}:
        head = {"wordcraft": ["run", *(["--file", inp] if inp else [])], "gridcraft": ["run", *(["--in", inp] if inp else [])],
                "deckcraft": ["run", *(["--in", inp] if inp else [])], "designcraft": ["run", *(["--in", inp] if inp else [])],
                "soundcraft": ["run", *(["--in", inp] if inp else [])]}[app]
        args = head + _cmd_pairs("--cmd", steps)
        for o in outs:
            ext = Path(o).suffix.lower()
            if app == "wordcraft":
                args += ["--save", o]
            elif app == "gridcraft":
                args += ["--out", o]
            elif app == "deckcraft":
                args += ["--save" if ext == ".pptx" else "--export", o]
            elif app == "designcraft":
                args += ["--export", o]
            elif app == "soundcraft":
                args += ["--save" if ext == ".scraft" else "--bounce", o]
        return args, []
    if app == "vectorcraft":
        args = ["run", *(["--in", inp] if inp else [])]
        for s in steps:
            args += ["--cmd", s["id"], "--params", json.dumps(s.get("params") or {})]
        return args + [a for o in outs for a in ("--export", o)], []
    if app == "cadcraft":
        args = ["run", inp or "--metric", *_cmd_pairs("--cmd", steps, joiner=" ")]
        for o in outs:
            args += ["--save" if o.lower().endswith((".dxf", ".dwg")) else "--export", o]
        return args, []
    if app == "effectcraft":
        save = [o for o in outs if o.lower().endswith(".ecproj")]
        args = [*(["--project", inp] if inp else ["--empty"]), *(["--save-as", save[0]] if save else []), "run"]
        for s in steps:
            args += [s["id"], json.dumps(s.get("params") or {})]
        return args + ["--json"], [o for o in outs if not o.lower().endswith(".ecproj")]
    if app == "figcraft":
        script = work / "script.json"
        script.write_text(json.dumps([{"command": s["id"], "params": s.get("params", {})} for s in steps]), encoding="utf-8")
        save = [o for o in outs if o.lower().endswith(".figcraft")]
        return ["run", str(script), *(["--in", inp] if inp else []), *(["--out", save[0]] if save else [])], [o for o in outs if not o.lower().endswith(".figcraft")]
    if app == "pdfcraft":
        script = work / "steps.json"
        script.write_text(json.dumps([{"tool": s["id"], "args": s.get("params", {})} for s in steps]), encoding="utf-8")
        # PdfCraft confines every path to --root: the nearest folder holding the input, the outputs and every path a step names.
        named = [v for s in steps for k, v in (s.get("params") or {}).items() if k in {"path", "out"} and isinstance(v, str)]
        named += [p for s in steps for p in (s.get("params") or {}).get("paths", []) if isinstance(p, str)]
        try:
            confined = os.path.commonpath([str(Path(p).resolve().parent) for p in [*([inp] if inp else []), *outs, *named]] or [str(work)])
        except ValueError:  # different drives: PdfCraft refuses what lies outside the input's folder, in its own words
            confined = str(Path(inp).parent if inp else work)
        return ["run", "--script", str(script), "--root", confined], []  # the script itself saves (doc_save)
    if app == "lightcraft":
        if not inp or len(outs) != 1:
            raise CraftError("LightCraft develops one input into one output: give input and one output")
        args = ["render", inp, "-o", outs[0]]
        for s in steps:  # a LightCraft step is a develop control: {"id": "light.exposure", "params": {"value": 0.5}} or an export option
            value = (s.get("params") or {}).get("value")
            args += ["--opt", f"{s['id'].removeprefix('opt.')}={json.dumps(value)}"] if s["id"].startswith("opt.") else ["--set", f"{s['id']}={value}"]
        return args, []
    raise CraftError("No headless run form for " + app)


def _export_extra(app, project, out, work, root):
    """Outputs the batch form cannot write in the same call (FilmCraft/EffectCraft renders, FigCraft exports)."""
    if app == "filmcraft":
        return cli(app, ["--project", project, "--data-dir", str(work / "data"), "--compact", "export", out], root=root, cwd=work, timeout=3600)
    if app == "effectcraft":
        return cli(app, ["--project", project, "render", "--out", out], root=root, cwd=work, timeout=3600)
    if app == "figcraft":
        return cli(app, ["export", project, "-o", out], root=root, cwd=work, timeout=600)
    raise CraftError(f"{app} cannot write {out} in this run")


@checked("craft.output.observed")
def run_app(app, *, root=None, input=None, steps=(), outputs=(), timeout=900):
    """Open (or start new), run engine commands in order, save and export; then observe every output."""
    _known(app)
    if not outputs:
        raise CraftError("Name at least one output file; results are only reported for files Neyvia can observe")
    outputs = [str(Path(o).resolve()) for o in outputs]
    for out in outputs:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
    before = {o: (Path(o).stat().st_mtime_ns if Path(o).exists() else None) for o in outputs}
    work = scratch(root, app)
    args, later = _run_args(app, str(Path(input).resolve()) if input else None, list(steps), outputs, work)
    run = cli(app, args, root=root, cwd=work, timeout=timeout)
    results = json_lines(run["stdout"])
    failed = [r for r in results if isinstance(r, dict) and r.get("ok") is False]
    if failed:
        raise CraftError(f"{_known(app)[0]} refused a step: {json.dumps(failed[0])[:600]}")
    project = next((o for o in outputs if o.lower().endswith((".fcproj", ".ecproj", ".figcraft"))), input)
    for out in later:
        _export_extra(app, project, out, work, root)
    observed = [observe(o) for o in outputs]
    stale = [o["path"] for o in observed if not o["exists"] or (before[o["path"]] is not None and Path(o["path"]).stat().st_mtime_ns == before[o["path"]])]
    if stale:
        raise CraftError(f"{_known(app)[0]} reported success but did not write {', '.join(stale)}")
    return {"ok": True, "app": app, "results": results, "outputs": observed, "seconds": run["seconds"], "work": str(work)}


def commands(app, root=None, filter=None):
    args = {"filmcraft": ["commands", *([filter] if filter else []), "--json"], "photocraft": ["commands", "--json", *(["--filter", filter] if filter else [])],
            "wordcraft": ["commands", "--json"], "pdfcraft": ["tools"], "vectorcraft": ["commands"], "lightcraft": ["commands", "--json"],
            "designcraft": ["commands", *([filter] if filter else [])], "effectcraft": ["commands", "--json", *(["--filter", filter] if filter else [])],
            "gridcraft": ["commands", "--json", *(["--search", filter] if filter else [])], "cadcraft": ["commands", *([filter] if filter else [])],
            "deckcraft": ["commands", *([filter] if filter else [])], "soundcraft": ["commands", *([filter] if filter else [])],
            "figcraft": ["commands", "--json", *(["--filter", filter] if filter else [])]}[app]
    run = cli(app, args, root=root)
    data = json_document(run["stdout"])
    if isinstance(data, dict):
        data = data.get("commands") or data.get("tools") or data
    if data is None:  # a plain table: id, label, menu
        data = [{"id": parts[0], "label": " ".join(parts[1:])} for line in run["stdout"].splitlines() if (parts := line.split())]
    if filter and isinstance(data, list):
        data = [row for row in data if filter.lower() in json.dumps(row).lower()]
    return {"ok": True, "app": app, "count": len(data) if isinstance(data, list) else None, "commands": data}


def info(app, path, root=None):
    """The app's own reading of a file next to Neyvia's independent observation of it."""
    path = str(Path(path).resolve())
    args = {"filmcraft": ["--project", path, "--compact", "inspect"], "photocraft": ["info", path, "--compact"], "wordcraft": ["info", path],
            "pdfcraft": ["info", path], "vectorcraft": ["info", path], "lightcraft": None, "designcraft": ["run", "--in", path, "--cmd", "document.inspect={}"],
            "effectcraft": ["--project", path, "info", "--json"], "gridcraft": ["info", path, "--json"], "cadcraft": ["info", path],
            "deckcraft": ["info", path], "soundcraft": ["info", path], "figcraft": ["info", path, "--json"]}[app]
    reading = None
    if args:
        run = cli(app, args, root=root, allow_fail=True)
        reading = json_document(run["stdout"]) if run["code"] == 0 else {"error": (run["stderr"] or run["stdout"]).strip()[-800:]}
    return {"ok": Path(path).is_file(), "app": app, "reading": reading, "observed": observe(path)}


CONVERT = {"photocraft": ["convert", "{in}", "{out}"], "wordcraft": ["convert", "{in}", "{out}"], "vectorcraft": ["convert", "{in}", "{out}"],
           "gridcraft": ["convert", "{in}", "{out}"], "cadcraft": ["convert", "{in}", "{out}"], "deckcraft": ["convert", "{in}", "{out}"],
           "soundcraft": ["convert", "{in}", "{out}"], "figcraft": ["convert", "{in}", "{out}"], "lightcraft": ["render", "{in}", "-o", "{out}"],
           "pdfcraft": ["render", "{in}", "--page", "1", "--out", "{out}"], "designcraft": ["run", "--in", "{in}", "--export", "{out}"],
           "filmcraft": ["--project", "{in}", "export", "{out}"], "effectcraft": ["--project", "{in}", "render", "--out", "{out}"]}


@checked("craft.output.observed")
def convert(app, input, out, *, root=None, options=(), timeout=3600):
    """Convert or render one file to another format, with the app's own flags (e.g. SoundCraft --normalize)."""
    bad = [o for o in options if not re.fullmatch(r"--?[a-z][a-z0-9-]*|[\w.:+-]+", str(o))]
    if bad:
        raise CraftError("Options are plain CLI flags and values: " + ", ".join(map(str, bad)))
    out = str(Path(out).resolve())
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    before = Path(out).stat().st_mtime_ns if Path(out).exists() else None
    run = cli(app, [*(part.format(**{"in": str(Path(input).resolve()), "out": out}) for part in CONVERT[app]), *map(str, options)], root=root, timeout=timeout)
    seen = observe(out)
    if not seen["exists"] or (before is not None and Path(out).stat().st_mtime_ns == before):
        raise CraftError(f"{_known(app)[0]} reported success but did not write {out}")
    return {"ok": True, "app": app, "outputs": [seen], "said": (run["stdout"] + run["stderr"]).strip()[-400:]}


# ---------------------------------------------------------------- FilmCraft: cut, title, export

def scene_of(seq):
    """The active FilmCraft sequence as a CL Scene: tracks, clips with in/out, effects, transitions, markers."""
    nodes = [{"id": "sequence", "kind": "sequence", "attributes": {"name": seq.get("name")},
              "measurements": {"durationS": round(seq.get("duration", 0) / TICKS, 4), "frames": seq.get("durationFrames"),
                               "width": (seq.get("settings") or {}).get("width"), "height": (seq.get("settings") or {}).get("height")},
              "relations": {}}]
    for kind in ("video", "audio"):
        for track in seq.get(kind, []):
            tid = str(track.get("id"))
            nodes.append({"id": "track:" + tid, "kind": kind + "-track", "attributes": {k: track.get(k) for k in ("name", "muted", "locked", "enabled") if k in track},
                          "measurements": {"clips": len(track.get("items", [])), "transitions": len(track.get("transitions", []))}, "relations": {}})
            for clip in track.get("items", []):
                nodes.append({"id": "clip:" + str(clip.get("clip")), "kind": kind + "-clip",
                              "attributes": {"name": clip.get("name"), "item": clip.get("item"), "effects": [e.get("effect") for e in clip.get("effects", [])]},
                              "measurements": {"startS": round(clip.get("start", 0) / TICKS, 4), "endS": round(clip.get("end", 0) / TICKS, 4),
                                               "inS": round(clip.get("sourceIn", 0) / TICKS, 4), "outS": round(clip.get("sourceOut", 0) / TICKS, 4),
                                               "speed": clip.get("speed")},
                              "relations": {"track": tid}})
    for marker in seq.get("markers", []):
        nodes.append({"id": "marker:" + str(marker.get("id")), "kind": "marker", "attributes": {"name": marker.get("name")},
                      "measurements": {"startS": round(marker.get("start", 0) / TICKS, 4)}, "relations": {}})
    return {"surface": "filmcraft:" + str(seq.get("name", "sequence")), "nodes": nodes}


def film_sequence(project, root=None):
    run = cli("filmcraft", ["--project", project, "--compact", "inspect", "sequence"], root=root)
    return json_document(run["stdout"]) or {}


def _film(project, steps, work, root):
    script = work / f"steps-{uuid.uuid4().hex[:6]}.jsonl"
    script.write_text("\n".join(json.dumps(s) for s in steps), encoding="utf-8")
    rows = json_lines(cli("filmcraft", ["--project", project, "--data-dir", str(work / "data"), "--save", "--compact", "run", str(script)], root=root, cwd=work)["stdout"])
    bad = [r for r in rows if not r.get("ok")]
    if bad:
        raise CraftError("FilmCraft refused " + json.dumps(bad[0])[:500])
    return rows


@checked("craft.output.observed")
def film_assemble(clips, project, *, root=None, title=None, remove=None, width=1920, height=1080, fps=30):
    """Cut real clips into a new sequence: each clip's source in/out, then an optional span removed from the
    assembled timeline (razor both ends, ripple delete), then a centred title on V2. Saves the .fcproj."""
    if not clips:
        raise CraftError("Give at least one clip")
    # Refuse editable input errors before creating a project. Otherwise a typo
    # leaves an empty .fcproj that blocks the user's corrected retry.
    if not all(math.isfinite(float(v)) and float(v) > 0 for v in (width, height, fps)):
        raise CraftError("width, height and fps must be finite positive numbers")
    paths, ranges = [], []
    for clip in clips:
        path = str(Path(clip["path"]).resolve())
        if not Path(path).is_file():
            raise CraftError("Clip not found: " + path)
        try:
            source_in = float(clip.get("in", 0))
            source_out = float(clip.get("out", source_in + 4))
        except (TypeError, ValueError) as exc:
            raise CraftError(f"Clip {path}: in and out must be finite seconds") from exc
        if not math.isfinite(source_in) or not math.isfinite(source_out) or source_in < 0 or source_out <= source_in:
            raise CraftError(f"Clip {path}: in must be nonnegative and out must be after in (finite seconds)")
        paths.append(path)
        ranges.append((source_in, source_out - source_in))
    if remove:
        if len(remove) != 2:
            raise CraftError("remove must be [start, end] in timeline seconds")
        start, end = map(float, remove)
        if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= sum(length for _, length in ranges):
            raise CraftError("remove must be a finite increasing span inside the timeline")
    project = str(Path(project).resolve())
    Path(project).parent.mkdir(parents=True, exist_ok=True)
    if Path(project).exists():
        raise CraftError(f"{project} exists; name a new project file")
    work = scratch(root, "filmcraft")
    cli("filmcraft", ["--data-dir", str(work / "data"), "--save-as", project, "--compact", "exec", "file.newSequence",
                      json.dumps({"name": Path(project).stem, "width": width, "height": height, "fps": fps})], root=root, cwd=work)
    imported = json_lines(cli("filmcraft", ["--project", project, "--data-dir", str(work / "data"), "--save", "--compact", "import", *paths], root=root, cwd=work)["stdout"])[-1]
    if imported.get("errors"):
        raise CraftError("FilmCraft could not import: " + json.dumps(imported["errors"])[:500])
    if len(imported.get("items", [])) != len(clips):
        raise CraftError("FilmCraft did not return one imported item per requested clip")
    items, at, steps = imported["items"], 0.0, []
    for (source_in, length), item in zip(ranges, items):
        steps.append({"id": "timeline.place", "params": {"item": item, "track": "V1", "audioTrack": "A1", "seconds": at,
                                                          "sourceIn": round(source_in * TICKS), "duration": round(length * TICKS)}})
        at += length
    _film(project, steps, work, root)
    if remove:
        start, end = float(remove[0]), float(remove[1])
        _film(project, [{"id": "timeline.razor", "params": {"time": round(start * TICKS)}}, {"id": "timeline.razor", "params": {"time": round(end * TICKS)}}], work, root)
        seq = film_sequence(project, root)
        doomed = [c["clip"] for kind in ("video", "audio") for t in seq.get(kind, []) for c in t.get("items", [])
                  if abs(c["start"] / TICKS - start) < 0.05 and abs(c["end"] / TICKS - end) < 0.05]
        if not doomed:
            raise CraftError(f"No clip spans {start}-{end}s after the razor cuts")
        _film(project, [{"id": "edit.rippleDelete", "params": {"clips": doomed}}], work, root)
    if title:
        text = title if isinstance(title, str) else title["text"]
        seconds = 3.0 if isinstance(title, str) else float(title.get("seconds", 3))
        size = 96 if isinstance(title, str) else int(title.get("size", 96))
        rows = _film(project, [{"id": "graphics.newText", "params": {"text": text, "size": size, "seconds": seconds, "time": 0, "track": 1}}], work, root)
        clip = rows[-1]["result"]["clip"]
        _film(project, [{"id": "graphics.set", "params": {"clip": clip, "layer": 0, "props": {"align": "center", "position": [width / 2, height * 0.86], "shadow": True}}}], work, root)
    seq = film_sequence(project, root)
    expected = round(at - ((float(remove[1]) - float(remove[0])) if remove else 0), 3)
    if abs(seq.get("duration", 0) / TICKS - expected) > 1.5 / fps:
        raise CraftError(f"The sequence is {seq.get('duration', 0) / TICKS:.3f}s, expected {expected}s")
    return {"ok": True, "app": "filmcraft", "project": project, "expectedS": expected, "frames": seq.get("durationFrames"),
            "scene": scene_of(seq), "outputs": [observe(project)]}


@checked("craft.output.observed")
def film_export(project, out, *, root=None, format=None):
    """Export the active sequence and check the file against the sequence: duration, frame count, streams."""
    project, out = str(Path(project).resolve()), str(Path(out).resolve())
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    if Path(out).exists():
        raise CraftError(f"{out} exists; name a new export file")
    seq = film_sequence(project, root)
    work = scratch(root, "filmcraft")
    args = ["--project", project, "--data-dir", str(work / "data"), "--compact", "export", out, *(["--format", format] if format else [])]
    try:
        run = cli("filmcraft", args, root=root, cwd=work, timeout=3600)
    except CraftError as exc:  # FilmCraft 0.8 aborts with 0xC0000409 when a frame buffer allocation fails under memory pressure; once more
        if "0xC0000409" not in str(exc):
            raise
        Path(out).unlink(missing_ok=True)
        run = cli("filmcraft", args, root=root, cwd=work, timeout=3600)
    said = json_lines(run["stdout"])
    seen = observe(out)
    video = next((s for s in seen.get("streams", []) if s["type"] == "video"), {})
    settings = seq.get("settings") or {}
    expected_s = seq.get("durationFrames", 0) / ((settings.get("frame_rate") or {}).get("num", 30) / (settings.get("frame_rate") or {}).get("den", 1))
    checks = {"exists": seen["exists"], "video": bool(video), "size": [video.get("width"), video.get("height")] == [settings.get("width"), settings.get("height")],
              "frames": abs((video.get("frames") or 0) - (seq.get("durationFrames") or -9)) <= 1,
              "duration": abs(seen.get("durationS", 0) - expected_s) <= 0.1, "offlineMedia": not (said and said[-1].get("offlineMedia"))}
    if not all(checks.values()):
        raise CraftError("The export does not match its sequence: " + json.dumps({"checks": checks, "observed": seen, "expectedS": expected_s})[:900])
    return {"ok": True, "app": "filmcraft", "project": project, "outputs": [seen], "checks": checks, "expectedS": round(expected_s, 3),
            "encodeSeconds": run["seconds"]}


# ---------------------------------------------------------------- PhotoCraft: a layered edit from Image Studio

def image_studio_current(root):
    from .ui_command_bus import UICommandBus
    asset = UICommandBus(Path(root)).get("image:requested") or {}
    if not asset.get("path") or not Path(asset["path"]).is_file():
        raise CraftError("Image Studio has no current image; open or generate one first, or pass source")
    return asset


def back_to_studio(root, path, operation, source=None):
    """Hand a Craft result back to Image Studio: it becomes the current image, a revision in Image Studio's history
    (undo returns to the image it came from) and an entry on the Outputs list."""
    from .neyvia_image_tools import import_attachment, publish
    from .neyvia_workspace_tools import workspace_for
    try:
        service = workspace_for(Path(root))
        done = publish(service, str(import_attachment(service, str(path))), action="image.edited",
                       extra={"operation": operation, "producer": operation.split(".")[0], "source": str(source or "")})
    except ValueError as exc:  # Image Studio only holds images inside the workspace (or an approved project)
        return {"ok": False, "operation": operation, "path": str(path), "reason": str(exc)}
    return {"ok": True, "assetId": done["asset"]["id"], "operation": operation, "path": str(path)}


@checked("craft.output.observed")
def photo_layered_edit(out, *, root=None, source=None, title="", blur=6.0, saturation=30):
    """Hand an image to PhotoCraft for a layered edit (a blurred copy, a Hue/Saturation adjustment layer, a
    type layer) saved as PSD; the PSD is then re-opened by PhotoCraft and read again by Neyvia's own reader."""
    origin = "argument"
    if not source:
        asset = image_studio_current(root)
        source, origin = asset["path"], "image-studio:" + str(asset.get("id") or asset.get("sha256", ""))[:40]
    out = str(Path(out).resolve())
    if not out.lower().endswith((".psd", ".psb")):
        raise CraftError("A layered edit is saved as .psd")
    if Path(out).exists():
        raise CraftError(f"{out} exists; name a new file")
    size = image_size(source)
    steps = [{"id": "layer.duplicate", "params": {"name": "Soft"}},
             {"id": "filter.blur.gaussianBlur", "params": {"radius": float(blur)}},
             {"id": "layer.newAdjustmentLayer.hueSaturation", "params": {"saturation": int(saturation)}}]
    if title:
        steps.append({"id": "type.create", "params": {"x": max(24, (size.get("width") or 1920) // 24), "y": max(64, (size.get("height") or 1080) // 7),
                                                      "text": title, "size": max(24, (size.get("height") or 1080) // 12), "color": "#ffffff", "name": "Title"}})
    result = run_app("photocraft", root=root, input=source, steps=steps, outputs=[out])
    reopened = json_document(cli("photocraft", ["info", out, "--compact"], root=root)["stdout"]) or {}
    from .kept_files import _free
    preview = str(_free(Path(out).with_suffix(".preview.png")))
    cli("photocraft", ["convert", out, preview], root=root)
    ours = result["outputs"][0]
    app_layers = [{"name": l.get("name"), "kind": l.get("kind")} for l in reopened.get("layers", [])]
    checks = {"reopened": len(app_layers) == 3 + bool(title),  # background, blurred copy, adjustment, (type)
              "sameLayers": [l["name"] for l in app_layers] == [l["name"] for l in ours.get("layers", [])],
              "typeLayer": not title or any(l["kind"] == "type" for l in ours.get("layers", [])),
              "adjustment": any(l["kind"] == "adjustment" for l in ours.get("layers", [])),
              "size": [ours.get("width"), ours.get("height")] == [size.get("width"), size.get("height")]}
    if not all(checks.values()):
        raise CraftError("The PSD does not hold the layered edit: " + json.dumps({"checks": checks, "app": app_layers, "observed": ours.get("layers")})[:900])
    studio = back_to_studio(root, preview, "photocraft.layered_edit", source) if root and origin.startswith("image-studio:") else None
    return {"ok": True, "app": "photocraft", "source": str(source), "origin": origin, "outputs": [ours, observe(preview)],
            "layers": app_layers, "checks": checks, "preview": preview, "studio": studio}


# ---------------------------------------------------------------- game assets for mods (PhotoCraft, VectorCraft, EffectCraft)

_ASSET_NAME = re.compile(r"[a-z0-9_][a-z0-9_-]{0,59}")


def _asset_files(out, name, *suffixes):
    if not _ASSET_NAME.fullmatch(str(name or "")):
        raise CraftError("name must be 1-60 lowercase letters, digits, _ or - (it becomes the file name a game loads)")
    folder = Path(out).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / (name + suffix) for suffix in suffixes]
    taken = [str(p) for p in paths if p.exists()]
    if taken:
        raise CraftError("Already exists (assets are never overwritten): " + ", ".join(taken))
    return paths


def seam(path):
    """How well a texture tiles: mean difference across opposite edges, 0 (seamless) to 1."""
    from PIL import Image
    import numpy as np
    with Image.open(path) as image:
        pixels = np.asarray(image.convert("RGB"), dtype=float) / 255
    return round(float((np.abs(pixels[:, 0] - pixels[:, -1]).mean() + np.abs(pixels[0] - pixels[-1]).mean()) / 2), 4)


def tile_detail(path):
    """The texture's own pixel-to-pixel difference on the same scale as seam(): a seamless tile's edges differ by about
    this much, so a detailed texture (soil, leaves) is judged against its detail, not against a flat 0."""
    from PIL import Image
    import numpy as np
    with Image.open(path) as image:
        pixels = np.asarray(image.convert("RGB"), dtype=float) / 255
    return round(float((np.abs(np.diff(pixels, axis=1)).mean() + np.abs(np.diff(pixels, axis=0)).mean()) / 2), 4)


def _alpha(path, points):
    from PIL import Image
    with Image.open(path) as image:
        rgba = image.convert("RGBA")
        return [rgba.getpixel((min(rgba.width - 1, int(x * rgba.width)), min(rgba.height - 1, int(y * rgba.height))))[3] for x, y in points]


@checked("craft.output.observed")
def photo_texture(out, name, *, root=None, source=None, size=64, saturation=15):
    """A game texture from an image (Image Studio's current one by default): PhotoCraft crops it to a centred square
    and adds a Hue/Saturation adjustment layer (kept in a layered PSD), then writes the size x size PNG a game loads.
    Neyvia reads both back and measures how well the PNG tiles."""
    size = int(size)
    if size & (size - 1) or not 8 <= size <= 2048:
        raise CraftError("size must be a power of two from 8 to 2048 (game engines expect it)")
    png, psd = _asset_files(out, name, ".png", ".psd")
    origin = "argument"
    if not source:
        asset = image_studio_current(root)
        source, origin = asset["path"], "image-studio:" + str(asset.get("id") or asset.get("sha256", ""))[:40]
    dims = image_size(source)
    if not dims.get("width"):
        raise CraftError(f"Not a readable image: {source}")
    side = min(dims["width"], dims["height"])
    layered = run_app("photocraft", root=root, input=source, steps=[
        {"id": "image.canvasSize", "params": {"width": side, "height": side, "anchor": "center"}},
        {"id": "layer.newAdjustmentLayer.hueSaturation", "params": {"saturation": int(saturation)}}], outputs=[psd])
    flat = run_app("photocraft", root=root, input=psd, steps=[{"id": "image.imageSize", "params": {"width": size, "height": size, "resample": "bicubic"}}],
                   outputs=[png])
    seen, kept = flat["outputs"][0], layered["outputs"][0]
    checks = {"size": [seen.get("width"), seen.get("height")] == [size, size], "square": [kept.get("width"), kept.get("height")] == [side, side],
              "adjustment": any(layer.get("kind") == "adjustment" for layer in kept.get("layers", []))}
    if not all(checks.values()):
        raise CraftError("The texture is not what was asked: " + json.dumps({"checks": checks, "png": seen, "psd": kept})[:900])
    return {"ok": True, "app": "photocraft", "origin": origin, "source": str(source), "png": str(png), "psd": str(psd), "size": size,
            "seam": seam(png), "checks": checks, "outputs": [seen, kept]}


_ICON_SHAPES = {
    "star": lambda: {"id": "shape.star", "params": {"cx": 128, "cy": 128, "radius1": 92, "radius2": 40}},
    "circle": lambda: {"id": "shape.ellipse", "params": {"x": 48, "y": 48, "width": 160, "height": 160}},
    "square": lambda: {"id": "shape.rectangle", "params": {"x": 60, "y": 60, "width": 136, "height": 136, "radius": 18}},
    "diamond": lambda: {"id": "shape.rectangle", "params": {"x": 68, "y": 68, "width": 120, "height": 120, "rotation": 45}},
    "hexagon": lambda: {"id": "shape.polygon", "params": {"cx": 128, "cy": 128, "radius": 92, "sides": 6}},
}


@checked("craft.output.observed")
def vector_icon(out, name, *, root=None, shape="star", color="#ffd166", background="#1f6f4a", letter="", sizes=(16, 32, 64)):
    """A game/inventory icon drawn by VectorCraft on a transparent 256 px artboard (SVG plus PNG), scaled by Neyvia to
    each requested size; corners must stay transparent and the centre opaque."""
    if shape not in _ICON_SHAPES:
        raise CraftError("shape must be one of " + ", ".join(_ICON_SHAPES))
    sizes = sorted({int(s) for s in sizes or (64,)}, reverse=True)
    if not all(8 <= s <= 1024 for s in sizes):
        raise CraftError("sizes must be 8 to 1024 px")
    svg, master = _asset_files(out, name, ".svg", "-256.png")
    scaled = [Path(out).resolve() / f"{name}-{s}.png" for s in sizes]
    if any(p.exists() for p in scaled):
        raise CraftError("An icon size already exists; name a new icon")
    steps = [{"id": "file.new", "params": {"width": 256, "height": 256, "units": "Pixels", "backgroundContents": "transparent", "name": name}}]
    if background:
        steps += [{"id": "shape.ellipse", "params": {"x": 8, "y": 8, "width": 240, "height": 240}}, {"id": "paint.setFill", "params": {"color": background}}]
    steps += [_ICON_SHAPES[shape](), {"id": "paint.setFill", "params": {"color": color}}]
    if letter:
        steps.append({"id": "text.create", "params": {"x": 128, "y": 160, "text": str(letter)[:2], "size": 96, "justify": "center", "color": "#ffffff"}})
    done = run_app("vectorcraft", root=root, steps=steps, outputs=[svg, master])
    from PIL import Image
    with Image.open(master) as image:
        rgba = image.convert("RGBA")
        for size, path in zip(sizes, scaled):
            rgba.resize((size, size), Image.LANCZOS).save(path)
    corner, centre = _alpha(master, [(0.01, 0.01), (0.5, 0.5)])
    rows = [observe(p) for p in scaled]
    checks = {"transparentCorner": corner == 0, "opaqueCentre": centre == 255, "sizes": [r.get("width") for r in rows] == sizes,
              "svg": done["outputs"][0].get("elements", 0) >= 1 + bool(background)}
    if not all(checks.values()):
        raise CraftError("The icon is not usable: " + json.dumps({"checks": checks, "svg": done["outputs"][0]})[:900])
    return {"ok": True, "app": "vectorcraft", "png": str(scaled[0]), "pngs": {str(s): str(p) for s, p in zip(sizes, scaled)}, "svg": str(svg),
            "checks": checks, "outputs": [*rows, *done["outputs"]]}


@checked("craft.output.observed")
def effect_sprite(out, name, *, root=None, shape="star", color="#3ddc84", stroke="#0b3d2a", frames=16, size=64, spin=360.0, pulse=0.0):
    """An animated game sprite: EffectCraft animates a shape layer over one second (spin and pulse keyframes) and
    renders every frame with transparency; Neyvia stacks them into a vertical sprite sheet with an atlas (Luanti
    vertical_frames, or any engine's frame grid). Frames must differ (it moves) and keep transparent corners."""
    frames, size = int(frames), int(size)
    if not 2 <= frames <= 64 or not 16 <= size <= 512:
        raise CraftError("frames 2-64 and size 16-512 px")
    if shape not in {"star", "ellipse", "rect", "rounded", "polygon"}:
        raise CraftError("shape must be star, ellipse, rect, rounded or polygon")
    sheet, atlas, preview, project = _asset_files(out, name, ".png", ".atlas.json", ".preview.mp4", ".ecproj")
    steps = [{"id": "comp.new", "params": {"name": name, "width": size, "height": size, "frameRate": frames, "duration": 1}},
             {"id": "layer.newShape", "params": {"kind": shape, "name": "Sprite", "size": [round(size * 0.75)] * 2, "fill": color, "stroke": stroke,
                                                 "strokeWidth": max(1, size // 32), "position": [size / 2, size / 2]}}]
    if spin:
        steps += [{"id": "prop.addKey", "params": {"layer": 1, "path": "transform/rotation", "time": 0, "value": 0}},
                  {"id": "prop.addKey", "params": {"layer": 1, "path": "transform/rotation", "time": 1, "value": float(spin)}}]
    if pulse:
        steps += [{"id": "prop.addKey", "params": {"layer": 1, "path": "transform/scale", "time": t, "value": [v, v]}}
                  for t, v in ((0, 100), (0.5, 100 + float(pulse)), (1, 100))]
    made = run_app("effectcraft", root=root, steps=steps, outputs=[project, preview])
    work = scratch(root, "effectcraft")
    stills = []
    for index in range(frames):
        target = work / f"frame-{index:03d}.png"
        cli("effectcraft", ["--project", str(project), "render-frame", "--frame", str(index), "--out", str(target), "--transparent"], root=root, cwd=work)
        stills.append(target)
    from PIL import Image
    strip = Image.new("RGBA", (size, size * frames), (0, 0, 0, 0))
    digests = set()
    for index, path in enumerate(stills):
        with Image.open(path) as image:
            frame = image.convert("RGBA")
            if frame.size != (size, size):
                raise CraftError(f"EffectCraft rendered frame {index} at {frame.size}, not {size}x{size}")
            digests.add(hashlib.sha256(frame.tobytes()).hexdigest())
            strip.paste(frame, (0, index * size))
    strip.save(sheet)
    corner, centre = _alpha(stills[0], [(0.02, 0.02), (0.5, 0.5)])
    atlas.write_text(json.dumps({"schema": "neyvia.sprite-sheet.v1", "image": sheet.name, "frames": frames, "fps": frames, "frameWidth": size,
                                 "frameHeight": size, "layout": "vertical", "rects": [[0, i * size, size, size] for i in range(frames)],
                                 "luanti": {"type": "vertical_frames", "aspect_w": size, "aspect_h": size, "length": 1.0}}, indent=1), encoding="utf-8")
    seen = observe(sheet)
    checks = {"frames": len(stills) == frames, "sheet": [seen.get("width"), seen.get("height")] == [size, size * frames],
              "moves": len(digests) > 1 if (spin or pulse) else True, "transparentCorner": corner == 0, "opaqueCentre": centre > 0}
    if not all(checks.values()):
        raise CraftError("The sprite sheet is not usable: " + json.dumps({"checks": checks, "distinctFrames": len(digests)}))
    return {"ok": True, "app": "effectcraft", "sheet": str(sheet), "atlas": str(atlas), "preview": str(preview), "frames": frames, "distinctFrames": len(digests),
            "checks": checks, "outputs": [seen, observe(atlas), *made["outputs"][::-1]]}


# ---------------------------------------------------------------- real round trips

def footage():
    """Real footage for the FilmCraft round trip: NEYVIA_CRAFT_FOOTAGE (a folder of clips), else Neyvia's own
    screen recordings on this PC; None when there is none (then the proof is skipped, never faked)."""
    from .runs_root import runs_root
    for folder in (os.environ.get("NEYVIA_CRAFT_FOOTAGE"), runs_root() / "29-RECAP/A"):
        if folder and Path(folder).is_dir():
            clips = sorted(p for p in Path(folder).glob("*.mp4") if p.stat().st_size > 100_000)
            if len(clips) >= 2:
                return clips
    return None


def _still(base, root):
    """A real image: the first frame of real footage, else None."""
    clips = footage()
    if not clips:
        return None
    ffmpeg = ffmpeg_tool()
    target = base / "still.png"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", "2", "-i", str(clips[0]), "-frames:v", "1", str(target)], capture_output=True,
                   timeout=120, creationflags=NO_WINDOW, check=True)
    return target


def verify(app, root=None):
    """One real round trip for an app: write a document headless, then re-open it with the app and observe it
    with Neyvia's own reader. Returns passed plus the evidence."""
    base = scratch(root, app) / "verify"
    base.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    checks, evidence = {}, {}
    if app == "filmcraft":
        clips = footage()
        if not clips:
            return {"passed": False, "skipped": "no real footage (set NEYVIA_CRAFT_FOOTAGE to a folder of clips)"}
        made = film_assemble([{"path": clips[0], "in": 1, "out": 4}, {"path": clips[1], "in": 1, "out": 4}], base / "cut.fcproj",
                             root=root, title="Neyvia x FilmCraft", remove=[2.0, 2.5])
        out = film_export(made["project"], base / "cut.mp4", root=root)
        stills, sheet = frames(base / "cut.mp4", [0.5, 2.2, 4.5], base / "frames")
        checks = {**out["checks"], "duration5s": abs(out["outputs"][0]["durationS"] - 5.5) <= 0.1, "frames": all(s["exists"] for s in stills)}
        evidence = {"export": out["outputs"][0], "sheet": sheet["path"], "scene": made["scene"]}
    elif app == "photocraft":
        still = _still(base, root)
        if not still:
            return {"passed": False, "skipped": "no real image to edit"}
        done = photo_layered_edit(base / "edit.psd", root=root, source=still, title="Neyvia x PhotoCraft")
        checks, evidence = done["checks"], {"psd": done["outputs"][0], "preview": done["outputs"][1]["path"]}
    elif app == "wordcraft":
        done = run_app(app, root=root, steps=[{"id": "text.insert", "params": {"text": "Neyvia report"}}, {"id": "text.newParagraph", "params": {}},
                                              {"id": "text.insert", "params": {"text": "Craft round trip"}}], outputs=[base / "report.docx"])
        pdf = convert(app, base / "report.docx", base / "report.pdf", root=root)
        doc = done["outputs"][0]
        checks = {"paragraphs": doc.get("paragraphs", 0) >= 2, "text": "Craft round trip" in doc.get("text", ""), "pdf": pdf["outputs"][0].get("pages") == 1,
                  "reopened": (info(app, base / "report.docx", root)["reading"] or {}).get("paragraphs") == 2}
        evidence = {"docx": doc, "pdf": pdf["outputs"][0]}
    elif app == "pdfcraft":
        source = base / "source.pdf"
        if status("wordcraft", root).get("ok"):
            run_app("wordcraft", root=root, steps=[{"id": "text.insert", "params": {"text": "Page one"}}], outputs=[base / "src.docx"])
            convert("wordcraft", base / "src.docx", source, root=root)
        else:
            source.write_bytes(_minimal_pdf("Page one"))
        cli(app, ["edit", source, "--out", base / "edited.pdf", "--insert-blank", "1", "--title", "Neyvia proof", "--author", "Neyvia"], root=root)
        reading = info(app, base / "edited.pdf", root)
        text = cli(app, ["text", base / "edited.pdf"], root=root)["stdout"]
        checks = {"pages": (reading["reading"] or {}).get("pages") == 2, "title": (reading["reading"] or {}).get("title") == "Neyvia proof",
                  "text": "Page one" in text, "observed": reading["observed"].get("complete") is True}
        evidence = {"pdf": reading["observed"], "reading": {k: (reading["reading"] or {}).get(k) for k in ("pages", "title", "author", "producer")}}
    elif app == "gridcraft":
        steps = [{"id": "cell.set", "params": {"cell": c, "input": v}} for c, v in (("A1", "Item"), ("B1", "Qty"), ("A2", "Clips"), ("B2", "2"),
                                                                                    ("A3", "Frames"), ("B3", "270"), ("B4", "=SUM(B2:B3)"))]
        done = run_app(app, root=root, steps=steps, outputs=[base / "sheet.xlsx"])
        cells = done["outputs"][0].get("cells", {})
        reread = cli(app, ["cat", base / "sheet.xlsx", "--range", "B4"], root=root)["stdout"].strip()
        checks = {"formula": cells.get("B4", {}).get("formula") == "=SUM(B2:B3)", "value": cells.get("B4", {}).get("value") == "272", "reopened": reread == "272"}
        evidence = {"xlsx": done["outputs"][0]}
    elif app == "deckcraft":
        done = run_app(app, root=root, steps=[{"id": "insert.textBox", "params": {"rect": [60, 60, 800, 120], "text": "Neyvia x DeckCraft"}},
                                              {"id": "slide.new", "params": {"layout": "title"}}], outputs=[base / "deck.pptx"])
        cli(app, ["render", base / "deck.pptx", "--slide", "1", "--scale", "0.5", base / "slide1.png"], root=root)
        deck = done["outputs"][0]
        reading = info(app, base / "deck.pptx", root)["reading"] or {}
        checks = {"slides": deck.get("slides") == 2, "text": any("Neyvia x DeckCraft" in t for t in deck.get("texts", [])),
                  "reopened": len(reading.get("slides", [])) == 2, "render": observe(base / "slide1.png").get("width") == 480}
        evidence = {"pptx": deck, "render": str(base / "slide1.png")}
    elif app == "designcraft":
        done = run_app(app, root=root, steps=[{"id": "file.new", "params": {"preset": "A4"}}, {"id": "frame.create", "params": {"rect": [60, 60, 535, 200], "content": "text"}},
                                              {"id": "text.insert", "params": {"text": "Neyvia x DesignCraft"}}], outputs=[base / "page.pdf", base / "page.png"])
        pdf, png = done["outputs"]
        text = cli("pdfcraft", ["text", base / "page.pdf"], root=root)["stdout"] if status("pdfcraft", root).get("ok") else None
        checks = {"pdfPages": pdf.get("pages") == 1, "png": png.get("width") == 595, "text": text is None or "DesignCraft" in text}
        evidence = {"pdf": pdf, "png": png["path"], "pdfText": (text or "").strip()[:200]}
    elif app == "vectorcraft":
        done = run_app(app, root=root, steps=[{"id": "shape.rectangle", "params": {"x": 40, "y": 40, "width": 300, "height": 160, "radius": 16}},
                                              {"id": "shape.star", "params": {"cx": 480, "cy": 120, "radius1": 70, "radius2": 30}},
                                              {"id": "text.create", "params": {"x": 60, "y": 260, "text": "Neyvia x VectorCraft", "size": 32}}],
                       outputs=[base / "logo.svg", base / "logo.png"])
        svg = done["outputs"][0]
        reading = info(app, base / "logo.svg", root)["reading"] or {}
        checks = {"elements": svg.get("elements", 0) >= 3, "text": any("VectorCraft" in t for t in svg.get("texts", [])),
                  "reopened": bool(reading.get("artboards")), "png": done["outputs"][1].get("width", 0) > 0}
        evidence = {"svg": svg, "png": done["outputs"][1]["path"]}
    elif app == "cadcraft":
        done = run_app(app, root=root, steps=[{"id": "line", "params": {"points": [[0, 0], [100, 0], [100, 60], [0, 60]], "closed": True}},
                                              {"id": "circle.cd", "params": {"center": [50, 30], "diameter": 40}},
                                              {"id": "text", "params": {"at": [5, 65], "text": "NEYVIA PLATE", "height": 6}}],
                       outputs=[base / "plate.dxf", base / "plate.png"])
        dxf = done["outputs"][0]
        reading = info(app, base / "plate.dxf", root)["reading"] or {}
        checks = {"entities": dxf.get("kinds", {}).get("CIRCLE") == 1 and dxf.get("kinds", {}).get("TEXT") == 1,
                  "text": "NEYVIA PLATE" in dxf.get("texts", []), "reopened": reading.get("entityCount") == dxf.get("entities")}
        evidence = {"dxf": dxf, "png": done["outputs"][1]["path"]}
    elif app == "soundcraft":
        source = base / "tone.wav"
        ffmpeg = ffmpeg_tool()
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3:sample_rate=48000", "-af", "volume=-18dB", "-ac", "2", str(source)],
                       capture_output=True, timeout=120, creationflags=NO_WINDOW, check=True)
        done = convert(app, source, base / "normalized.wav", root=root, options=["--normalize", "--bit-depth", "24"])
        seen = done["outputs"][0]
        reading = info(app, base / "normalized.wav", root)["reading"] or {}
        checks = {"duration": abs(seen.get("durationS", 0) - 3) < 0.05, "louder": (seen.get("peakDb") or -99) > -3,
                  "reopened": abs((reading.get("seconds") or 0) - 3) < 0.05}
        evidence = {"wav": seen, "sourcePeakDb": audio_peak_db(source), "input": "a generated 440 Hz tone at -18 dB, normalized by SoundCraft"}
    elif app == "lightcraft":
        still = _still(base, root)
        if not still:
            return {"passed": False, "skipped": "no real photo to develop"}
        done = run_app(app, root=root, input=still, steps=[{"id": "light.exposure", "params": {"value": 0.6}}, {"id": "color.saturation", "params": {"value": 30}},
                                                           {"id": "opt.longEdge", "params": {"value": 1200}}], outputs=[base / "developed.jpg"])
        seen = done["outputs"][0]
        before, after = _luma(still), _luma(base / "developed.jpg")
        checks = {"size": seen.get("width") == 1200, "brighter": after is not None and before is not None and after > before}
        evidence = {"jpg": seen, "lumaBefore": before, "lumaAfter": after}
    elif app == "effectcraft":
        done = run_app(app, root=root, steps=[{"id": "comp.new", "params": {"name": "Title", "width": 1280, "height": 720, "frameRate": 30, "duration": 3}},
                                              {"id": "layer.newText", "params": {"text": "Neyvia x EffectCraft", "name": "Title", "size": 72, "fill": "#ffffff", "position": [640, 360]}}],
                       outputs=[base / "title.ecproj", base / "title.mp4"])
        video = done["outputs"][1]
        stills, sheet = frames(base / "title.mp4", [1.5], base / "frames")
        stream = next((s for s in video.get("streams", []) if s["type"] == "video"), {})
        checks = {"duration": abs(video.get("durationS", 0) - 3) < 0.05, "frames": stream.get("frames") == 90, "size": [stream.get("width"), stream.get("height")] == [1280, 720]}
        evidence = {"mp4": video, "frame": stills[0]["path"]}
    elif app == "figcraft":
        done = run_app(app, root=root, steps=[{"id": "frame.create", "params": {"x": 0, "y": 0, "width": 800, "height": 450, "name": "Card"}},
                                              {"id": "shape.rectangle", "params": {"x": 40, "y": 40, "width": 720, "height": 120, "parent": 2}},
                                              {"id": "text.create", "params": {"text": "Neyvia x FigCraft", "x": 60, "y": 200, "parent": 2, "props": {"fontSize": 48}}}],
                       outputs=[base / "card.figcraft"])
        cli(app, ["export", base / "card.figcraft", "-o", base / "card.png", "--node", "Card"], root=root)
        reading = info(app, base / "card.figcraft", root)["reading"] or {}
        png = observe(base / "card.png")
        checks = {"png": [png.get("width"), png.get("height")] == [800, 450], "reopened": "Card" in json.dumps(reading), "notBlank": not _blank(base / "card.png")}
        evidence = {"figcraft": done["outputs"][0], "png": png}
    else:
        raise ValueError("Unknown Craft app: " + app)
    result = {"passed": bool(checks) and all(checks.values()), "app": app, "version": status(app, root).get("version"), "checks": checks,
              "evidence": evidence, "seconds": round(time.perf_counter() - started, 2), "folder": str(base)}
    report = base / "round-trip.json"
    report.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    made = list(dict.fromkeys(row["path"] for row in evidence.values() if isinstance(row, dict) and row.get("path") and Path(row["path"]).is_file()))
    return {**result, "ok": result["passed"], "outputs": [*(observe(path) for path in made), observe(report)]}  # the real artifacts first, the report last


def _luma(path):
    try:
        from PIL import Image, ImageStat
        with Image.open(path) as image:
            return round(ImageStat.Stat(image.convert("L")).mean[0], 2)
    except Exception:  # noqa: BLE001
        return None


def _blank(path):
    try:
        from PIL import Image, ImageStat
        with Image.open(path) as image:
            return max(ImageStat.Stat(image.convert("L")).stddev) < 1.0
    except Exception:  # noqa: BLE001
        return False


def _minimal_pdf(text):
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ---------------------------------------------------------------- mod actions (apps/<app>/<app>_mod.py)

def _path(args, key, root):
    value = args.get(key)
    if not value:
        return None
    path = Path(value)
    return str(path if path.is_absolute() else Path(root) / path)


def mod_actions(app):
    """The functions every Craft mod exposes; each takes (args, *, root) like any Neyvia mod action."""
    from .kept_files import around

    def a_status(args, *, root):
        return status(app, root)

    def a_link(args, *, root):
        return link(app, args["path"], root)

    def a_commands(args, *, root):
        return commands(app, root, args.get("filter"))

    def a_info(args, *, root):
        return info(app, _path(args, "file", root), root)

    def a_run(args, *, root):
        outputs = [_path({"o": o}, "o", root) for o in args.get("outputs") or []]
        return around(outputs, lambda: run_app(app, root=root, input=_path(args, "input", root), steps=args.get("steps") or [], outputs=outputs))

    def a_convert(args, *, root):
        out = _path(args, "out", root)
        return around([out] if out else [], lambda: convert(app, _path(args, "input", root), out, root=root, options=args.get("options") or ()))

    def a_verify(args, *, root):
        return verify(app, root)

    def a_judge(args, *, root):
        from .laya_craft import judge_file
        return judge_file(_path(args, "file", root), args.get("brief") or {}, root=root, render=args.get("render", True), record=True)  # LAYA learns from every judged output

    def a_window(args, *, root):
        from .craft_gui import window
        return window(app, _path(args, "file", root), root=root, out=_path(args, "out", root), click=args.get("click"), expect=args.get("expect"),
                      record=float(args.get("record") or 0))

    actions = {"status": a_status, "link": a_link, "commands": a_commands, "info": a_info, "run": a_run, "convert": a_convert, "verify": a_verify,
               "judge": a_judge, "window": a_window}
    actions.update(_verb_actions(app))
    if app == "filmcraft":
        def a_assemble(args, *, root):
            return film_assemble([{**c, "path": _path(c, "path", root)} for c in args["clips"]], _path(args, "project", root), root=root,
                                 title=args.get("title"), remove=args.get("remove"), width=args.get("width", 1920), height=args.get("height", 1080),
                                 fps=args.get("fps", 30))

        def a_export(args, *, root):
            return film_export(_path(args, "project", root), _path(args, "out", root), root=root, format=args.get("format"))

        def a_inspect(args, *, root):
            seq = film_sequence(_path(args, "project", root), root)
            return {"ok": True, "scene": scene_of(seq), "sequence": seq}

        def a_frames(args, *, root):
            out = _path(args, "out", root)

            def work():
                stills, sheet = frames(_path(args, "video", root), args.get("at") or [0.5], out)
                return {"ok": all(s["exists"] for s in stills) and sheet["exists"], "outputs": [*stills, sheet], "sheet": sheet["path"]}
            return around([(out, "frame-*.png", "contact-sheet.png")] if out else [], work)

        actions.update(assemble=a_assemble, export=a_export, inspect=a_inspect, frames=a_frames)
    if app == "photocraft":
        def a_layered_edit(args, *, root):
            return photo_layered_edit(_path(args, "out", root), root=root, source=_path(args, "source", root), title=args.get("title", ""),
                                      blur=args.get("blur", 6.0), saturation=args.get("saturation", 30))

        actions["layered_edit"] = a_layered_edit

        def a_texture(args, *, root):
            return photo_texture(_path(args, "out", root), args["name"], root=root, source=_path(args, "source", root), size=args.get("size", 64),
                                 saturation=args.get("saturation", 15))

        actions["texture"] = a_texture
    if app == "vectorcraft":
        def a_icon(args, *, root):
            return vector_icon(_path(args, "out", root), args["name"], root=root, shape=args.get("shape", "star"), color=args.get("color", "#ffd166"),
                               background=args.get("background", "#1f6f4a"), letter=args.get("letter", ""), sizes=args.get("sizes") or (16, 32, 64))

        actions["icon"] = a_icon
    if app == "effectcraft":
        def a_sprite(args, *, root):
            return effect_sprite(_path(args, "out", root), args["name"], root=root, shape=args.get("shape", "star"), color=args.get("color", "#3ddc84"),
                                 stroke=args.get("stroke", "#0b3d2a"), frames=args.get("frames", 16), size=args.get("size", 64), spin=args.get("spin", 360),
                                 pulse=args.get("pulse", 0))

        actions["sprite"] = a_sprite
    return {verb: _primary(function) for verb, function in actions.items()}


def _verb_actions(app):
    """The app's own verbs (grant_agent.craft_verbs), bound as mod actions with workspace-relative paths."""
    from . import craft_verbs as V
    P = _path
    table = {
        "vectorcraft": {"draw": lambda a, root: V.vector_draw(P(a, "out", root), root=root, width=a.get("width", 512), height=a.get("height", 512),
                                                              shapes=a.get("shapes") or [], texts=a.get("texts") or [], formats=a.get("formats", ["png"]))},
        "figcraft": {"components": lambda a, root: V.fig_components(P(a, "out", root), root=root, component=a.get("component"), screen=a.get("screen"),
                                                                    items=a.get("items") or [], scale=a.get("scale", 1))},
        "cadcraft": {"part": lambda a, root: V.cad_part(P(a, "out", root), root=root, width=a.get("width", 120), height=a.get("height", 80), fillet=a.get("fillet", 0),
                                                        holes=a.get("holes") or [], slots=a.get("slots") or [], dimensions=a.get("dimensions", True), title=a.get("title", ""))},
        "gridcraft": {"table": lambda a, root: V.grid_table(P(a, "out", root), root=root, rows=a.get("rows") or [], sheet=a.get("sheet", "Sheet1"),
                                                            totals=a.get("totals", ["sum"]), number_format=a.get("numberFormat", "#,##0.00"), chart=a.get("chart"),
                                                            sheets=a.get("sheets") or [])},
        "wordcraft": {"compose": lambda a, root: V.word_compose(P(a, "out", root), root=root, blocks=a.get("blocks") or [], author=a.get("author", "Neyvia"),
                                                                pdf=a.get("pdf", True)),
                      "revise": lambda a, root: V.word_revise(P(a, "input", root), P(a, "out", root), root=root, author=a.get("author", "Neyvia"),
                                                              replace=a.get("replace") or [], delete=a.get("delete") or [], append=a.get("append") or [],
                                                              markup_pdf=a.get("markupPdf", True))},
        "deckcraft": {"slides": lambda a, root: V.deck_slides(P(a, "out", root), root=root, slides=a.get("slides") or [], title=a.get("title", ""),
                                                              author=a.get("author", "Neyvia"), pdf=a.get("pdf", True))},
        "designcraft": {"layout": lambda a, root: V.design_layout(P(a, "out", root), root=root, preset=a.get("preset", "A4"), headline=a.get("headline", ""),
                                                                  body=a.get("body", ""), band=a.get("band", "#1f6f4a"), image=P(a, "image", root),
                                                                  headline_size=a.get("headlineSize", 40), body_size=a.get("bodySize", 14))},
        "pdfcraft": {"pack": lambda a, root: V.pdf_pack([P({"p": i}, "p", root) for i in a.get("inputs") or []], P(a, "out", root), root=root,
                                                        rotate=a.get("rotate"), watermark=a.get("watermark", ""), page_numbers=a.get("pageNumbers", True),
                                                        title=a.get("title", ""), author=a.get("author", "Neyvia"))},
        "filmcraft": {"cut": lambda a, root: V.film_cut(P(a, "out", root), root=root, clips=[{**c, "path": P(c, "path", root)} for c in a.get("clips") or []],
                                                        title=a.get("title", ""), title_at=a.get("titleAt", 0.0), title_seconds=a.get("titleSeconds", 2.0),
                                                        transition_frames=a.get("transitionFrames", 0), music=P(a, "music", root), width=a.get("width", 1280),
                                                        height=a.get("height", 720), fps=a.get("fps", 25))},
        "soundcraft": {"master": lambda a, root: V.sound_master(P(a, "out", root), root=root, voice=P(a, "voice", root), bed=P(a, "bed", root),
                                                                bed_db=a.get("bedDb", -12.0), start=a.get("start", 0.0), length=a.get("length"),
                                                                fade_in=a.get("fadeIn", 0.5), fade_out=a.get("fadeOut", 1.0), lufs=a.get("lufs", -16.0), ceiling=a.get("ceiling", -1.0),
                                                                script=P(a, "script", root) if str(a.get("script") or "").lower().endswith((".docx", ".txt", ".md")) else a.get("script"),
                                                                narrator=a.get("narrator"))},
        "effectcraft": {"title": lambda a, root: V.effect_title(P(a, "out", root), root=root, text=a.get("text", ""), seconds=a.get("seconds", 3.0),
                                                                width=a.get("width", 1280), height=a.get("height", 720), fps=a.get("fps", 25),
                                                                background=a.get("background", "#101418"), color=a.get("color", "#ffffff"), size=a.get("size", 96))},
        "lightcraft": {"develop": lambda a, root: V.light_develop(P(a, "input", root), P(a, "out", root), root=root, look=a.get("look", "warm"),
                                                                  controls=a.get("controls"), long_edge=a.get("longEdge"), crop=a.get("crop"),
                                                                  to_studio=a.get("toStudio", False))},
    }
    bound = {}
    for verb, call in table.get(app, {}).items():
        def action(args, *, root, call=call):
            return call(args, root)
        action.__name__ = "a_" + verb
        bound[verb] = action
    return bound


def _primary(function):
    """Every write also answers `path`, its first observed output, so a CL check can name it without list indexing."""
    def call(args, *, root):
        result = function(args, root=root)
        if isinstance(result, dict) and result.get("outputs") and "path" not in result:
            result["path"] = result["outputs"][0]["path"]
        return result
    call.__name__, call.__doc__ = function.__name__, function.__doc__
    return call


def suite_status(args=None, *, root=None):
    rows = [status(app, root) for app in APPS]
    return {"ok": True, "apps": rows, "linked": sum(r["linked"] for r in rows), "working": sum(bool(r.get("ok")) for r in rows)}


def suite_link(args, *, root=None):
    """Link every Craft app found under one folder (each portable zip extracted, or each install folder)."""
    folder = Path(args["path"])
    linked, missing, found = [], [], {}
    for app in APPS:
        candidate = _exe_in(folder, app) or next(iter(sorted(folder.glob(f"**/{app}-*-portable.zip"))), None)
        if candidate is None:
            missing.append(app)
            continue
        try:
            found[app] = (candidate, _copy(app, candidate))
        except CraftError as exc:
            missing.append(app + ": " + str(exc))
    approved, refused = ask(root, [path for app, (_, cli) in found.items() for path in _with_window(app, cli)]) if found else ([], None)
    if refused:  # one question for all of them
        return {**refused, "linked": [], "missing": missing}
    for app, (candidate, cli) in found.items():
        try:
            linked.append(_save_link(app, cli, candidate, root, approved))
        except CraftError as exc:
            missing.append(app + ": " + str(exc))
    return {"ok": bool(linked), "linked": linked, "missing": missing, "outputs": []}
