"""Image Studio state and real pixel edits; generation reuses the existing provider."""
from __future__ import annotations

import hashlib
import os
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .ui_command_bus import now

S = {"type": "string"}
# A photo opened by an earlier version is still the stored, sideways file: its size and areas do not match what is shown.
SIDEWAYS = "This photo is stored on its side. Open it again: Neyvia then works on an upright copy and leaves the photo itself as it is."
REGION = {"type": "object", "properties": {key: {"type": "integer", "minimum": 0 if key in {"x", "y"} else 1} for key in ("x", "y", "width", "height")}, "required": ["x", "y", "width", "height"]}
DEFINITIONS = [
    ("image.state", "Read observed Image Studio state, requested asset and generation receipts.", {}, []),
    ("image.open", "Inspect and request opening an actual workspace image; does not modify it.", {"source": S}, ["source"]),
    ("image.crop", "Crop the requested image into a new PNG artifact, preserving the source.", {"region": REGION}, ["region"]),
    ("image.resize", "Resize the requested image into a new PNG with explicit dimensions.", {"width": {"type": "integer", "minimum": 1}, "height": {"type": "integer", "minimum": 1}}, ["width", "height"]),
    ("image.composite", "Paste an edited region into a new PNG and verify all outside pixels remain unchanged.", {"edit": S, "region": REGION}, ["edit", "region"]),
    ("image.export", "Export the requested image to a new workspace file; owner approves the destination. Never overwrite.", {"path": S}, ["path"]),
    ("image.generate", "Generate through the existing Codex-subscription image provider; exact requestId retries never resend uncertain work. Requires owner approval.",
     {"requestId": S, "request": {"type": "object"}}, ["requestId", "request"]),
]
from .neyvia_image_adjust import DEFINITIONS as ADJUST_DEFINITIONS
DEFINITIONS.extend(ADJUST_DEFINITIONS)
from .neyvia_image_studio import DEFINITIONS as STUDIO_DEFINITIONS, TOOLS as STUDIO_TOOLS
DEFINITIONS.extend(STUDIO_DEFINITIONS)


def generation_worker(service, identity, fingerprint, payload):
    try:
        result = service.backend._write_image_playground_artifact(payload)
        success = result.get("providerStatus") == "available" and bool(result.get("outputArtifactPath"))
        receipt = {"fingerprint": fingerprint, "status": "completed" if success else "blocked", "result": result, "finishedAt": now()}
        service.bus.update("image:generation", {identity: receipt})
        from .neyvia_notify import raise_attention, route
        raise_attention(service.bus.root, "job", "job:image-generation:" + identity, "done" if success else "failed",
                        "Image generation", "the image is ready" if success else str(result.get("error") or result.get("providerStatus") or "no image was produced"),
                        route("job", app="image-studio", jobId=identity))
        if success:
            with service.image_lock:
                publish(service, result["outputArtifactPath"], extra={"operation": "generate"})
        else:
            service.bus.emit("notify", {"message": "Image generation blocked", "level": "warning", "requestId": identity})
    except Exception as exc:
        service.bus.update("image:generation", {identity: {"fingerprint": fingerprint, "status": "uncertain", "error": str(exc)[:500], "finishedAt": now()}})
        from .neyvia_notify import raise_attention, route
        raise_attention(service.bus.root, "job", "job:image-generation:" + identity, "failed", "Image generation", str(exc),
                        route("job", app="image-studio", jobId=identity))
        service.bus.emit("notify", {"message": "Image generation uncertain; inspect its saved receipt before a new intent", "level": "warning", "requestId": identity})
    finally:
        with service.image_lock:
            service.image_generation = None


def inside(service, source):
    given = Path(source).expanduser()
    # As in neyvia_files_tools.guard: a relative path means the tool's own root, never this process's working folder.
    path = service.safe_path(given if given.is_absolute() else Path(service.bus.root) / given)
    roots = [service.bus.root, Path(__file__).resolve().parents[2], *[Path(row["path"]) for row in service.bus.get("projects", {}).values()]]
    if not any(root.resolve() == path or root.resolve() in path.parents for root in roots):  # the root itself counts (asset sets export there)
        raise ValueError("Image must be inside this workspace or an approved project")
    if path.exists() and path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Image exceeds 32 MB")
    return path


