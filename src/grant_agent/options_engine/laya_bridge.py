"""Measured text encoders, and the way forward a person picked before for the same goal.

A pick is kept as a typed transition in the workspace's TransitionStore and read from there when options are ranked.
It says what the person prefers; it never says that the design is good and permits nothing. LAYA's service is not asked:
it could only repeat the same picks, and after a change of mind it repeated the older one.
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import time

from .. import laya_ledger, laya_service
from ..evolver_core import _hash
from ..runs_root import runs_root
from ..task_memory import strip_secrets
from ..transition_memory import TransitionStore, atomic_json, locked, read_json
from .novelty import CALIBRATION_PROTOCOL, calibration_data, representation_noise, separation


def locate_minilm():
    from ..sidebar_model_assets import model_path
    def candidates():
        # The configured, pinned model first: a slow search must not stall a valid one.
        yield model_path()
        yield from (Path.home()/".cache/huggingface/hub").glob("models--sentence-transformers--all-MiniLM-L6-v2/snapshots/*")
        yield runs_root()/"options-engine/models/minilm"
    for path in candidates():
        if (path/"receipt.json").is_file():
            return path
    raise FileNotFoundError("The small text model is not on this computer. Neyvia looks for it first in " + str(model_path()))


def minilm(texts):
    from ..neyvia_sidebar_semantics import encode
    path = locate_minilm()
    # The existing encoder honours this existing model-location setting.
    os.environ["NEYVIA_SIDEBAR_EMBEDDING_MODEL"] = str(path)
    return encode(None, texts)


def _minilm_identity():
    # Verify the same immutable bytes without loading a second encoder merely
    # to read a cached comparison. The selected encoder loads on actual use.
    from ..neyvia_sidebar_semantics import source_identity
    os.environ["NEYVIA_SIDEBAR_EMBEDDING_MODEL"] = str(locate_minilm())
    _, receipt, digest = source_identity()
    return {"id": receipt["id"], "revision": receipt["revision"], "device": "cpu", "sourceDigest": digest}


_MODERN = None
_MODERN_IDENTITY = None
KEPT_SECONDS = 30 * 86400  # how long a pick counts, from the moment the person made it


@lru_cache(maxsize=4)
def _digest(path, size, changed):
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _checkpoint_sha(path):
    """The model file is 842 MB: it is read once, and again only when it changed."""
    found = path.stat()
    return _digest(str(path), found.st_size, (found.st_mtime_ns, found.st_ctime_ns))


def modern_model():
    default = Path.home()/".neyvia/laya/laya-typed-decisions"
    path = Path(os.environ.get("NEYVIA_OPTIONS_MODERNBERT_MODEL", default))
    if not (path/"model.safetensors").is_file():
        raise FileNotFoundError("The optional 421M LAYA model is not on this computer. Neyvia looks for it in " + str(path) +
                                "; NEYVIA_OPTIONS_MODERNBERT_MODEL names another folder")
    return path


def _modern_identity(checkpoint_sha=None, encoder_parameters=None):
    import math
    from safetensors import safe_open
    path = modern_model()/"model.safetensors"
    if checkpoint_sha is None:
        checkpoint_sha = _checkpoint_sha(path)
    if encoder_parameters is None:
        with safe_open(str(path),framework="pt",device="cpu") as handle:
            encoder_parameters = sum(math.prod(handle.get_slice(k).get_shape()) for k in handle.keys() if k.startswith("encoder."))
    return {"id":"laya/typed-decisions-421M-ModernBERT-large-mean-pool",
            "checkpointSha256":checkpoint_sha,"device":"cpu","maxLength":256,
            "pooling":"attention-masked mean, L2","encoderParameters":encoder_parameters,
            "loadPath":"strict encoder.* extraction; Runtime no_init_weights import incompatible with installed Transformers"}


def laya_encode(texts):
    """Actual frozen 421M ModernBERT hidden states, never the token encoder.

    The service exposes decisions, not embeddings. Its existing Runtime exposes
    agent.model.encoder; mean pooling is explicit and length-matched to MiniLM.
    """
    global _MODERN, _MODERN_IDENTITY
    import torch
    if _MODERN is None:
        from transformers import AutoConfig, AutoModel, AutoTokenizer
        from safetensors import safe_open
        path = modern_model()
        torch.set_num_threads(2)
        config = AutoConfig.from_pretrained(path/"encoder",local_files_only=True)
        config.reference_compile = False
        # Directly load the unchanged Runtime checkpoint's encoder subtree.
        # Runtime itself requires Transformers 4's removed no_init_weights.
        with torch.device("meta"):
            model = AutoModel.from_config(config,attn_implementation="eager")
        with safe_open(str(path/"model.safetensors"),framework="pt",device="cpu") as handle:
            weights = {k.removeprefix("encoder."):handle.get_tensor(k) for k in handle.keys() if k.startswith("encoder.")}
        model.load_state_dict(weights,strict=True,assign=True)
        del weights
        model.float().requires_grad_(False).eval()
        # Derived, non-checkpoint rotary buffers must be materialized on CPU.
        model.rotary_emb = type(model.rotary_emb)(model.config,device=torch.device("cpu"))
        tokenizer = AutoTokenizer.from_pretrained(path/"tokenizer",local_files_only=True)
        _MODERN_IDENTITY = _modern_identity(_checkpoint_sha(path/"model.safetensors"),sum(p.numel() for p in model.parameters()))
        _MODERN = tokenizer,model
    tokenizer,model = _MODERN
    vectors = []
    with torch.inference_mode():
        for start in range(0,len(texts),4):
            batch = tokenizer(texts[start:start+4], padding=True, truncation=True,
                                      max_length=256, return_tensors="pt")
            hidden = model(**batch).last_hidden_state.float()
            mask = batch["attention_mask"].unsqueeze(-1).float()
            pooled = (hidden*mask).sum(1)/mask.sum(1).clamp(min=1)
            vectors.extend(torch.nn.functional.normalize(pooled,dim=1).tolist())
    return vectors, dict(_MODERN_IDENTITY)


def encoder_comparison(cache_dir):
    """Compare real local frozen encoders; preserve errors rather than numbers."""
    path = Path(cache_dir)/"encoder-comparison.json"
    # Cheap identity probes ensure a changed model invalidates cached calibration.
    data = calibration_data()
    functions, errors, identities = {}, {}, {}
    for name, fn in [("MiniLM", minilm), ("LAYA", laya_encode)]:
        try:
            if name == "MiniLM":
                identity = _minilm_identity()
            else:
                # Cached MiniLM selection must not instantiate an unused 421M
                # transformer merely to verify the frozen comparison's bytes.
                identity = _modern_identity()
            functions[name], identities[name] = fn, identity
        except Exception as exc:
            errors[name] = f"{type(exc).__name__}: {exc}"
    if not functions:
        raise RuntimeError("No novelty encoder is available: " + json.dumps(errors))
    cached = read_json(path, {})
    if (cached.get("identities") == identities and cached.get("errors") == errors
            and cached.get("dataSha256") == _hash(data) and cached.get("protocol") == CALIBRATION_PROTOCOL):
        return cached
    results = {name: separation(lambda texts, f=fn: f(texts)[0],data) for name, fn in functions.items()}
    # A diagnostic tie never promotes LAYA. Require the paired bootstrap AUC
    # difference to exclude zero; absent/unproven transformer defaults to MiniLM.
    chosen, difference = "MiniLM", None
    if "LAYA" in results and "MiniLM" in results:
        import numpy as np
        difference = np.percentile(np.asarray(results["LAYA"]["bootstrapAuc"])-np.asarray(results["MiniLM"]["bootstrapAuc"]),[2.5,97.5]).tolist()
        if difference[0] > 0:
            chosen = "LAYA"
    if "MiniLM" not in results:
        raise RuntimeError("MiniLM required when transformer superiority is unproven")
    result = {"date": datetime.now(timezone.utc).isoformat(), "identities": identities, "protocol": CALIBRATION_PROTOCOL,
              "measurements": results, "errors": errors, "default": chosen, "dataSha256": _hash(data),
              "pairedAucDifference95CI_LAYA_minus_MiniLM": difference,
              "nonTie": bool(difference and (difference[0] > 0 or difference[1] < 0)),
              "selection": "LAYA only if paired held-out bootstrap AUC advantage excludes zero; otherwise MiniLM, no tie-break promotion"}
    atomic_json(path, result)
    return result


class Embedder:
    def __init__(self, cache_dir, *, laya_available=True):
        self.comparison = encoder_comparison(cache_dir)
        chosen = self.comparison["default"]
        if chosen not in self.comparison["measurements"]:
            raise RuntimeError("LAYA unavailable and MiniLM unavailable: " + json.dumps(self.comparison["errors"]))
        self.name = chosen
        self.fn = laya_encode if chosen == "LAYA" else minilm
        self.identity = self.comparison["identities"][chosen]
        self.calibration = self.comparison["measurements"][chosen]
        self.noise_calibration = representation_noise(self.calibration)

    def __call__(self, texts):
        if not texts:
            return []
        vectors, identity = self.fn(texts)
        if identity != self.identity:
            raise ValueError("Frozen novelty encoder changed during run")
        return vectors


def service_status(root=None):
    try:
        endpoint, health = laya_service.service_health(root, timeout_s=2)
        if health.get("status") != "ready":
            raise ValueError("LAYA is starting")
        return {"available": True, "endpoint": endpoint, "identity": health.get("identity")}
    except Exception as exc:
        return {"available": False, "reason": str(exc) if type(exc) is ValueError else laya_service.why(exc),
                "fallback": "selected frozen novelty encoder + full frozen domain judges"}


def scope(root, problem):
    return {"workspace": str(Path(root).resolve()), "application": "options-engine", "domain": problem.get("domain", "design")}


def _goal(problem):
    """What a pick is stored under: the readable goal without any key somebody wrote in it, and the fingerprint of the
    whole goal, which is what counts. Two long requests may begin alike, and cleaning can make two short ones equal."""
    text = problem.get("goal", problem.get("text", ""))
    return {"text": strip_secrets(str(text)), "sha256": _hash(text)}


def _picked_at(event):
    at = event.get("at")
    return float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else time.time()


def preference_rows(root, problem):
    """What is known about the newest pick for exactly this goal, newest pick last."""
    from ..better_options import _path
    rows = []
    store = TransitionStore(root)
    # An absent preference store has no rows; avoid creating/locking one just
    # to answer a warm negative lookup.
    if not store.path.is_file():
        return []
    for row in store.rows():
        if row["scope"] != scope(root, problem) or row["goal"].get("sha256", _hash(row["goal"].get("text"))) != _goal(problem)["sha256"]:
            continue
        receipt = read_json(Path(row["provenance"]["receiptPath"]), {})
        event = receipt.get("event", {})
        try:
            if receipt.get("laterOutcomeReceipt"):
                TransitionStore(root)._receipt(receipt["laterOutcomeReceipt"], row["effect"]["laterOutcome"])
            packet = read_json(_path(root, event["id"]), {})
            # Counted from the pick itself: older versions stored a pick again when it expired, and it came back as the newest.
            if packet.get("choice") == event.get("choice") and time.time() - _picked_at(event) < KEPT_SECONDS:
                rows.append((_picked_at(event), row))
        except (KeyError, ValueError, OSError, TypeError):
            continue
    rows = [row for _, row in sorted(rows, key=lambda item: item[0])]
    preferences = [r for r in rows if r["goal"]["type"] == "options-preference"]
    return [r for r in rows if r["effect"]["optionsId"] == preferences[-1]["effect"]["optionsId"]] if preferences else []


def preferred_lens(root, problem):
    """The method the person picked last for exactly this goal, or None."""
    return next((row["operation"]["lens"] for row in reversed(preference_rows(root, problem)) if row["goal"]["type"] == "options-preference"), None)


def learn_pick(root, problem, option, *, event, source_packet, later_outcome=None):
    """Only called after core has matched a durable choose() accepted event."""
    started = time.perf_counter()
    root = Path(root).resolve()
    # core passes every pick there ever was, each time. A pick that ran out stays out.
    left = KEPT_SECONDS if later_outcome is not None else _picked_at(event) + KEPT_SECONDS - time.time()
    operation = {"type": "prefer-option", "optionId": option["id"], "lens": option["lens"], "text": option["text"]}
    effect = {"preferenceRecorded": True, "choice": event["choice"], "optionsId": event["id"]}
    later_reference = None
    if later_outcome is not None:
        # Caller must supply a separately verified receipt, never a self-score.
        reference = later_outcome.get("receipt", {})
        verified = TransitionStore(root)._receipt(reference, later_outcome["effect"])
        later_reference = verified
        observed = read_json(Path(verified["receiptPath"]), {})
        if observed.get("optionId") != option["id"] and observed.get("optionsId") != event["id"]:
            raise ValueError("Later outcome receipt is not bound to the selected option/card")
        effect["laterOutcome"] = later_outcome["effect"]
    goal = {"type": "options-outcome" if later_outcome is not None else "options-preference",
            **_goal(problem)}
    preconditions = {"domain": option["domain"], "problemSha256": _hash(problem)}
    failure = {"type": "escalate", "conditions": ["changed goal", "conflicting preference", "expired receipt", "failed domain judge"]}
    token = _hash({"event": event, "option": option["id"], "effect": effect})
    if left <= 0:
        return {"id": token, "expired": True}
    path = root/".neyvia/options-engine/pick-receipts"/(token+".json")
    with locked(path):
        # Existing typed transition admission is immutable and can be retried.
        existing = next((r for r in TransitionStore(root).rows() if r["provenance"]["receiptPath"] == str(path)), None)
        if existing:
            return existing
        atomic_json(path, {"status": "completed", "source": "better_options.choose accepted event",
                           "sourcePacket": str(source_packet), "event": event,
                           "laterOutcomeReceipt": later_reference,
                           "operation": operation, "effect": effect, "goal": goal,
                           "preconditions": preconditions, "scope": scope(root, problem), "failure": failure,
                           "checks": [{"kind": "accepted-event-matches-saved-choice", "passed": True}]})
        row = TransitionStore(root).learn(goal, preconditions, operation, effect, failure,
                                          {"receiptPath": str(path)}, scope(root, problem), ttl_seconds=left)
    laya_ledger.record(root, task="options-engine", path="pick-outcome" if later_outcome is not None else "pick", decision=option["id"], outcome="deterministic",
                       latency_ms=(time.perf_counter()-started)*1000,
                       detail="Verified operator preference; design outcome remains unknown", transitionId=row["id"], tokensSavedEstimate=0)
    return row
