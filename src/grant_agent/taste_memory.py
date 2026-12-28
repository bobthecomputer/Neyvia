"""Normal-use preferences and delivered facts, kept only in runtime state.

The old taste_judge owns the small logistic learner and taste_fewshot owns
lexical retrieval. This ledger supplies their live, per-medium observations.
No inference, rating UI, recursive file crawl or model labels enter this store.
"""
from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3

from .state_recovery import in_order

REPO = Path(__file__).resolve().parents[2]
KINDS = ("interface", "image", "video", "sound", "3D", "writing")


def work_kind(value):
    aliases = {"screen": "interface", "ui": "interface", "design": "interface",
               "audio": "sound", "model3d": "3D", "3d": "3D", "text": "writing",
               "architecture": "writing", "code": "writing", "math": "writing"}
    value = aliases.get(str(value), str(value))
    if value not in KINDS:
        raise ValueError("A taste kind is interface, image, video, sound, 3D or writing")
    return value


def kind_of(version, brief=None):
    """Bridge the fixed brief/version/findings protocols without reading files."""
    for value in ((brief or {}).get('kind'), version.get('kind'), version.get('medium')):
        try:
            if value:
                return work_kind(value)
        except ValueError:
            pass
    media = {r.get('medium') for r in (version.get('findings') or []) if isinstance(r, dict) and r.get('medium')}
    if len(media) == 1:
        return work_kind(media.pop())
    paths = version.get('artifact_paths') or version.get('artifactPaths') or version.get('paths') or version.get('artifacts') or []
    for path in paths:
        if isinstance(path, dict):
            path = path.get('path', '')
        extension = Path(str(path)).suffix.lower()
        for kind, extensions in (('video', {'.mp4','.webm','.mov'}), ('sound',{'.wav','.mp3','.flac','.ogg'}),
                                 ('3D',{'.glb','.gltf','.obj','.stl'}), ('image',{'.png','.jpg','.jpeg','.webp'}),
                                 ('interface',{'.html','.htm'}), ('writing',{'.md','.txt'})):
            if extension in extensions:
                return kind
    return 'interface'


def state_dir(root=None):
    from .ui_command_bus import state_root
    base = state_root(Path(root or REPO))
    # The legacy helper defaults to the checkout. Personal preferences never do.
    if (not os.environ.get('NEYVIA_UI_STATE_ROOT') or base == REPO or REPO in base.parents
            or any((p / ".git").exists() for p in (base, *base.parents))):
        base = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Neyvia"
                if os.name == "nt" else Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "neyvia")
    return base / "taste"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def identity(version):
    content = {k: v for k, v in version.items() if k not in {'id', 'version', 'facts', 'wildCard', 'kind'}}
    # Card aliases (A/B, practical/inventive) recur across unrelated work.
    # Bind comparisons to the version's content, not just its display label.
    return str(version.get('version') or version.get('id') or 'version') + ':' + digest(content)[:20]


@in_order(lambda root=None: (state_dir(root) / "picks.sqlite3", root or state_dir(root)),
          "The record of what you chose before was damaged. What could still be read is kept, and Neyvia goes on learning from your choices.")