def save_copy(service, asset, source, place):
    """'Save a copy' in the person's own window: a new file where they say. It never replaces one."""
    text = str(place or "").strip()
    given = Path(text).expanduser()
    if not text or not given.is_absolute():
        raise ValueError("Give the whole place for the copy, for example " + str(Path.home() / "Pictures" / "picture.png"))
    output = service.safe_path(given)
    if output.is_dir():
        output = output / f"image-{asset['sha256'][:8]}{source.suffix.lower() or '.png'}"
    raw, made = source.read_bytes(), False
    digest = hashlib.sha256(raw).hexdigest()
    if digest != asset["sha256"]:
        raise ValueError("The picture changed. Open it again before saving a copy.")
    try:
        if output.exists():
            raise ValueError(f"{output} is already there, and a copy never replaces a file. Choose another name")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream:
            made = True
            stream.write(raw)
    except OSError as error:
        if made:
            output.unlink(missing_ok=True)
        raise ValueError(f"The copy could not be saved in {output.parent}: {error.strerror or error}. Choose another folder") from None
    return output, digest


def inspect(service, source):
    from PIL import Image
    path = inside(service, source)
    with Image.open(path) as image:
        if image.width * image.height > 50_000_000:
            raise ValueError("Image exceeds 50 megapixels")
    from .visual_specifications import inspect_image
    return inspect_image(path)


def import_picture(service, data):
    """Keep the original from a browser file picker. Derive both name and format here."""
    import base64
    import io
    from PIL import Image

    limit = 32 * 1024 * 1024
    if not isinstance(data, str) or not data:
        raise ValueError("Choose a picture first.")
    if len(data) > 4 * ((limit + 2) // 3):
        raise ValueError("Choose a picture of 32 MB or less.")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise ValueError("The picture could not be read. Choose it again.") from None
    if len(raw) > limit:
        raise ValueError("Choose a picture of 32 MB or less.")
    suffixes = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "GIF": ".gif"}
    try:
        with Image.open(io.BytesIO(raw), formats=list(suffixes)) as image:
            if image.width * image.height > 50_000_000:
                raise ValueError("Choose a picture of 50 megapixels or less.")
            suffix = suffixes[image.format]
            image.load()
    except (OSError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise ValueError("That picture could not be opened. Choose a PNG, JPEG, WebP or GIF.") from None
    root = service.bus.root.resolve()
    folder = service.safe_path(root / ".agent_control" / "image-studio" / "imports")
    target = folder / (hashlib.sha256(raw).hexdigest() + suffix)
    if not folder.is_relative_to(root) or target.is_symlink():
        raise ValueError("Check the picture imports folder before trying again.")
    folder.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.stat().st_size != len(raw) or target.read_bytes() != raw:
            raise ValueError("The saved picture changed. Check the imports folder before trying again.")
    else:
        with target.open("xb") as stream:
            try:
                stream.write(raw)
                stream.flush()
            except OSError:
                target.unlink(missing_ok=True)
                raise
    return _upright_copy(target, folder)


def import_attachment(service, source):
    """The file the studio works on for a picture from outside it; every picture somebody names comes in here.

    A chat attachment is staged in a temporary folder that is erased after the turn: copy it into the studio
    so the revision it opens still exists tomorrow. A photo that is stored on its side is opened as an upright copy, so
    that areas, edits and what a model sees agree with what the person sees. Any other file is opened in place."""
    path = inside(service, source)
    imports = service.bus.root / ".agent_control" / "image-studio" / "imports"
    if not any(part.startswith(".neyvia-chat-attachments-") for part in path.parts):
        return _upright_copy(path, imports)
    imports.mkdir(parents=True, exist_ok=True)
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:12]
    target = imports / f"{digest}-{path.name[3:] if path.name[:2].isdigit() and path.name[2:3] == '-' else path.name}"
    if not target.exists() or target.stat().st_size != len(data):  # none yet, or one a full disk cut off
        from .file_links import save_whole
        save_whole(target, data)
    return _upright_copy(target, imports)


def sideways(path) -> bool:
    from PIL import Image
    from .image_budget import turned
    try:
        with Image.open(path) as image:
            return turned(image) is not None
    except Exception:  # noqa: BLE001 - not a picture, or too large a one: inspect() says so
        return False


