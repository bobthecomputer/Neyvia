"""Read saved game-owned HashLink evidence without recovering process ownership."""
from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
import re

MAX_PAIRS = 2048
MAX_BYTES = 512 * 1024 * 1024


def _scoped(root, value):
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    if not path.is_relative_to(root):
        raise ValueError("Observer path must stay inside the workspace")
    current = root
    for part in path.relative_to(root).parts:
        if part in {"..", "."}:
            raise ValueError("Observer path cannot traverse parent directories")
        current = current / part
        stat = current.lstat()
        if current.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400:
            raise ValueError("Observer paths cannot use links or reparse points")
    if not path.resolve().is_relative_to(root):
        raise ValueError("Resolved observer path escapes the workspace")
    return path


def _stable(root, path, limit):
    path = _scoped(root, path)
    before = path.stat()
    if not path.is_file() or not 0 <= before.st_size <= limit:
        raise ValueError("Observer file is absent or exceeds its byte bound")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    after = path.stat()
    if len(data) > limit or (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ValueError("Observer file changed while reading")
    return data


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property")
        result[key] = value
    return result


def _parse(data):
    return json.loads(data, object_pairs_hook=_object,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Nonfinite JSON number")))


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _pin(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
        raise ValueError("SHA-256 identity pin is missing")
    return value.lower()


def _field(system, name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,127}", name):
        raise ValueError("Unsupported observer field name")
    while name.startswith(system + ".") or name.startswith(system + "_"):
        name = name[len(system) + 1:]
    if not name or "." in name:
        raise ValueError("Ambiguous normalized observer field")
    return name


def _series(result, name, value):
    if name not in result:
        result[name] = {"first": value, "last": value, "min": value, "max": value, "changes": 0, "samples": 1}
    else:
        item = result[name]
        item["changes"] += item["last"] != value
        item.update(last=value, min=min(item["min"], value), max=max(item["max"], value), samples=item["samples"] + 1)


def observe_folder(workspace, path):
    """Return fresh read-only byte observations; no PID lookup or disk writes."""
    from PIL import Image
    root = Path(workspace).resolve()
    directory = _scoped(root, path)
    if not directory.is_dir():
        raise ValueError("Observer path must identify a saved run directory")
    profile_bytes = _stable(root, directory / "profile.json", 2 * 1024 * 1024)
    controller_bytes = _stable(root, directory / "controller.json", 8 * 1024 * 1024)
    profile, controller = _parse(profile_bytes), _parse(controller_bytes)
    if not isinstance(profile, dict) or not isinstance(controller, dict):
        raise ValueError("Profile and controller must be JSON objects")
    token = profile.get("runToken")
    if not isinstance(token, str) or not re.fullmatch(r"[a-fA-F0-9]{32,64}", token):
        raise ValueError("Observer profile lacks its compile-bound token")
    if (_pin(controller.get("profileSha256")) != _hash(profile_bytes)
            or controller.get("runToken") != token
            or Path(profile.get("observerDir", "")).resolve() != directory.resolve()
            or Path(controller.get("observerDir", "")).resolve() != directory.resolve()):
        raise ValueError("Profile/controller identity does not bind this folder")
    if (controller.get("schema") != "neyvia.hashlink.run.v1"
            or not isinstance(controller.get("runId"), str)
            or not re.fullmatch(r"[a-fA-F0-9]{32}", controller["runId"])
            or controller.get("launched") is not True
            or controller.get("isolation") != "agent-desktop"
            or controller.get("evidenceSource") != "game-emitted-files"
            or not isinstance(controller.get("guard"), dict)
            or controller["guard"].get("ok") is not True):
        raise ValueError("Saved run lacks a launched, guarded private-desktop receipt")
    for name in ("guard", "guardClose"):
        if name in controller and (not isinstance(controller[name], dict)
                                   or controller[name].get("ok") is not True
                                   or controller[name].get("violations")):
            raise ValueError("Saved run reports an unsuccessful desktop guard")
    executable_pin = _pin(profile.get("executableSha256"))
    if _pin(controller.get("executableSha256")) != executable_pin:
        raise ValueError("Controller executable identity differs from profile")
    switch = profile.get("switch")
    if switch:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", str(switch.get("build", ""))):
            raise ValueError("Unknown saved build-switch identity")
        candidate = root / "builds" / switch["build"] / Path(profile["executable"]).name
    else:
        candidate = Path(profile.get("executable", ""))
    candidate_checked = False
    if candidate.is_relative_to(root):
        candidate = _scoped(root, candidate)
        if _hash(_stable(root, candidate, 256 * 1024 * 1024)) != executable_pin:
            raise ValueError("Workspace candidate no longer matches the launched executable")
        candidate_checked = True

    samples = _scoped(root, directory / "samples")
    inventory = []
    for item in samples.iterdir():
        if len(inventory) >= MAX_PAIRS * 2 + 128:
            raise ValueError("Observer directory inventory exceeds its bound")
        _scoped(root, item)
        inventory.append(item)
    states = sorted((p for p in inventory if p.suffix == ".json" and re.fullmatch(r"[1-9][0-9]{0,9}", p.stem)), key=lambda p: int(p.stem))
    if len(states) > MAX_PAIRS:
        raise ValueError("Observer sample count exceeds its bound")
    pairs, pending, failures, acknowledgements = [], [], [], []
    summary = {"pairCount": 0, "nonblackFrames": 0, "contentHashChanges": 0,
               "heroSamples": 0, "enemySamples": 0, "ackCount": 0,
               "heroStateChanges": 0, "enemyStateChanges": 0, "coherentPairs": 0,
               "hero": {}, "systems": {}}
    previous_content = previous_hero = previous_enemies = None
    names, bytes_read = {}, len(profile_bytes) + len(controller_bytes)
    for state_path in states:
        png_path = state_path.with_suffix(".png")
        if not png_path.is_file():
            pending.append(str(state_path)); continue
        try:
            state_bytes = _stable(root, state_path, 8 * 1024 * 1024)
            pixels = _stable(root, png_path, 64 * 1024 * 1024)
            bytes_read += len(state_bytes) + len(pixels)
            if bytes_read > MAX_BYTES:
                raise ValueError("Observer byte budget exceeded")
            value = _parse(state_bytes)
            sequence = int(state_path.stem)
            if (value.get("schema") != "neyvia.hashlink.observer.v1"
                    or value.get("runToken") != token or type(value.get("sequence")) is not int
                    or value["sequence"] != sequence or not isinstance(value.get("state"), dict)):
                raise ValueError("Sample schema/token/sequence/state identity mismatch")
            if "renderSequence" in value and (type(value["renderSequence"]) is not int or value["renderSequence"] != sequence):
                raise ValueError("Render sequence differs from its state/sample sequence")
            with Image.open(io.BytesIO(pixels)) as picture:
                if picture.format != "PNG" or not 1 <= picture.width <= 8192 or not 1 <= picture.height <= 8192 or picture.width * picture.height > 16777216:
                    raise ValueError("PNG dimensions or format exceed the observer contract")
                picture.load()
                rgb = picture.convert("RGB")
                nonblack = any(high > 0 for low, high in rgb.getextrema())
                content = _hash(rgb.tobytes())
                dimensions = [picture.width, picture.height]
            state = value["state"]
            systems = state.get("systems", {})
            if not isinstance(systems, dict) or len(systems) > 32:
                raise ValueError("System state must be a bounded object")
            normalized = {}
            for system, fields in systems.items():
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,31}", system) or not isinstance(fields, dict) or len(fields) > 512:
                    raise ValueError("Unsupported observer system object")
                normalized[system] = {}
                for raw, field_value in fields.items():
                    name = _field(system, raw)
                    identity = (system, name)
                    if identity in names and names[identity] != raw:
                        raise ValueError("Normalized observer field collision")
                    names[identity] = raw
                    if type(field_value) not in (int, float, bool) or not math.isfinite(field_value):
                        raise ValueError("System observer fields must be finite primitives")
                    normalized[system][name] = field_value
            for system, fields in normalized.items():
                result = summary["systems"].setdefault(system, {})
                for name, number in fields.items():
                    _series(result, name, number)
            hero = state.get("hero")
            if isinstance(hero, dict) and hero:
                summary["heroSamples"] += 1
                summary["heroStateChanges"] += previous_hero is not None and previous_hero != hero
                for name, number in hero.items():
                    if isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name) and type(number) in (int, float, bool) and math.isfinite(number):
                        _series(summary["hero"], name, number)
                previous_hero = hero
            enemies = state.get("enemies")
            if isinstance(enemies, list):
                summary["enemySamples"] += 1
                summary["enemyStateChanges"] += previous_enemies is not None and previous_enemies != enemies
                previous_enemies = enemies
            summary["nonblackFrames"] += nonblack
            summary["contentHashChanges"] += previous_content is not None and previous_content != content
            summary["coherentPairs"] += value.get("coherent") is True
            previous_content = content
            pairs.append({"sequence": sequence, "png": str(png_path), "statePath": str(state_path),
                          "sha256": {"png": _hash(pixels), "state": _hash(state_bytes)},
                          "contentSha256": content, "dimensions": dimensions, "nonblack": nonblack,
                          "state": value, "source": "game-emitted-pair", "gameCommit": False})
        except (OSError, ValueError, TypeError, KeyError) as error:
            failures.append({"sample": str(state_path), "error": str(error)})
            if bytes_read > MAX_BYTES:
                break
    for png in inventory:
        if png.suffix == ".png" and not png.with_suffix(".json").is_file():
            pending.append(str(png))
    declared_inputs = profile.get("inputs", [])
    if not isinstance(declared_inputs, list) or len(declared_inputs) > 256 or any(
            not isinstance(x, dict) or type(x.get("sequence")) is not int or x["sequence"] < 1
            for x in declared_inputs):
        raise ValueError("Saved input declarations must be bounded positive sequences")
    declared = {x["sequence"] for x in declared_inputs}
    if len(declared) != len(declared_inputs):
        raise ValueError("Saved input declarations contain duplicate sequences")
    ack_dir = _scoped(root, directory / "acks")
    ack_paths = []
    for ack in ack_dir.iterdir():
        if len(ack_paths) >= 256:
            raise ValueError("Acknowledgement inventory exceeds its bound")
        ack_paths.append(ack)
    for ack in sorted(ack_paths):
        if ack.suffix != ".json":
            continue
        try:
            raw = _stable(root, ack, 1024 * 1024); value = _parse(raw)
            sequence = value.get("sequence")
            if (value.get("schema") != "neyvia.hashlink.input-ack.v1" or value.get("runToken") != token
                    or type(sequence) is not int or sequence not in declared or ack.stem != str(sequence)
                    or value.get("status") != "consumed" or value.get("basis") != "actual game keyboard-cache read"):
                raise ValueError("Ack is not a declared real keyboard-cache consumption")
            request = _stable(root, directory / "input" / (str(sequence) + ".request"), 128)
            if request.decode("ascii") != token:
                raise ValueError("Ack lacks its exact token-bound input request")
            acknowledgements.append({**value, "sha256": _hash(raw), "path": str(ack)})
        except (OSError, ValueError, TypeError, KeyError) as error:
            failures.append({"ack": str(ack), "error": str(error)})
    summary.update(pairCount=len(pairs), ackCount=len(acknowledgements),
                   allPairsCoherent=bool(pairs) and summary["coherentPairs"] == len(pairs))
    return {"schema": "neyvia.hashlink.observation.v1", "runId": controller["runId"],
            "path": str(directory), "status": controller.get("status"), "pairs": pairs,
            "pending": pending, "failures": failures, "acks": acknowledgements, "summary": summary,
            "ok": bool(pairs) and not failures, "gameplayProven": False, "processOwned": False,
            "identity": {"profileSha256": _hash(profile_bytes), "controllerSha256": _hash(controller_bytes),
                         "executableSha256": executable_pin, "workspaceCandidateVerified": candidate_checked},
            "limitations": ["Saved evidence only; no live handle or PID recovered", "Input acknowledgements prove cache reads, not gameplay effects", "Coherence is game-declared; pixel and gameplay inspection remain required"]}