@contextmanager
def _db(root=None):
    folder = state_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "picks.sqlite3", timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS picks (id TEXT PRIMARY KEY, kind TEXT, held INTEGER, data TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS deliveries (id TEXT PRIMARY KEY, kind TEXT, data TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS comparisons (id TEXT PRIMARY KEY, data TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS metrics (id TEXT PRIMARY KEY, data TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, kind TEXT, data TEXT)")
    try:
        with db:
            yield db
    finally:
        db.close()


def observations(kind, *, root=None):
    with _db(root) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT data FROM observations WHERE kind=? ORDER BY rowid", (work_kind(kind),))]


def _remember_words(kind, row, *, root=None):
    kind = work_kind(kind)
    with _db(root) as db:
        db.execute("INSERT OR IGNORE INTO observations VALUES (?,?,?)", (digest(row), kind, json.dumps(row, ensure_ascii=False)))


def picks(kind=None, *, root=None):
    if kind is not None:
        kind = work_kind(kind)
    with _db(root) as db:
        rows = db.execute("SELECT data FROM picks WHERE kind=? ORDER BY rowid", (kind,)) if kind else db.execute("SELECT data FROM picks ORDER BY rowid")
        return [json.loads(row[0]) for row in rows]


def add_pick(kind, chosen, rejected, words="", source="", *, root=None, event_id=None):
    """A real pick wins even against the judge; the whole event has one split.

    First ten events are reserved, then every tenth event after 100. Thus the
    immutable reserve is max(10, ceil(N/10)); it never migrates into training.
    Re-reading an event cannot multiply its vote. Missing alternatives are kept
    but cannot count as a successful held-back comparison.
    """
    kind = work_kind(kind)
    if not isinstance(chosen, dict) or not isinstance(rejected, list) or any(not isinstance(r, dict) for r in rejected):
        raise ValueError("A pick needs one version and a list of rejected versions")
    key = (digest({"event": event_id, "kind": kind, "source": source}) if event_id else
           digest({"kind": kind, "chosen": chosen, "rejected": rejected, "words": words, "source": source}))
    with _db(root) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM picks WHERE id=?", (key,)).fetchone():
            return key
        count = db.execute("SELECT COUNT(*) FROM picks WHERE kind=?", (kind,)).fetchone()[0]
        held = count < 10 or (count >= 100 and count % 10 == 0)
        alternatives = {identity(chosen), *(identity(r) for r in rejected)}
        against = False
        for (encoded,) in db.execute("SELECT data FROM comparisons ORDER BY rowid DESC LIMIT 200"):
            row = json.loads(encoded)
            if row.get("kind") == kind and set(row.get("versions", [])) <= alternatives and row.get("winner") not in (None, identity(chosen)):
                against = True
                break
        chosen = {**chosen, "facts": measured(chosen)}
        rejected = [{**r, "facts": measured(r)} for r in rejected]
        row = {"id": key, "kind": kind, "chosen": chosen, "rejected": rejected,
               "words": str(words), "source": str(source), "eventId": event_id,
               "heldBack": held, "againstJudge": against, "learningWeight": 3 if against else 1,
               "at": datetime.now(timezone.utc).isoformat()}
        db.execute("INSERT INTO picks VALUES (?,?,?,?)", (key, kind, int(held), json.dumps(row, ensure_ascii=False, allow_nan=False)))
    # Re-measure with each new event, including a contrary choice. No model call.
    from .taste_judge_pair import validation
    validation(kind, root=root)
    from .creative_guard import variety
    variety(kind, root=root)
    return key


def measured(version):
    """Numerical observations only: eyes/ears, layout/colour/motion, novelty.

    Identity, model rubrics, quality marks and the user's answer are excluded.
    The units are normalized using training data only by taste_judge_pair.
    """
    if isinstance(version.get("facts"), dict):
        return {k: v for k, v in version["facts"].items() if type(v) in (int, float) and math.isfinite(v)}
    result = {}
    def walk(value, prefix):
        if type(value) in (int, float) and math.isfinite(value):
            result[prefix] = float(value)
        elif isinstance(value, dict):
            for key, item in sorted(value.items()):
                if key.lower() not in {"score", "scores", "quality", "rating", "weight", "id", "winner", "better", "at", "time", "timestamp"}:
                    walk(item, prefix + "." + key)
        elif isinstance(value, list) and len(value) <= 2048 and all(type(v) in (int, float) for v in value):
            for i, item in enumerate(value):
                walk(item, prefix + "." + str(i))
    for key in ("features", "measured", "metrics", "novelty", "layout", "colour", "color", "motion", "audio", "embedding"):
        walk(version.get(key), key)
    artifact = version.get("artifact") or {}
    if isinstance(artifact, dict):
        walk(artifact.get("features"), "features")
    for row in version.get("findings") or []:
        if isinstance(row, dict) and type(row.get("value")) in (int, float):
            walk(row["value"], "finding." + str(row.get("check", "unknown")))
    text = version.get("text")
    if isinstance(text, str) and text:
        import re
        words = re.findall(r"\w+", text)
        result.update({"text.words": float(len(words)), "text.lines": float(len(text.splitlines())),
                       "text.meanWordLength": sum(map(len, words)) / max(1, len(words))})
        from .taste_fewshot import lexical_embedding
        result.update({f'text.lexical.{i}': value for i, value in enumerate(lexical_embedding(text, dimension=128))})
    # Older coach history has rendered screens but no saved feature projection.
    # Read only explicitly referenced images and freeze these facts on admission.
    images = [s.get("screenshot") for s in (version.get("screens") or []) if isinstance(s, dict)]
    images += [version["image"]] if version.get("image") else []
    for index, raw in enumerate(images[:8]):
        if not raw or Path(raw).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            continue
        try:
            from PIL import Image, ImageStat
            with Image.open(raw) as image:
                image = image.convert("RGB")
                result[f"pixels.{index}.aspect"] = image.width / max(1, image.height)
                image.thumbnail((64, 64))
                stats = ImageStat.Stat(image)
                for channel in range(3):
                    result[f"pixels.{index}.mean.{channel}"] = stats.mean[channel] / 255
                    result[f"pixels.{index}.spread.{channel}"] = stats.stddev[channel] / 255
                # Spatial colour occupancy distinguishes layouts with identical
                # overall palettes. These are measured pixels, not style rules.
                for cell, channels in enumerate(image.resize((8, 8)).getdata()):
                    for channel, value in enumerate(channels):
                        result[f"pixels.{index}.grid.{cell}.{channel}"] = value / 255
        except (OSError, ImportError, ValueError):
            continue
    return result


def remember_comparison(kind, a, b, verdict, *, root=None, model_calls=0):
    row = {"kind": kind, "versions": [identity(a), identity(b)],
           "winner": identity(a if verdict["better"] == "a" else b) if verdict["better"] in {"a", "b"} else None,
           "verdict": verdict, "modelCalls": model_calls, "costUsd": None if model_calls else 0}
    with _db(root) as db:
        db.execute("INSERT OR REPLACE INTO comparisons VALUES (?,?)", (digest(row), json.dumps(row)))


def comparison_usage(kind, a, b, *, root=None):
    with _db(root) as db:
        for (encoded,) in db.execute('SELECT data FROM comparisons ORDER BY rowid DESC LIMIT 200'):
            row = json.loads(encoded)
            if row['kind'] == kind and row['versions'] == [identity(a), identity(b)]:
                return {'modelCalls': row.get('modelCalls', 0), 'costUsd': row.get('costUsd')}
    return {'modelCalls': 0, 'costUsd': 0}


def record_delivery(kind, version, *, root=None, delivery_id=None):
    """Called only for a delivered/accepted result, never a draft or review."""
    kind = work_kind(kind)
    row = {"id": delivery_id or identity(version), "kind": kind, "version": {**version, "facts": measured(version)},
           "at": datetime.now(timezone.utc).isoformat()}
    with _db(root) as db:
        db.execute("INSERT OR IGNORE INTO deliveries VALUES (?,?,?)", (str(row["id"]), kind, json.dumps(row)))
    from .creative_guard import variety
    return variety(kind, root=root)


def deliveries(kind, last_n=20, *, root=None):
    with _db(root) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT data FROM deliveries WHERE kind=? ORDER BY rowid DESC LIMIT ?", (work_kind(kind), max(0, int(last_n))))]


def metric(metric_id, tag, values, *, root=None, method, failures=(), evidence_status="aggregate-only"):
    date = datetime.now(timezone.utc).strftime("%Y%m%d")
    row_id = f"{metric_id}-{date}-{tag}"
    snapshot = {"values": values, "method": method, "failures": list(failures),
                "at": datetime.now(timezone.utc).isoformat()}
    raw = (json.dumps(snapshot, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
    receipt = state_dir(root) / 'intent' / 'observations' / (row_id + '.json')
    ci = {"method": "not-estimable", "reason": "One evolving normal-use history; no independent population estimate."}
    row = {"schema": "neyvia.efficiency-result.v1", "id": f"{metric_id}-{date}-{tag}", "metric_id": metric_id,
           "study": "T8 taste and creativity", "at": datetime.now(timezone.utc).isoformat(),
           "evidence_status": evidence_status, "method": method, "models": ["none: measured features and fixed logistic learner"],
           "tasks": {"description": metric_id + " live normal-use history", "repetitions": "recomputed as records arrive", "independent_unit": "pick event or delivered result"},
           "limitations": ["Aggregate runtime observation; inspect original picks and deliveries before reading it as accuracy for this person.", *failures],
           "receipts": [{"id": "observation", "path": str(receipt), "sha256": hashlib.sha256(raw).hexdigest(), "kind": "aggregate"}],
           "metrics": [{"name": k, "value": v, "unit": "fraction" if isinstance(v, float) else "count",
                        "calculation": {"receipt": "observation", "pointer": "/values/" + k}, "ci_request": ci, "ci": ci}
                       for k, v in values.items() if isinstance(v, (int, float)) and math.isfinite(v)],
           "failures": list(failures), "cost": {"model_calls": 0, "usd": 0}, "values": values}
    with _db(root) as db:
        # Serialize both the receipt and projection with the SQLite writer.
        db.execute('BEGIN IMMEDIATE')
        receipt.parent.mkdir(parents=True, exist_ok=True)
        temporary_receipt = receipt.with_suffix('.tmp')
        temporary_receipt.write_bytes(raw)
        temporary_receipt.replace(receipt)
        db.execute("INSERT OR REPLACE INTO metrics VALUES (?,?)", (row["id"], json.dumps(row)))
        rows = [json.loads(r[0]) for r in db.execute("SELECT data FROM metrics ORDER BY rowid")]
        # Publish under state, not source control; serialized by the DB writer.
        destination = state_dir(root) / "intent" / "T8.jsonl"
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".tmp")
        temporary.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        temporary.replace(destination)
    return row


def _read(path, default=None):
    try:
        if path.stat().st_size > 20_000_000:
            return default
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def harvest_options(root):
    """Re-read existing choose packets; no guessing from a model recommendation."""
    from .ui_command_bus import state_root
    roots = {Path(root).resolve(), state_root(Path(root))}
    added = []
    for base in roots:
        events = {}
        path = base / ".agent_control/options/events.jsonl"
        if path.is_file():
            for line in path.read_text(encoding="utf-8").split("\n"):
                try:
                    row = json.loads(line)
                    if row.get('event') in {'accepted', 'dismissed'}:
                        events[row['id']] = row.get('choice')
                except (ValueError, KeyError, TypeError):
                    continue
        for path in sorted((base / ".agent_control/options").glob("*.json")):
            packet = _read(path, {})
            choice, options = packet.get("choice"), packet.get("options") or {}
            if not choice or events.get(packet.get('id', path.stem)) != choice:
                continue
            candidates = [dict(options.get("original") or {}, id="original"), *options.get("alternatives", [])]
            engine = packet.get("engine") or {}
            domain = packet.get("kind") or packet.get("domain") or engine.get("engine") or "writing"
            try:
                kind = work_kind(domain)
            except ValueError:
                continue
            if choice == 'dismiss':
                _remember_words(kind, {'source': 'options', 'eventId': packet.get('id', path.stem),
                    'rejected': candidates, 'words': packet.get('userWords') or packet.get('words') or '',
                    'status': 'all-rejected; no chosen version'}, root=root)
                continue
            if choice == 'combine' and options.get('alternatives'):
                alternative = next((r for r in options['alternatives'] if r.get('id') == options.get('recommendation')), options['alternatives'][0])
                candidates.append({'id': 'combine', 'components': [candidates[0], alternative],
                                   'text': 'Combine ' + str(candidates[0].get('title', '')) + ' with ' + str(alternative.get('title', ''))})
            chosen = next((r for r in candidates if r.get("id") == choice), None)
            if not chosen:
                continue
            # Rejoin rich, measured engine versions when the card has stripped them.
            run_id = engine.get("id") or engine.get("runId")
            # Existing validator strips engine ids. Recover the exact stored
            # title/gain/cost mapping, as core.sync_picks already does.
            cards = []
            if not run_id:
                for card_path in (base / ".neyvia/options-engine/cards").glob('*.json'):
                    card = _read(card_path, {})
                    value = card.get('packet') or {}
                    if value.get('idea') == options.get('idea') and value.get('goal') == options.get('goal'):
                        cards.append(card)
            if len(cards) == 1:
                run_id = cards[0].get('runId')
                mapping = {r.get('id'): r for r in cards[0]['packet'].get('alternatives', [])}
                candidates = [{**r, 'engineOptionId': mapping[r.get('id')].get('engineOptionId')}
                              if r.get('id') in mapping and all(r.get(k) == mapping[r.get('id')].get(k) for k in ('title','gain','cost')) else r for r in candidates]
            run = _read(base / ".neyvia/options-engine/runs" / (str(run_id) + ".json"), {}) if run_id else {}
            rich = {r.get("id"): r for r in run.get("options", [])}
            enriched = []
            for r in candidates:
                observed = next((o for o in engine.get('results', []) if o.get('id') == r.get('id')), {})
                item = rich.get(r.get('engineOptionId'), r)
                item = {**item, 'text': item.get('text') or ' '.join(str(item.get(k, '')) for k in ('title','gain','cost'))}
                if observed.get('features'):
                    item['features'] = observed['features']
                enriched.append(item)
            selected = enriched[next(i for i,r in enumerate(candidates) if r.get('id') == choice)]
            candidates = enriched
            added.append(add_pick(kind, selected, [r for r in candidates if r != selected],
                                  packet.get("userWords") or packet.get("words") or "", "options", root=root,
                                  event_id="options:" + str(packet.get("id", path.stem))))
            # A click is a preference, not proof that an implementation shipped.
    return added


def harvest_design_coach(root):
    from .ui_command_bus import state_root
    result = []
    paths = {base / ".neyvia/design-coach/pairs.jsonl" for base in {Path(root).resolve(), state_root(Path(root))}}
    paths.add(state_dir(root) / 'coach/pairs.jsonl')
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").split("\n"):
            try:
                row = json.loads(line)
                # Historical blind study/model verdicts cannot teach Paul's live taste.
                if row.get("source") not in {"paul", "user", "normal-use", "correction", "accepted-version"}:
                    continue
                result.append(add_pick("interface", row["winner"], [row["loser"]], row.get("why", ""),
                                       "design-coach", root=root, event_id=digest(row)))
                if row.get("delivered"):
                    record_delivery("interface", row["winner"], root=root, delivery_id=digest(row))
            except (ValueError, KeyError, TypeError):
                continue
    return result


def harvest_corrections(root):
    from .learned_rules import load
    result = []
    from .ui_command_bus import state_root
    for rule in load(state_root(Path(root))).get("rules", []):
        if rule.get("kind") != "correction":
            continue
        for source in rule.get("sources", []):
            # Old corrections with words only remain words, never invented pairs.
            chosen, rejected = source.get("chosen"), source.get("rejected")
            if not isinstance(chosen, dict) or not isinstance(rejected, list):
                _remember_words(source.get('workKind', 'writing'), {**source, 'rule': rule.get('cl'),
                    'anchor': rule.get('anchor'), 'status': 'words-only; no comparable versions'}, root=root)
                continue
            result.append(add_pick(source.get("workKind", "writing"), chosen, rejected, source.get("quote", ""),
                                   "correction", root=root, event_id=digest(source)))
    # Existing contextual corrections are provisional until an operator action
    # confirmed them. Retain words, but never turn a model suggestion into a pick.
    for base in {Path(root).resolve(), state_root(Path(root))}:
        for path in (base / '.agent_control/contextual_learning').glob('*.json'):
            data = _read(path, {})
            for row in data.get('corrections', {}).values():
                kind = 'writing' if row.get('context') == 'research' else 'interface'
                if row.get('trustedOperator') is not True:
                    _remember_words(kind, row, root=root)
                    continue
                before, after = row.get('before', {}), row.get('after', {})
                a = {'id': before.get('sha256'), 'artifact': before}
                b = {'id': after.get('sha256'), 'artifact': after}
                chosen, rejected = (b, a) if row.get('operatorPreference') else (a, b)
                result.append(add_pick(kind, chosen, [rejected], row.get('correction',''),
                    'correction', root=root, event_id=row['correctionId']))
    return result


def harvest_outcomes(root):
    """Accepted/rejected versions from the existing decision/outcome reader."""
    from .learning_results import read
    from .ui_command_bus import state_root
    count = 0
    for base in {Path(root).resolve(), state_root(Path(root))}:
        for row in read(base, limit=200):
            if row.get('loop') == 'options':
                continue  # exact packets above preserve the complete alternatives
            chosen, alternatives = row.get('chosen'), row.get('options')
            if not isinstance(chosen, dict) or not isinstance(alternatives, list):
                continue
            kept = [o for o in row.get('outcomes', []) if o.get('kind') == 'user-kept']
            if not kept:
                continue
            source = row.get('source') or {}
            kind = source.get('workKind') or source.get('kind')
            if kind not in KINDS:
                continue
            rejected = [v for v in alternatives if isinstance(v, dict) and v != chosen]
            words = (kept[-1].get('evidence') or {}).get('words', '')
            add_pick(kind, chosen, rejected, words, 'accepted-version', root=root, event_id=row['id'])
            count += 1
            if measured(chosen) and not any(isinstance((event.get('evidence') or {}).get('deliveredVersion'), dict) for event in row.get('outcomes', [])):
                record_delivery(kind, chosen, root=root, delivery_id='accepted:' + row['id'])
            # A delivery needs an actual observed version, not a successful plan.
            for event in row.get('outcomes', []):
                version = (event.get('evidence') or {}).get('deliveredVersion')
                if event.get('kind') in {'completed', 'user-kept'} and isinstance(version, dict):
                    record_delivery(kind, version, root=root, delivery_id=event['id'])
        for row in _read(base / '.neyvia/options-engine/outcomes.json', {'rows': []}).get('rows', []):
            if isinstance(row.get('deliveredVersion'), dict) and row.get('status') == 'worked':
                record_delivery(row.get('kind', 'interface'), row['deliveredVersion'], root=root, delivery_id='outcome:' + row['id'])
    return count


def harvest(root=None):
    root = Path(root or REPO)
    return {"options": len(harvest_options(root)), "designCoach": len(harvest_design_coach(root)),
            "corrections": len(harvest_corrections(root)), "outcomes": harvest_outcomes(root)}