def _upright_copy(path, folder):
    """``path``, or an upright copy of the photo when its mark says it is stored turned. The person's file stays as it is."""
    if not path.is_file() or not sideways(path):
        return path
    from PIL import Image
    from .image_budget import upright
    with Image.open(path) as image:
        if image.width * image.height > 50_000_000:
            raise ValueError("Image exceeds 50 megapixels")
        photo = image.format in {"JPEG", "MPO"}  # as PNG a phone photo grows past the 32 MB limit
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        target = folder / f"{digest}-{path.stem}-upright{'.jpg' if photo else '.png'}"
        if target.is_file():
            return target
        folder.mkdir(parents=True, exist_ok=True)
        draft = folder / f".{uuid.uuid4().hex}.tmp"
        try:
            straight = upright(image)
            if photo:
                for quality in (95, 88, 80):
                    straight.save(draft, "JPEG", quality=quality, icc_profile=image.info.get("icc_profile"))
                    if draft.stat().st_size < 30 * 1024 * 1024:
                        break
            else:
                for_png(straight).save(draft, "PNG")
            os.replace(draft, target)
        except PermissionError:  # Windows, while another request reads the same copy
            if not target.is_file():
                raise
        finally:
            draft.unlink(missing_ok=True)
    return target


def for_png(image):
    """The picture in colours PNG can hold; a print (CMYK) picture cannot be saved as PNG as it is."""
    if image.mode in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
        return image
    image = image.convert("RGBA")
    image.info.pop("icc_profile", None)  # it describes the colours before the conversion
    return image


def publish(service, path, action="image.open", extra=None, record_history=True):
    asset = {**inspect(service, path), **(extra or {}), "requestedAt": now()}
    identity = uuid.uuid4().hex
    service.bus.update("image:assets", {identity: asset})
    asset.update(id=identity, url="/api/ui/image-file?id=" + identity)
    service.bus.put("image:requested", asset)
    if record_history:
        history = service.bus.get("image:history", {"revisions": [], "index": -1})
        revisions = history["revisions"][:history["index"] + 1]
        branches = history.get("branches", [])
        if history["revisions"][history["index"] + 1:]:
            branches = [*branches, history["revisions"][history["index"] + 1:]]
        revisions.append({**asset, "operation": (extra or {}).get("operation", "open"), "createdAt": now()})
        service.bus.put("image:history", {"revisions": revisions, "index": len(revisions) - 1, "branches": branches})
    publication = {}
    if extra:
        from .neyvia_outputs import publish as publish_output
        publication = {"publication": publish_output(service, {"path": str(path), "kind": "image", "metadata": {"producer": "image-studio", **extra}})}
    return {"ok": True, "asset": asset, "event": service.bus.emit(action, asset), "uiVerified": False, **publication}


