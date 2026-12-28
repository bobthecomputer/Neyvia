"""CL effect family for the ArtCraft Craft mods (neyvia.mod.<craft>.*): reads are reads; every write is observed
through the file it names, re-read by Neyvia's own readers (ffprobe, PSD/OOXML/PDF/SVG/DXF), never the app's reply."""
from contextvars import ContextVar
from pathlib import Path

# The chat a hosted agent works in when its gateway scope is not the chat (a Claude Code chat calls through the
# owner's HTTP channel): claude_code_host sets it around the call, and to_chat files the outputs under it.
CHAT = ContextVar("craft_chat", default="")

CRAFT = ("filmcraft", "photocraft", "wordcraft", "pdfcraft", "vectorcraft", "lightcraft", "designcraft", "effectcraft",
         "gridcraft", "cadcraft", "deckcraft", "soundcraft", "figcraft")
_READ_VERBS = {"status", "commands", "info", "inspect", "judge"}
_WRITE_VERBS = {"link", "run", "convert", "verify", "assemble", "export", "frames", "layered_edit", "texture", "icon", "sprite",
                "draw", "components", "part", "table", "compose", "revise", "slides", "layout", "pack", "cut", "master", "title", "develop", "window"}
READS = {f"neyvia.mod.{app}.{verb}" for app in CRAFT for verb in _READ_VERBS} | {"neyvia.mod.craft.status", "neyvia.mod.craft.artcraft_status"}
SUPPORTED = {f"neyvia.mod.{app}.{verb}" for app in CRAFT for verb in _WRITE_VERBS} | {"neyvia.mod.craft.link", "neyvia.mod.craft.artcraft_link", "neyvia.mod.craft.artcraft_window"}
# Arguments that name a file the action writes; the observer requires it to be new or rewritten.
_TARGETS = ("out", "project", "saveAs")


def readonly(name, args):
    return True if name in READS else None


def _targets(name, args, root=None):
    if name.endswith((".frames", ".texture", ".icon", ".sprite", ".window", ".artcraft_window")):  # out is a folder of new files; each reported file is observed instead
        return []
    names = [args[key] for key in _TARGETS if isinstance(args.get(key), str) and not (key == "project" and not name.endswith(".assemble"))]
    names += [o for o in args.get("outputs") or [] if isinstance(o, str)]
    from ..neyvia_gamedev import _full
    return [str(Path(_full(root, value) if root is not None else value).expanduser().resolve()) for value in names]  # the place the tool was given


def snapshot_for(protocol, name, args):
    root = getattr(getattr(protocol, "gateway", None), "root", None)
    before = {}
    for target in _targets(name, args, root):
        path = Path(target)
        before[target] = path.stat().st_mtime_ns if path.is_file() else None
    return {"before": before}


def checks_for(protocol, name, args):
    def verify(arguments, value, previous):
        from ..craft_apps import observe
        if not isinstance(value, dict):
            return False
        if name.endswith(".artcraft_link"):
            from ..craft_gui import artcraft_exe
            linked = artcraft_exe(getattr(getattr(protocol, "gateway", None), "root", None))[0]
            return value.get("ok") is True and linked is not None and str(linked.resolve()) == value.get("exe")
        if name.endswith(".link"):
            from ..craft_apps import status
            app = name.split(".")[2]
            if app == "craft":
                return bool(value.get("linked")) and all(status(row["app"]).get("version") == row["version"] for row in value["linked"])
            return value.get("ok") is True and status(app).get("version") == value.get("version")
        if name.endswith(".verify"):
            if value.get("skipped"):
                return False
            outputs = [row for row in (value.get("evidence") or {}).values() if isinstance(row, dict) and row.get("path")]
            return value.get("passed") is True and all(observe(row["path"]).get("sha256") == row.get("sha256") for row in outputs if row.get("sha256"))
        reported = value.get("outputs")
        if value.get("ok") is not True or not isinstance(reported, list) or not reported:
            return False
        for row in reported:
            seen = observe(row.get("path", ""))
            if not seen["exists"] or seen["sha256"] != row.get("sha256") or seen["bytes"] != row.get("bytes") or "error" in seen:
                return False
        written = {str(Path(row["path"]).resolve()) for row in reported}
        for target, mtime in (previous or {}).get("before", {}).items():
            if target not in written:
                return False  # an output the action was asked to write is missing from what it reports
            if mtime is not None and Path(target).stat().st_mtime_ns == mtime:
                return False  # the file is still the one from before the action
        to_chat(protocol, name, value)
        return True
    return [{'name': 'craft-output-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': name + ':' + ','.join(_targets(name, args)) if args else name,
             'subject': dict(args or {}), 'observerTool': name.rsplit('.', 1)[0] + '.info',
             'expectation': 'Every file the Craft action reports exists now with the reported size and hash, reads as its format, and was written by this action',
             'check': verify}]


_IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_PREVIEWS = ("preview", "png", "sheet", "plot")


def to_chat(protocol, name, value):
    """A verified Craft output lands on the chat's Outputs card (Open, and a thumbnail from its image preview): the
    gateway's work scope is the chat the agent works in. Outside a chat (a Routine, a proof) nothing is published;
    a failure here never undoes the verified effect."""
    gateway = getattr(protocol, "gateway", None)
    session, root = CHAT.get() or getattr(gateway, "work_scope", "") or "", getattr(gateway, "root", None)
    if not session or root is None or name.endswith((".link", ".verify", ".frames")):
        return
    try:
        from ..neyvia_outputs import publish
        from ..neyvia_workspace_tools import workspace_for
        from ..craft_apps import _known
        app, verb = name.split(".")[2], name.split(".")[-1]
        label = _known(app)[0]
        main = value.get("path") or value["outputs"][0]["path"]
        preview = next((value[key] for key in _PREVIEWS if isinstance(value.get(key), str) and value[key].lower().endswith(_IMAGES)), None)
        preview = preview or next((row["path"] for row in value["outputs"] if str(row.get("path", "")).lower().endswith(_IMAGES)), None)
        service = workspace_for(Path(root))
        meta = {"app": app, "verb": verb, "craft": True}
        published = publish(service, {"path": main, "title": f"{label}: {Path(main).name}", "sessionId": session, "metadata": meta})
        pdf = None if main.lower().endswith(".pdf") else next((row["path"] for row in value["outputs"] if str(row.get("path", "")).lower().endswith(".pdf")), None)
        if pdf:  # a .docx/.pptx opens outside; its PDF opens in the pane
            publish(service, {"path": pdf, "title": f"{label}: {Path(pdf).name}", "sessionId": session, "metadata": meta})
        if preview and Path(preview).resolve() != Path(main).resolve():
            publish(service, {"path": preview, "kind": "image", "title": f"{label} preview: {Path(main).name}", "sessionId": session,
                              "metadata": {**meta, "previewOf": (published.get("artifact") or {}).get("id")}})
    except Exception:  # noqa: BLE001 - the Outputs card is a view; the effect already holds
        return
