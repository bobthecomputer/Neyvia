"""Office conversion through Neyvia's existing, linked Craft apps.

No office installation or alternate engine is discovered on PATH. Every output
goes through craft_apps' independent file observation and existing contracts.
"""
from __future__ import annotations

from pathlib import Path
import uuid

from . import craft_apps

APPS = ("wordcraft", "gridcraft", "deckcraft", "pdfcraft")
INPUTS = {
    ".docx": "wordcraft", ".odt": "wordcraft", ".rtf": "wordcraft",
    ".txt": "wordcraft", ".md": "wordcraft", ".html": "wordcraft", ".htm": "wordcraft",
    ".xlsx": "gridcraft", ".csv": "gridcraft", ".tsv": "gridcraft", ".json": "gridcraft",
    ".pptx": "deckcraft", ".pdf": "pdfcraft",
}


def availability(root):
    return {app: craft_apps.locate(app, root)[0] is not None for app in APPS}


def health(root):
    from .component_install import sha256_file
    rows = []
    for app in APPS:
        path = craft_apps.locate(app, root)[0]
        before = path.stat() if path is not None else None
        row = craft_apps.status(app, root)
        if row.get("ok") and path is not None:
            row["executableSha256"] = sha256_file(path)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                row.update(ok=False, error="Craft app changed while its identity was checked; try again")
        rows.append(row)
    return rows


def execute(adapter, arguments):
    operation = str(arguments.get("operation") or "version").strip().lower()
    if operation == "version":
        apps = health(adapter.root)
        ready = [row["name"] for row in apps if row.get("ok")]
        return {"ok": bool(ready), "status": "completed" if ready else "unavailable",
                "summary": "Craft office apps linked: " + ", ".join(ready) if ready else "Link the Craft office apps first.",
                "engine": "Neyvia Craft office", "apps": apps,
                "conversionFormats": sorted({suffix[1:] for app in APPS for suffix in craft_apps.APPS[app][2]}),
                "renderFamilies": ["wordcraft", "deckcraft"], "profileIsolation": True}
    if operation not in {"convert", "render_pdf"}:
        raise ValueError(f"Unsupported Craft office operation: {operation}")
    source = adapter._resolve_existing_workspace_file(arguments.get("path") or arguments.get("sourcePath"))
    app = INPUTS.get(source.suffix.casefold())
    if app is None:
        raise ValueError("This source format is not supported by the Craft office converter. "
                         "Use WordCraft, GridCraft, DeckCraft or PDFCraft's supported formats.")
    limit = adapter._bounded_int(arguments.get("maxSourceBytes"), default=500 * 1024**2,
                                minimum=1024, maximum=1024**3, name="maxSourceBytes")
    if source.stat().st_size > limit:
        raise ValueError("Source exceeds the Craft office size limit")
    output_format = "pdf" if operation == "render_pdf" else str(arguments.get("outputFormat") or "").lower().lstrip(".")
    if "." + output_format not in craft_apps.APPS[app][2]:
        supported = ", ".join(craft_apps.APPS[app][2])
        raise ValueError(f"{craft_apps.APPS[app][0]} does not export .{output_format}; supported outputs: {supported}")
    if app == "pdfcraft" and output_format == "pdf":
        raise ValueError("This file is already a PDF. Use PDFCraft's editing commands to produce a revised PDF.")
    output = adapter._resolve_output_file(arguments.get("outputPath"),
        default_name=f"{source.stem}-{uuid.uuid4().hex[:8]}.{output_format}")
    if output.suffix.casefold() != "." + output_format:
        raise ValueError(f"outputPath must end with .{output_format}")
    if output.exists():
        raise FileExistsError(f"Craft office will not overwrite an existing artifact: {output}")
    timeout = adapter._bounded_int(arguments.get("timeoutSeconds"), default=180, minimum=5, maximum=900, name="timeoutSeconds")
    result = craft_apps.convert(app, source, output, root=adapter.root, timeout=timeout)
    observed = result["outputs"][0]
    if observed.get("error") or not observed.get("exists"):
        raise RuntimeError("Craft output failed independent readback: " + str(observed.get("error", "missing output")))
    verification = {"status": "passed", "mode": "craft-independent-readback", "app": app, "observed": observed}
    digest = observed["sha256"]
    return {"ok": True, "status": "completed", "summary": f"{craft_apps.APPS[app][0]} wrote and verified {output.name}.",
            "sourcePath": str(source), "outputPath": str(output), "outputFormat": output_format,
            "sourceFamily": app, "bytes": output.stat().st_size, "sha256": digest,
            "verification": verification, "engine": craft_apps.APPS[app][0], "profileIsolation": True,
            "artifacts": [{"path": str(source), "role": "source", "kind": "document"},
                          {"path": str(output), "role": "output", "kind": "document",
                           "relation": "rendered_from" if operation == "render_pdf" else "exported_from",
                           "verifiedBy": "craft-independent-readback"}]}