def call(service, name, args, *, person=False):
    """``person``: they pressed it in their own window, so where a copy goes is their decision."""
    if name in STUDIO_TOOLS:  # edits, inpainting, variations, upscaling, hill climbing, asset sets, 3D: jobs with receipts
        from .neyvia_image_studio import call as studio_call
        return studio_call(service, name, args)
    if name == "image.compare":
        from .neyvia_image_adjust import compare
        reference, candidate = (inspect(service, import_attachment(service, args[key])) for key in ("reference", "candidate"))
        return {"ok": True, "referenceSha256": reference["sha256"], "candidateSha256": candidate["sha256"],
                **compare(reference["path"], candidate["path"])}
    if name in {"image.history", "image.undo", "image.redo"}:
        if name == "image.history":
            return {"ok": True, **service.bus.get("image:history", {"revisions": [], "index": -1})}
        # Read, publish and write the index under the image lock as one transaction: a job publishing a revision in
        # between would otherwise be dropped from history by the stale copy written here.
        with service.image_lock:
            history = service.bus.get("image:history", {"revisions": [], "index": -1})
            index = history["index"] + (-1 if name == "image.undo" else 1)
            if not 0 <= index < len(history["revisions"]):
                raise ValueError("No image revision available in that direction")
            revision = history["revisions"][index]
            if inspect(service, revision["path"])["sha256"] != revision["sha256"]:
                raise ValueError("Saved image revision changed on disk; history navigation refused")
            result = publish(service, revision["path"], extra={"operation": name, "revisionId": revision["id"]}, record_history=False)
            service.bus.put("image:history", {**history, "index": index})
        return {**result, "index": index}
    if name == "image.state":
        receipts = service.bus.get("image:generation", {})
        for row in receipts.values():
            if row.get("status") == "running" and service.image_generation is None:
                row["status"] = "uncertain"
                row["reason"] = "Service no longer owns this generation; inspect the saved provider artifact"
        state = dict(service.bus.get("app:image-studio") or {})
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(state.get('observedAt', '').replace('Z', '+00:00'))).total_seconds()
            state['fresh'] = 0 <= age <= 5
        except (ValueError, TypeError):
            state['fresh'] = False
        return {"ok": True, "state": state, "requested": service.bus.get("image:requested"),
                "generation": receipts}
    if name == "image.open":
        return publish(service, import_attachment(service, args["source"]))
    if name == "image.generate":
        identity, payload = args.get("requestId"), args.get("request")
        if not isinstance(identity, str) or not identity.strip() or not isinstance(payload, dict):
            raise ValueError("Use a stable requestId and provider request object")
        brief = payload.get("prompt")
        if not str((brief.get("text") if isinstance(brief, dict) else brief) or payload.get("instruction") or "").strip():
            raise ValueError('Say what to draw: request.prompt is the text (or {"text": ...})')
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        receipts = service.bus.get("image:generation", {})
        old = receipts.get(identity)
        if old:
            if old["fingerprint"] != fingerprint:
                raise ValueError("requestId already represents a different image request")
            if old["status"] == "running" and service.image_generation is None:
                old = {**old, "status": "uncertain"}
            return {"ok": old["status"] in {"running", "completed"}, "replayed": True, **old}
        if service.image_generation is not None:
            return {"ok": False, "status": "busy", "error": "An image generation is already running; observe image.state"}
        from .chat_sharing import for_this_chat, last_look
        if held := last_look(service.bus.root, "openai"):
            return {"ok": False, "status": "blocked", "error": held}
        from .neyvia_image_approval import preflight
        refusal = preflight(service, name, args)
        if refusal:
            return refusal
        if service.backend is None:
            raise ValueError("Generation needs the running Neyvia backend")
        ready = service.backend._image_playground_readiness()
        if payload.get("allowPaidApiFallback") or payload.get("allow_paid_api_fallback"):
            raise ValueError("This action is scoped to the configured subscription route; paid fallback is disabled")
        if not ready.get("codexSubscriptionReady"):
            return {"ok": False, "status": "blocked", "readiness": ready}
        receipts[identity] = {"fingerprint": fingerprint, "status": "running", "startedAt": now()}
        service.bus.put("image:generation", receipts)
        provider_request = {**payload, "requestId": "studio_" + hashlib.sha256(identity.encode()).hexdigest()[:24]}
        worker = threading.Thread(target=for_this_chat(service.bus.root, generation_worker), args=(service, identity, fingerprint, provider_request), name="neyvia-image-generation", daemon=True)
        service.image_generation = identity
        try:
            worker.start()
        except RuntimeError:
            service.image_generation = None
            service.bus.update("image:generation", {identity: {"fingerprint": fingerprint, "status": "not_started"}})
            raise
        return {"ok": True, **receipts[identity], "requestId": identity,
                "event": service.bus.emit("notify", {"message": "Image generation started", "level": "info", "requestId": identity})}
    asset = service.bus.get("image:requested")
    if not asset:
        raise ValueError("Open an image first")
    if name == "image.export" and "assetId" in args and args["assetId"] != asset.get("id"):
        raise ValueError("The picture changed. Check the open picture and choose Save a copy again.")
    source = inside(service, asset["path"])
    if inspect(service, source)["sha256"] != asset["sha256"]:
        raise ValueError("Source changed; open it again before editing")
    if name != "image.export" and sideways(source):
        raise ValueError(SIDEWAYS)
    from PIL import Image
    if name == "image.adjust":
        from .neyvia_image_adjust import adjust
        output = service.safe_path(service.bus.root / ".agent_control/image-studio" / (uuid.uuid4().hex + ".png"))
        adjust(source, output, args)
    elif name in {"image.crop", "image.composite"}:
        region = args["region"]
        if not isinstance(region, dict) or any(type(region.get(key)) is not int or region[key] < (0 if key in {"x", "y"} else 1) for key in ("x", "y", "width", "height")):
            raise ValueError("Use a rectangle with integer coordinates and positive dimensions")
        box = (region["x"], region["y"], region["x"] + region["width"], region["y"] + region["height"])
        if box[2] > asset["dimensions"]["width"] or box[3] > asset["dimensions"]["height"]:
            raise ValueError("Crop exceeds image dimensions")
        output = service.safe_path(service.bus.root / ".agent_control/image-studio" / (uuid.uuid4().hex + ".png"))
        output.parent.mkdir(parents=True, exist_ok=True)
        if name == "image.composite":
            edit = inspect(service, import_attachment(service, args["edit"]))
            from .visual_specifications import composite_region
            result = composite_region(source, edit["path"], output, region)
            return publish(service, output, extra={"parentSha256": asset["sha256"], **result})
        with Image.open(source) as image:
            for_png(image.crop(box)).save(output, "PNG")
    elif name == "image.resize":
        width, height = args["width"], args["height"]
        if type(width) is not int or type(height) is not int or min(width, height) < 1 or width * height > 50_000_000:
            raise ValueError("Use positive dimensions under 50 megapixels")
        output = service.safe_path(service.bus.root / ".agent_control/image-studio" / (uuid.uuid4().hex + ".png"))
        output.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as image:
            for_png(image.resize((width, height), Image.Resampling.LANCZOS)).save(output, "PNG")
    elif name == "image.export" and person:
        output, digest = save_copy(service, asset, source, args.get("path"))
        event = service.bus.emit("notify", {"message": "Saved " + str(output), "level": "success"})
        try:
            from .neyvia_outputs import publish as publish_output
            listed = {"publication": publish_output(service, {"path": str(output), "kind": "image", "metadata": {"producer": "image-studio", "operation": "export"}})}
        except ValueError:  # Outputs lists only what Files can open; the copy is where the person wanted it all the same
            listed = {}
        return {"ok": True, "path": str(output), "sha256": digest, "event": event, **listed}
    elif name == "image.export":
        output = inside(service, args["path"])
        if output.exists():
            raise ValueError("Export never overwrites an existing file")
        from .neyvia_image_approval import preflight
        refusal = preflight(service, name, args)
        if refusal:
            return refusal
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream:
            stream.write(source.read_bytes())
        from .neyvia_outputs import publish as publish_output
        publication = publish_output(service, {"path": str(output), "kind": "image", "metadata": {"producer": "image-studio", "operation": "export"}})
        return {"ok": True, "path": str(output), "sha256": inspect(service, output)["sha256"], "event": service.bus.emit("notify", {"message": "Image exported", "level": "success"}), "publication": publication}
    else:
        raise ValueError("Unknown image action")
    return publish(service, output, extra={"parentSha256": asset["sha256"], "operation": name})


def report_state(service, state, client):
    if not isinstance(state, dict):
        raise ValueError("Image state must be an object")
    result = {key: state.get(key) for key in ("status", "assetId", "zoom", "selection", "regions", "error")}
    result.update(observedAt=now(), clientId=client)
    service.bus.put("app:image-studio", result)
    return result


def serve_file(service, handler, parsed):
    from urllib.parse import parse_qs
    from .web_backend import _apply_security_headers
    identity = (parse_qs(parsed.query).get("id") or [""])[0]
    asset = service.bus.get("image:assets", {}).get(identity)
    if not asset:
        raise ValueError("Unknown image asset")
    path = inside(service, asset["path"])
    current = inspect(service, path)
    if current["sha256"] != asset["sha256"]:
        raise ValueError("Image changed since opening")
    mime = {"PNG": "image/png", "JPEG": "image/jpeg", "MPO": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}.get(current["format"])
    if not mime:
        raise ValueError("Unsupported browser image format")
    raw = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "private, no-store")
    _apply_security_headers(handler)
    handler.end_headers()
    handler.wfile.write(raw)
